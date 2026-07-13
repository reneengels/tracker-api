"""
File: task.py
Project: tracker-api
Created: Sunday, 12th July 2026
Author: Rene Engels

Copyright (c) 2025 Factory. All rights reserved.
"""

from uuid import UUID

from fastapi import APIRouter, status

from app.db import DbSessionDep
from app.dependecies import CurrentActorDep
from app.schemas.api import (
    SuccessResponse,
    TaskCreateRequest,
    TaskDependencyCreateRequest,
    TaskResponse,
    TaskTransitionRequest,
)
from app.services.collaborator_service import join_task, leave_task
from app.services.dependency_service import add_dependency, remove_dependency
from app.services.task_service import create_task, get_task_or_404, list_tasks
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
) -> SuccessResponse[TaskResponse]:
    """
    Create a task with the minimal title/description fields.

    The task always starts in `TRIAGEM` — see `Task` model defaults.

    Args:
        payload: Title and optional description.
        db: Request-scoped async database session.
        _actor: Authenticated actor (session-validation gate; any
            authenticated actor may create a task in the MVP).

    Returns:
        SuccessResponse[TaskResponse]: The newly created task.
    """
    task = await create_task(db, payload.title, payload.description)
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


@router.post(
    "/{task_id}/transitions", response_model=SuccessResponse[TaskResponse]
)
async def transition_task_endpoint(
    task_id: UUID,
    payload: TaskTransitionRequest,
    db: DbSessionDep,
    actor: CurrentActorDep,
) -> SuccessResponse[TaskResponse]:
    """
    Move a task to a new status via `TransitionService`.

    Args:
        task_id: The task to move.
        payload: Destination status and optional reason.
        db: Request-scoped async database session.
        actor: Authenticated actor performing the move, recorded as
            `StatusTransition.actor_id`.

    Returns:
        SuccessResponse[TaskResponse]: The task with its updated status.

    Raises:
        NotFoundException: If `task_id` doesn't exist.
        InvalidTransitionException: If the move isn't a legal edge in the
            flow graph — the client should surface `message` verbatim.
    """
    task = await get_task_or_404(db, task_id)
    updated = await TransitionService.transition(
        db, task, payload.to_status, actor.id, payload.reason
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
