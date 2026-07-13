"""
File: collaborator_service.py
Project: tracker-api
Created: Sunday, 12th July 2026
Author: Rene Engels

Copyright (c) 2025 Factory. All rights reserved.
"""

import uuid

from sqlalchemy import delete
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Task, TaskActor


def _insert_ignoring_conflict(bind_dialect_name: str):
    """
    Pick the dialect-appropriate `INSERT ... ON CONFLICT DO NOTHING`
    builder.

    Both the real Postgres backend and the SQLite-backed unit tests need
    to run the same idempotent-join logic, and each dialect exposes its
    own `insert()` construct with `on_conflict_do_nothing()`.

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


async def join_task(db: AsyncSession, task: Task, actor_id: uuid.UUID) -> Task:
    """
    Add an actor as a collaborator of a task — idempotent (`INSERT ...
    ON CONFLICT DO NOTHING`), independent of `Task.version`, and legal in
    any status (docs/04-arquitetura-tecnica.md §5 contract #2). Never
    touches `task.status`.

    Args:
        db: Request-scoped async database session.
        task: The task to join.
        actor_id: The authenticated actor joining.

    Returns:
        Task: The task, so callers can respond with its fresh
        collaborator list.
    """
    insert = _insert_ignoring_conflict(db.bind.dialect.name)
    stmt = (
        insert(TaskActor)
        .values(task_id=task.id, actor_id=actor_id)
        .on_conflict_do_nothing(index_elements=["task_id", "actor_id"])
    )
    await db.execute(stmt)
    await db.commit()
    # The INSERT above bypasses the ORM relationship, so `task.collaborators`
    # (already loaded before this call) is stale until explicitly refreshed.
    await db.refresh(task, attribute_names=["collaborators"])
    return task


async def leave_task(db: AsyncSession, task: Task, actor_id: uuid.UUID) -> Task:
    """
    Remove an actor as a collaborator of a task — idempotent (deleting a
    row that doesn't exist is a no-op, not an error), independent of
    `Task.version`, legal in any status. Never touches `task.status`.

    Args:
        db: Request-scoped async database session.
        task: The task to leave.
        actor_id: The authenticated actor leaving.

    Returns:
        Task: The task, so callers can respond with its fresh
        collaborator list.
    """
    await db.execute(
        delete(TaskActor).where(
            TaskActor.task_id == task.id, TaskActor.actor_id == actor_id
        )
    )
    await db.commit()
    # Same staleness as `join_task` above — refresh before returning.
    await db.refresh(task, attribute_names=["collaborators"])
    return task
