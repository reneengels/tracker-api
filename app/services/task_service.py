"""
File: task_service.py
Project: tracker-api
Created: Sunday, 12th July 2026
Author: Rene Engels

Copyright (c) 2025 Factory. All rights reserved.
"""

from typing import Any
import uuid

from sqlalchemy import select, text, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core import NotFoundException, OptimisticLockException
from app.models import DemandSource, Task

# `Task.blocked_by` is a self-referential many-to-many relationship
# (secondary="task_dependency"); its declarative `lazy="selectin"` mapper
# default silently fails to apply under real async Postgres (it works
# under SQLite, which hid this until Postgres was actually available to
# test against) — accessing it then raises MissingGreenlet during
# serialization. Explicit eager-load options make every Task-returning
# query correct regardless of that mapper-level quirk.
_TASK_EAGER_OPTIONS = (
    selectinload(Task.collaborators),
    selectinload(Task.blocked_by),
)

TASK_KEY_SEQUENCE = "task_key_seq"


def format_task_key(sequence_value: int) -> str:
    """
    Render a raw sequence value as the human-readable task key.

    Args:
        sequence_value: The integer value pulled from `task_key_seq`.

    Returns:
        str: Readable key, e.g. `FAC-123`.
    """
    return f"FAC-{sequence_value}"


async def _next_task_key(db: AsyncSession) -> str:
    """Pull the next value from the Postgres `task_key_seq` sequence."""
    result = await db.execute(text(f"SELECT nextval('{TASK_KEY_SEQUENCE}')"))
    return format_task_key(result.scalar_one())


async def create_task(
    db: AsyncSession,
    title: str,
    description: str | None,
    demand_source: DemandSource | None = None,
) -> Task:
    """
    Create a task with the minimal human-supplied fields.

    All other fields take their model defaults: `status=TRIAGEM`,
    `priority=NORMAL`, `type=FEATURE`, `demand_source=PO`,
    `return_count=0`.

    Args:
        db: Request-scoped async database session.
        title: Task title.
        description: Optional markdown description.
        demand_source: Explicit demand source (e.g. `AGENTE_PO` for the
            Agente PO MCP persona, ticket 09). `None` (the REST endpoint's
            behavior, unchanged) leaves it to the model's `PO` default.

    Returns:
        Task: The newly created, persisted task.
    """
    kwargs: dict[str, object] = {}
    if demand_source is not None:
        kwargs["demand_source"] = demand_source
    task = Task(
        task_key=await _next_task_key(db),
        title=title,
        description=description,
        **kwargs,
    )
    db.add(task)
    await db.commit()
    await db.refresh(task)
    return task


async def list_tasks(db: AsyncSession) -> list[Task]:
    """
    List every task, unfiltered.

    Args:
        db: Request-scoped async database session.

    Returns:
        list[Task]: All tasks. Filtering/pagination arrive in ticket 10.
    """
    result = await db.execute(
        select(Task).order_by(Task.created_at).options(*_TASK_EAGER_OPTIONS)
    )
    return list(result.scalars().all())


async def get_task_or_404(db: AsyncSession, task_id: uuid.UUID) -> Task:
    """
    Fetch a task by id.

    Args:
        db: Request-scoped async database session.
        task_id: The task's UUID.

    Returns:
        Task: The matching task.

    Raises:
        NotFoundException: If no task with that id exists.
    """
    result = await db.execute(
        select(Task).where(Task.id == task_id).options(*_TASK_EAGER_OPTIONS)
    )
    task = result.scalar_one_or_none()
    if task is None:
        raise NotFoundException(f"Task {task_id!s} not found")
    return task


async def update_task_fields(
    db: AsyncSession,
    task_id: uuid.UUID,
    version: int,
    fields: dict[str, Any],
) -> Task:
    """
    Apply a partial scalar-field edit guarded by optimistic lock.

    Mirrors the ticket's literal SQL pattern
    (`WHERE id = :id AND version = :v`): a single conditional UPDATE that
    only succeeds if the caller's believed `version` still matches the
    row's current value, incrementing it by one on success. `status` must
    never be one of `fields` — it is not a valid target for this
    conditional UPDATE and must go through `TransitionService` instead.

    Args:
        db: Request-scoped async database session.
        task_id: The task being edited.
        version: The version the caller last saw.
        fields: Column name -> new value, for any subset of the editable
            scalar fields (already validated/whitelisted by
            `TaskUpdateRequest`).

    Returns:
        Task: The freshly reloaded task, fields applied.

    Raises:
        NotFoundException: If no task with `task_id` exists.
        OptimisticLockException: If the row's current `version` doesn't
            match `version` — someone else edited it first.
    """
    result = await db.execute(
        update(Task)
        .where(Task.id == task_id, Task.version == version)
        .values(**fields, version=Task.version + 1)
    )
    if result.rowcount == 0:
        await get_task_or_404(
            db, task_id
        )  # raises NotFoundException if missing
        raise OptimisticLockException()

    await db.commit()
    return await get_task_or_404(db, task_id)
