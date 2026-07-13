"""
File: dependency_service.py
Project: tracker-api
Created: Sunday, 12th July 2026
Author: Rene Engels

Copyright (c) 2025 Factory. All rights reserved.
"""

import uuid

from sqlalchemy import delete
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import ValidationException
from app.models import Task, TaskDependency
from app.services.task_service import get_task_or_404


def _insert_ignoring_conflict(bind_dialect_name: str):
    """
    Pick the dialect-appropriate `INSERT ... ON CONFLICT DO NOTHING`
    builder — same rationale as
    `collaborator_service._insert_ignoring_conflict`: both the real
    Postgres backend and the SQLite-backed unit tests need the same
    idempotent-insert logic.

    Args:
        bind_dialect_name: `db.bind.dialect.name`, e.g. "postgresql" or
            "sqlite".

    Returns:
        The dialect's `insert` function.
    """
    if bind_dialect_name == "postgresql":
        from sqlalchemy.dialects.postgresql import insert
    else:
        from sqlalchemy.dialects.sqlite import insert
    return insert


async def add_dependency(
    db: AsyncSession, task: Task, depends_on_task_id: uuid.UUID
) -> Task:
    """
    Register `depends_on_task_id` as a blocker of `task` — idempotent
    (`INSERT ... ON CONFLICT DO NOTHING`), independent of `Task.version`,
    legal in any status. Purely a reference: never touches `task.status`
    (docs/04-arquitetura-tecnica.md §4 — informational only, no
    transition is gated by it).

    Args:
        db: Request-scoped async database session.
        task: The task being blocked.
        depends_on_task_id: The blocking task's id.

    Returns:
        Task: The task, so callers can respond with its fresh
        `blocked_by` list.

    Raises:
        ValidationException: If `depends_on_task_id` is `task.id` itself
            — a task cannot block itself.
        NotFoundException: If no task with `depends_on_task_id` exists.
    """
    if depends_on_task_id == task.id:
        raise ValidationException(
            "Uma tarefa não pode ser bloqueada por si mesma"
        )

    await get_task_or_404(db, depends_on_task_id)

    insert = _insert_ignoring_conflict(db.bind.dialect.name)
    stmt = (
        insert(TaskDependency)
        .values(task_id=task.id, depends_on_task_id=depends_on_task_id)
        .on_conflict_do_nothing(
            index_elements=["task_id", "depends_on_task_id"]
        )
    )
    await db.execute(stmt)
    await db.commit()
    await db.refresh(task)
    return task


async def remove_dependency(
    db: AsyncSession, task: Task, depends_on_task_id: uuid.UUID
) -> Task:
    """
    Remove `depends_on_task_id` as a blocker of `task` — idempotent
    (deleting a row that doesn't exist is a no-op, not an error),
    independent of `Task.version`, legal in any status. Never touches
    `task.status`.

    Args:
        db: Request-scoped async database session.
        task: The task being unblocked.
        depends_on_task_id: The blocking task's id to remove.

    Returns:
        Task: The task, so callers can respond with its fresh
        `blocked_by` list.
    """
    await db.execute(
        delete(TaskDependency).where(
            TaskDependency.task_id == task.id,
            TaskDependency.depends_on_task_id == depends_on_task_id,
        )
    )
    await db.commit()
    await db.refresh(task)
    return task
