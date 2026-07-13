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

from app.core import TaskAlreadyClaimedException
from app.db import async_session_factory
from app.mcp.auth import AgentTokenAuthMiddleware
from app.models import Task, TaskPriority, TaskStatus
from app.schemas.api.task import TaskDetailResponse
from app.services.task_service import get_task_or_404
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


# Raising `TaskAlreadyClaimedException`/`ForbiddenToolError` inside a tool
# is already caught by FastMCP's own tool-call dispatch and turned into an
# `isError=True` result — no extra handler needed for those. This alias
# just documents that both exception types are expected/handled, not bugs.
_EXPECTED_TOOL_ERRORS = (TaskAlreadyClaimedException, ForbiddenToolError)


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
