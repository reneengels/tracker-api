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
    TaskResponse,
    TaskTransitionRequest,
)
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
