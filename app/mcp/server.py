"""
File: server.py
Project: tracker-api
Created: Sunday, 12th July 2026
Author: Rene Engels

Copyright (c) 2025 Factory. All rights reserved.
"""

import uuid

from mcp.server.fastmcp import Context, FastMCP
from sqlalchemy import case, select
from starlette.applications import Starlette
from starlette.middleware import Middleware

from app.core import (
    AgentGateForbiddenException,
    InvalidTransitionException,
    TaskAlreadyClaimedException,
)
from app.db import async_session_factory
from app.mcp.auth import AgentTokenAuthMiddleware
from app.models import (
    CodeArtifactKind,
    DemandSource,
    Task,
    TaskActor,
    TaskPriority,
    TaskStatus,
)
from app.schemas.api.task import TaskDetailResponse
from app.services.code_artifact_service import create_code_artifact
from app.services.comment_service import create_comment
from app.services.task_service import create_task, get_task_or_404
from app.services.transition_service import TransitionService

mcp = FastMCP(name="tracker-mcp")

# Rework is always drained before Fila (docs/02-workflow-scrumban.md §3);
# within each, higher-urgency priority sorts first. Ordinal maps, not enum
# member ordering, because `TaskStatus`/`TaskPriority` are plain `StrEnum`s
# with no inherent numeric order.
_STATUS_ORDER = case(
    (Task.status == TaskStatus.REWORK, 0),
    (Task.status == TaskStatus.FILA, 1),
    else_=2,
)
_PRIORITY_ORDER = case(
    (Task.priority == TaskPriority.URGENT, 0),
    (Task.priority == TaskPriority.HIGH, 1),
    (Task.priority == TaskPriority.NORMAL, 2),
    (Task.priority == TaskPriority.LOW, 3),
    else_=4,
)


class ForbiddenToolError(Exception):
    """
    Raised when an agent token's scope doesn't permit the requested tool.

    A plain exception rather than `app.core.APIException`: MCP tools
    aren't HTTP routes, and FastMCP already catches any exception raised
    inside a `@mcp.tool()` function, surfacing `str(exc)` as an
    `isError=True` tool result — no FastAPI response machinery involved.
    """


def _authorize(ctx: Context, tool_name: str) -> uuid.UUID:
    """
    Resolve the calling agent's actor id and enforce its token scope.

    Args:
        ctx: The tool call's MCP context, used to reach the raw HTTP
            request that `AgentTokenAuthMiddleware` already authenticated.
        tool_name: The tool being invoked, checked against the token's
            `scope`.

    Returns:
        uuid.UUID: The calling agent's `Actor.id`.

    Raises:
        ForbiddenToolError: If the token's scope doesn't include
            `tool_name`.
    """
    request = ctx.request_context.request
    agent_token = request.state.agent_token
    if tool_name not in agent_token.scope:
        raise ForbiddenToolError(
            f"Token não tem escopo para a tool '{tool_name}'."
        )
    return agent_token.actor_id


@mcp.tool()
async def list_backlog(ctx: Context) -> list[dict]:
    """
    List claimable backlog items: only `FILA`/`REWORK`, no skill/label
    matching (docs/03-colaboracao-agentes-mcp.md §3.2) — Rework always
    ranks before Fila, then by priority.

    Returns:
        list[dict]: Each item's `id`, `task_key`, `title`, `status`,
        `priority`.
    """
    _authorize(ctx, "list_backlog")
    async with async_session_factory() as db:
        result = await db.execute(
            select(Task)
            .where(Task.status.in_((TaskStatus.REWORK, TaskStatus.FILA)))
            .order_by(_STATUS_ORDER, _PRIORITY_ORDER, Task.created_at)
        )
        return [
            {
                "id": str(task.id),
                "task_key": task.task_key,
                "title": task.title,
                "status": task.status.value,
                "priority": task.priority.value,
            }
            for task in result.scalars().all()
        ]


@mcp.tool()
async def claim_task(ctx: Context, task_id: str) -> dict:
    """
    Atomically claim a `FILA`/`REWORK` task: move it to `EM_PROGRESSO` and
    join as a collaborator, safe under concurrent agents racing for the
    same item (ticket 07) — see `TransitionService.claim`.

    Args:
        task_id: UUID of the task to claim.

    Returns:
        dict: The claimed task's `id`, `task_key`, `status`.

    Raises:
        ForbiddenToolError: If the token's scope doesn't permit this tool.
        TaskAlreadyClaimedException: If another agent won the race, or the
            task isn't currently claimable.
    """
    actor_id = _authorize(ctx, "claim_task")
    async with async_session_factory() as db:
        task = await TransitionService.claim(db, uuid.UUID(task_id), actor_id)
        return {
            "id": str(task.id),
            "task_key": task.task_key,
            "status": task.status.value,
        }


@mcp.tool()
async def get_task_detail(ctx: Context, task_id: str) -> dict:
    """
    Read a task's full detail: fields, comments, transition history, and
    code artifacts (docs/03-colaboracao-agentes-mcp.md §4).

    Args:
        task_id: UUID of the task to read.

    Returns:
        dict: The same shape as `GET /tasks/{id}` (ticket 05).
    """
    _authorize(ctx, "get_task_detail")
    async with async_session_factory() as db:
        task = await get_task_or_404(db, uuid.UUID(task_id))
        return TaskDetailResponse.model_validate(task).model_dump(mode="json")


@mcp.tool()
async def add_comment(ctx: Context, task_id: str, body: str) -> dict:
    """
    Add a progress comment to a task's thread, attributed to the calling
    agent's identity (ticket 08 — docs/03-colaboracao-agentes-mcp.md §4
    "Comentar").

    Args:
        task_id: UUID of the task to comment on.
        body: Comment text.

    Returns:
        dict: The created comment's `id`, `body`, `created_at`.
    """
    actor_id = _authorize(ctx, "add_comment")
    async with async_session_factory() as db:
        task = await get_task_or_404(db, uuid.UUID(task_id))
        comment = await create_comment(db, task, actor_id, body)
        return {
            "id": str(comment.id),
            "body": comment.body,
            "created_at": comment.created_at.isoformat(),
        }


@mcp.tool()
async def attach_code_artifact(
    ctx: Context, task_id: str, kind: str, url: str, label: str
) -> dict:
    """
    Attach a PR/branch/commit reference to a task (ticket 08). A task may
    have any number of these — a 1:N collection, never a single link.

    Args:
        task_id: UUID of the task to attach the artifact to.
        kind: One of `"PR"`, `"BRANCH"`, `"COMMIT"`.
        url: The reference's URL.
        label: A short human-readable label for the reference.

    Returns:
        dict: The created artifact's `id`, `kind`, `url`, `label`.
    """
    actor_id = _authorize(ctx, "attach_code_artifact")
    async with async_session_factory() as db:
        task = await get_task_or_404(db, uuid.UUID(task_id))
        artifact = await create_code_artifact(
            db, task, CodeArtifactKind(kind), url, label, actor_id
        )
        return {
            "id": str(artifact.id),
            "kind": artifact.kind.value,
            "url": artifact.url,
            "label": artifact.label,
        }


@mcp.tool()
async def move_status(
    ctx: Context, task_id: str, to_status: str, reason: str | None = None
) -> dict:
    """
    Move a task to a new status via `TransitionService.transition` — the
    same general write-port REST uses (ticket 08). Covers moving to
    Review Agêntico when development is done, and, from Review Agêntico,
    both the approve (→ Review Humano) and reject (→ Em Progresso,
    without counting as formal Rework) decisions — whichever agent
    identity calls it, for any status the flow graph allows from the
    task's current one.

    An `ai_agent` actor calling this from `REVIEW_HUMANO` or `QA` — the
    human verification gates — is rejected regardless of `to_status` or
    this token's scope (ticket 09, barreira dupla — see
    `TransitionService.transition`'s `AgentGateForbiddenException`).

    Args:
        task_id: UUID of the task to move.
        to_status: Destination status (e.g. `"REVIEW_AGENTICO"`).
        reason: Optional free-text reason, persisted on the transition
            (and, if the destination is Rework, also as a linked comment
            — existing `TransitionService` behavior, unchanged here).

    Returns:
        dict: The task's `id`, `task_key`, updated `status`.

    Raises:
        ForbiddenToolError: If the token's scope doesn't permit this tool.
        InvalidTransitionException: If `to_status` isn't a legal move
            from the task's current status.
        AgentGateForbiddenException: If the calling agent tries to act
            from `REVIEW_HUMANO`/`QA` — those gates are human-only.
    """
    actor_id = _authorize(ctx, "move_status")
    async with async_session_factory() as db:
        task = await get_task_or_404(db, uuid.UUID(task_id))
        updated = await TransitionService.transition(
            db, task, TaskStatus(to_status), actor_id, reason
        )
        return {
            "id": str(updated.id),
            "task_key": updated.task_key,
            "status": updated.status.value,
        }


@mcp.tool()
async def create_task_as_po(ctx: Context, title: str, description: str) -> dict:
    """
    Create a task in the Agente PO persona (ticket 09 —
    docs/03-colaboracao-agentes-mcp.md §4 "Criar tarefa (Agente PO)").

    Same minimal validation as the human REST path (title + description)
    — lands in `TRIAGEM` with `demand_source=AGENTE_PO`, never skipping
    straight to `Backlog`; it still needs human validation in Triagem
    like any other task (docs/02-workflow-scrumban.md §3).

    Args:
        title: Task title.
        description: Task description (markdown).

    Returns:
        dict: The created task's `id`, `task_key`, `status`,
        `demand_source`.
    """
    _authorize(ctx, "create_task_as_po")
    async with async_session_factory() as db:
        task = await create_task(
            db, title, description, demand_source=DemandSource.AGENTE_PO
        )
        return {
            "id": str(task.id),
            "task_key": task.task_key,
            "status": task.status.value,
            "demand_source": task.demand_source.value,
        }


@mcp.tool()
async def list_my_tasks(ctx: Context) -> list[dict]:
    """
    List tasks the calling agent collaborates on (ticket 09 — "detecção
    de mudanças"), so it can notice on its next poll that a human
    advanced or reproved its work.

    A task back in `REWORK` (with `last_return_reason` populated) means
    reproved; anything past where the agent left it (e.g. now in
    `REVIEW_HUMANO`, `QA`, `PRONTO`) means it advanced.

    Returns:
        list[dict]: Each task's `id`, `task_key`, `title`, `status`,
        `return_count`, `last_return_reason`, `updated_at` — ordered by
        most recently updated first.
    """
    actor_id = _authorize(ctx, "list_my_tasks")
    async with async_session_factory() as db:
        result = await db.execute(
            select(Task)
            .join(TaskActor, TaskActor.task_id == Task.id)
            .where(TaskActor.actor_id == actor_id)
            .order_by(Task.updated_at.desc())
        )
        return [
            {
                "id": str(task.id),
                "task_key": task.task_key,
                "title": task.title,
                "status": task.status.value,
                "return_count": task.return_count,
                "last_return_reason": task.last_return_reason,
                "updated_at": task.updated_at.isoformat(),
            }
            for task in result.scalars().all()
        ]


# Raising any of these inside a tool is already caught by FastMCP's own
# tool-call dispatch and turned into an `isError=True` result — no extra
# handler needed. This alias just documents that these are expected/
# handled, not bugs.
_EXPECTED_TOOL_ERRORS = (
    TaskAlreadyClaimedException,
    ForbiddenToolError,
    InvalidTransitionException,
    AgentGateForbiddenException,
)


def build_app() -> Starlette:
    """
    Wrap the FastMCP Streamable HTTP app with bearer-token auth.

    Returns:
        Starlette: The composed ASGI app — `mcp_main.py`'s entrypoint
        serves this, and tests drive it in-process via
        `httpx.ASGITransport` (no real socket needed).
    """
    inner = mcp.streamable_http_app()
    inner.user_middleware.insert(0, Middleware(AgentTokenAuthMiddleware))
    inner.middleware_stack = inner.build_middleware_stack()
    return inner
