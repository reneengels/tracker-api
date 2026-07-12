"""
File: task_service.py
Project: tracker-api
Created: Sunday, 12th July 2026
Author: Rene Engels

Copyright (c) 2025 Factory. All rights reserved.
"""

import uuid

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import NotFoundException
from app.models import Task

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
    db: AsyncSession, title: str, description: str | None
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

    Returns:
        Task: The newly created, persisted task.
    """
    task = Task(
        task_key=await _next_task_key(db), title=title, description=description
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
    result = await db.execute(select(Task).order_by(Task.created_at))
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
    result = await db.execute(select(Task).where(Task.id == task_id))
    task = result.scalar_one_or_none()
    if task is None:
        raise NotFoundException(f"Task {task_id!s} not found")
    return task
