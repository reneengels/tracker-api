"""
File: task.py
Project: tracker-api
Created: Sunday, 12th July 2026
Author: Rene Engels

Copyright (c) 2025 Factory. All rights reserved.
"""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Query, status

from app.db import DbSessionDep
from app.dependecies import CurrentActorDep, EventBusDep, NotificationSenderDep
from app.models import TaskPriority, TaskType
from app.schemas.api import (
    CommentCreateRequest,
    CommentResponse,
    NextStatusResponse,
    SuccessResponse,
    TaskCreateRequest,
    TaskDependencyCreateRequest,
    TaskDetailResponse,
    TaskResponse,
    TaskSearchResponse,
    TaskTransitionRequest,
    TaskUpdateRequest,
)
from app.services.collaborator_service import join_task, leave_task
from app.services.comment_service import create_comment
from app.services.dependency_service import add_dependency, remove_dependency
from app.services.task_service import (
    create_task,
    get_task_or_404,
    list_tasks,
    search_tasks,
    update_task_fields,
)
from app.services.transition_service import TransitionService

router = APIRouter(prefix="/tasks", tags=["tasks"])


@router.post(
    "",
    response_model=SuccessResponse[TaskResponse],
    status_code=status.HTTP_201_CREATED,
)
async def create_task_endpoint(
    payload: TaskCreateRequest,
    db: DbSessionDep,
    _actor: CurrentActorDep,
    notification_sender: NotificationSenderDep,
) -> SuccessResponse[TaskResponse]:
    """
    Create a task with the minimal title/description fields.

    The task always starts in `TRIAGEM` — see `Task` model defaults.

    Args:
        payload: Title and optional description.
        db: Request-scoped async database session.
        _actor: Authenticated actor (session-validation gate; any
            authenticated actor may create a task in the MVP).
        notification_sender: Slack/Teams delivery mechanism (ticket 13)
            for the "arrived for evaluation" notification every new
            Triagem task triggers. Defaults to a real HTTP sender,
            overridable in tests.

    Returns:
        SuccessResponse[TaskResponse]: The newly created task.
    """
    task = await create_task(
        db,
        payload.title,
        payload.description,
        notification_sender=notification_sender,
    )
    return SuccessResponse(
        message="Task created", data=TaskResponse.model_validate(task)
    )


@router.get("", response_model=SuccessResponse[list[TaskResponse]])
async def list_tasks_endpoint(
    db: DbSessionDep,
    _actor: CurrentActorDep,
) -> SuccessResponse[list[TaskResponse]]:
    """
    List every task, unfiltered.

    Args:
        db: Request-scoped async database session.
        _actor: Authenticated actor.

    Returns:
        SuccessResponse[list[TaskResponse]]: All tasks.
    """
    tasks = await list_tasks(db)
    return SuccessResponse(
        data=[TaskResponse.model_validate(task) for task in tasks]
    )


@router.get("/search", response_model=SuccessResponse[TaskSearchResponse])
async def search_tasks_endpoint(
    db: DbSessionDep,
    actor: CurrentActorDep,
    collaborator_id: Annotated[list[str] | None, Query()] = None,
    priority: Annotated[list[TaskPriority] | None, Query()] = None,
    type: TaskType | None = None,
    label_id: Annotated[list[UUID] | None, Query()] = None,
    project_epico_label_id: UUID | None = None,
    tags: Annotated[list[str] | None, Query()] = None,
    q: str | None = None,
    my_queue: bool = False,
    cursor: str | None = None,
    limit: int = 30,
) -> SuccessResponse[TaskSearchResponse]:
    """
    Filtered, cursor-paginated task search for the List View (ticket 10).

    Registered before `GET /{task_id}` so `/tasks/search` isn't shadowed
    by the dynamic path segment. See `search_tasks` (task_service.py) for
    the full filter/ordering/cursor semantics — this endpoint is a thin
    query-param passthrough.

    Args:
        db: Request-scoped async database session.
        actor: Authenticated actor — also the identity used for the
            `my_queue` relevance filter (ticket 11).
        collaborator_id: Repeatable; actor ids OR'd together, plus the
            special value `unassigned`.
        priority: Repeatable; OR'd together.
        type: A single `TaskType`.
        label_id: Repeatable; label ids OR'd together (general filter).
        project_epico_label_id: A single label id (separate, single-
            select filter distinct from `label_id`).
        tags: Repeatable; OR'd together.
        q: Free-text match against title/description/task_key.
        my_queue: "Minhas Tarefas/Fila de Avaliação" (ticket 11) — restrict
            to statuses compatible with the caller's role AND (caller is a
            collaborator OR the task has none). Combines with every other
            filter above via AND.
        cursor: Omit for the first page.
        limit: Page size, default 30.

    Returns:
        SuccessResponse[TaskSearchResponse]: The page of tasks (priority
        order) and the cursor for the next page.

    Raises:
        ValidationException: If `cursor` is malformed.
    """
    tasks, next_cursor = await search_tasks(
        db,
        collaborator_ids=collaborator_id,
        priorities=priority,
        task_type=type,
        label_ids=label_id,
        project_epico_label_id=project_epico_label_id,
        tags=tags,
        q=q,
        my_queue=my_queue,
        caller_actor_id=actor.id,
        caller_actor_role=actor.role,
        cursor=cursor,
        limit=limit,
    )
    return SuccessResponse(
        data=TaskSearchResponse(
            tasks=[TaskResponse.model_validate(task) for task in tasks],
            next_cursor=next_cursor,
        )
    )


@router.post(
    "/{task_id}/transitions", response_model=SuccessResponse[TaskResponse]
)
async def transition_task_endpoint(
    task_id: UUID,
    payload: TaskTransitionRequest,
    db: DbSessionDep,
    actor: CurrentActorDep,
    event_bus: EventBusDep,
) -> SuccessResponse[TaskResponse]:
    """
    Move a task to a new status via `TransitionService`.

    Args:
        task_id: The task to move.
        payload: Destination status and optional reason.
        db: Request-scoped async database session.
        actor: Authenticated actor performing the move, recorded as
            `StatusTransition.actor_id`.
        event_bus: Real-time fan-out sink (ticket 06).

    Returns:
        SuccessResponse[TaskResponse]: The task with its updated status.

    Raises:
        NotFoundException: If `task_id` doesn't exist.
        InvalidTransitionException: If the move isn't a legal edge in the
            flow graph — the client should surface `message` verbatim.
    """
    task = await get_task_or_404(db, task_id)
    updated = await TransitionService.transition(
        db, task, payload.to_status, actor.id, payload.reason, event_bus
    )
    return SuccessResponse(
        message="Task transitioned",
        data=TaskResponse.model_validate(updated),
    )


@router.post(
    "/{task_id}/collaborators", response_model=SuccessResponse[TaskResponse]
)
async def join_task_endpoint(
    task_id: UUID,
    db: DbSessionDep,
    actor: CurrentActorDep,
) -> SuccessResponse[TaskResponse]:
    """
    Join the authenticated actor as a collaborator of a task.

    Idempotent, independent of `Task.version`, legal in any status, and
    never changes `Task.status` (docs/04-arquitetura-tecnica.md §5
    contract #2 — the human join/leave path, distinct from the MCP
    agent claim in a later ticket).

    Args:
        task_id: The task to join.
        db: Request-scoped async database session.
        actor: The authenticated actor joining.

    Returns:
        SuccessResponse[TaskResponse]: The task with its updated
        collaborator list.
    """
    task = await get_task_or_404(db, task_id)
    updated = await join_task(db, task, actor.id)
    return SuccessResponse(
        message="Joined task",
        data=TaskResponse.model_validate(updated),
    )


@router.delete(
    "/{task_id}/collaborators", response_model=SuccessResponse[TaskResponse]
)
async def leave_task_endpoint(
    task_id: UUID,
    db: DbSessionDep,
    actor: CurrentActorDep,
) -> SuccessResponse[TaskResponse]:
    """
    Remove the authenticated actor as a collaborator of a task.

    Idempotent (a no-op if not currently a collaborator), independent of
    `Task.version`, legal in any status, and never changes `Task.status`.

    Args:
        task_id: The task to leave.
        db: Request-scoped async database session.
        actor: The authenticated actor leaving.

    Returns:
        SuccessResponse[TaskResponse]: The task with its updated
        collaborator list.
    """
    task = await get_task_or_404(db, task_id)
    updated = await leave_task(db, task, actor.id)
    return SuccessResponse(
        message="Left task",
        data=TaskResponse.model_validate(updated),
    )


@router.post(
    "/{task_id}/dependencies", response_model=SuccessResponse[TaskResponse]
)
async def add_dependency_endpoint(
    task_id: UUID,
    payload: TaskDependencyCreateRequest,
    db: DbSessionDep,
    _actor: CurrentActorDep,
) -> SuccessResponse[TaskResponse]:
    """
    Register another task as a blocker of this task.

    Purely a reference (docs/04-arquitetura-tecnica.md §4): idempotent,
    independent of `Task.version`, legal in any status, and never
    changes `Task.status` — no transition is gated by it.

    Args:
        task_id: The task being blocked.
        payload: The blocking task's id.
        db: Request-scoped async database session.
        _actor: Authenticated actor (session-validation gate).

    Returns:
        SuccessResponse[TaskResponse]: The task with its updated
        `blocked_by` list.

    Raises:
        NotFoundException: If `task_id` or `depends_on_task_id` doesn't
            exist.
        ValidationException: If `depends_on_task_id` equals `task_id`.
    """
    task = await get_task_or_404(db, task_id)
    updated = await add_dependency(db, task, payload.depends_on_task_id)
    return SuccessResponse(
        message="Dependency added",
        data=TaskResponse.model_validate(updated),
    )


@router.delete(
    "/{task_id}/dependencies/{depends_on_task_id}",
    response_model=SuccessResponse[TaskResponse],
)
async def remove_dependency_endpoint(
    task_id: UUID,
    depends_on_task_id: UUID,
    db: DbSessionDep,
    _actor: CurrentActorDep,
) -> SuccessResponse[TaskResponse]:
    """
    Remove a blocker reference from this task.

    Idempotent (a no-op if it wasn't a blocker), independent of
    `Task.version`, legal in any status, and never changes `Task.status`.

    Args:
        task_id: The task being unblocked.
        depends_on_task_id: The blocking task's id to remove.
        db: Request-scoped async database session.
        _actor: Authenticated actor.

    Returns:
        SuccessResponse[TaskResponse]: The task with its updated
        `blocked_by` list.

    Raises:
        NotFoundException: If `task_id` doesn't exist.
    """
    task = await get_task_or_404(db, task_id)
    updated = await remove_dependency(db, task, depends_on_task_id)
    return SuccessResponse(
        message="Dependency removed",
        data=TaskResponse.model_validate(updated),
    )


@router.get("/{task_id}", response_model=SuccessResponse[TaskDetailResponse])
async def get_task_detail_endpoint(
    task_id: UUID,
    db: DbSessionDep,
    _actor: CurrentActorDep,
) -> SuccessResponse[TaskDetailResponse]:
    """
    Full Detalhe da Tarefa payload: fields, comments, transition history,
    and code artifacts (empty until ticket 08 adds writes).

    Args:
        task_id: The task to fetch.
        db: Request-scoped async database session.
        _actor: Authenticated actor (session-validation gate).

    Returns:
        SuccessResponse[TaskDetailResponse]: The full task detail.

    Raises:
        NotFoundException: If `task_id` doesn't exist.
    """
    task = await get_task_or_404(db, task_id)
    return SuccessResponse(data=TaskDetailResponse.model_validate(task))


@router.patch("/{task_id}", response_model=SuccessResponse[TaskResponse])
async def update_task_endpoint(
    task_id: UUID,
    payload: TaskUpdateRequest,
    db: DbSessionDep,
    _actor: CurrentActorDep,
) -> SuccessResponse[TaskResponse]:
    """
    Edit scalar task fields, guarded by optimistic lock on `version`.

    `status` is never editable here — see `TaskUpdateRequest` docstring.

    Args:
        task_id: The task being edited.
        payload: `version` plus any subset of the editable fields.
        db: Request-scoped async database session.
        _actor: Authenticated actor (session-validation gate; no
            per-role restriction yet — every field is freely editable in
            the MVP, docs/tickets/detalhe-tarefa.md req.1).

    Returns:
        SuccessResponse[TaskResponse]: The task with its edits applied
        and `version` incremented.

    Raises:
        NotFoundException: If `task_id` doesn't exist.
        OptimisticLockException: If `payload.version` no longer matches
            the row's current version.
    """
    fields = payload.model_dump(exclude_unset=True, exclude={"version"})
    updated = await update_task_fields(db, task_id, payload.version, fields)
    return SuccessResponse(
        message="Task updated", data=TaskResponse.model_validate(updated)
    )


@router.get(
    "/{task_id}/next-status",
    response_model=SuccessResponse[NextStatusResponse],
)
async def get_next_status_endpoint(
    task_id: UUID,
    db: DbSessionDep,
    _actor: CurrentActorDep,
) -> SuccessResponse[NextStatusResponse]:
    """
    The flow-graph-derived "próximo status sugerido" shortcut, plus every
    legal destination from the task's current status.

    Args:
        task_id: The task to compute suggestions for.
        db: Request-scoped async database session.
        _actor: Authenticated actor (session-validation gate).

    Returns:
        SuccessResponse[NextStatusResponse]: The suggestion and the full
        valid-transitions set, both derived from `TransitionService`'s
        real graph — never a fixed/static order.

    Raises:
        NotFoundException: If `task_id` doesn't exist.
    """
    task = await get_task_or_404(db, task_id)
    return SuccessResponse(
        data=NextStatusResponse(
            suggested=TransitionService.suggested_next_status(task.status),
            valid_transitions=TransitionService.valid_transitions(task.status),
        )
    )


@router.post(
    "/{task_id}/comments",
    response_model=SuccessResponse[CommentResponse],
    status_code=status.HTTP_201_CREATED,
)
async def create_comment_endpoint(
    task_id: UUID,
    payload: CommentCreateRequest,
    db: DbSessionDep,
    actor: CurrentActorDep,
    event_bus: EventBusDep,
) -> SuccessResponse[CommentResponse]:
    """
    Add a freestanding comment to a task's thread.

    A comment linked to a status change (`transition_id` set) is written
    automatically by `POST /tasks/{task_id}/transitions` instead — this
    endpoint always creates a comment with `transition_id = null`.

    Args:
        task_id: The task being commented on.
        payload: Comment text.
        db: Request-scoped async database session.
        actor: The authenticated actor authoring the comment.
        event_bus: Real-time fan-out sink (ticket 06).

    Returns:
        SuccessResponse[CommentResponse]: The created comment, author
        embedded — the frontend appends this directly to the thread
        without refetching the whole task.

    Raises:
        NotFoundException: If `task_id` doesn't exist.
    """
    task = await get_task_or_404(db, task_id)
    comment = await create_comment(db, task, actor.id, payload.body, event_bus)
    return SuccessResponse(
        message="Comment added", data=CommentResponse.model_validate(comment)
    )
