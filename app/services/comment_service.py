"""
File: comment_service.py
Project: tracker-api
Created: Sunday, 12th July 2026
Author: Rene Engels

Copyright (c) 2025 Factory. All rights reserved.
"""

import uuid

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Comment, Task


async def create_comment(
    db: AsyncSession, task: Task, author_id: uuid.UUID, body: str
) -> Comment:
    """
    Add a freestanding comment to a task (`transition_id` is always
    `None` here — a comment linked to a status change is written by
    `TransitionService.transition`, not this path).

    Args:
        db: Request-scoped async database session.
        task: The task being commented on.
        author_id: The authenticated actor writing the comment.
        body: Comment text.

    Returns:
        Comment: The created comment, with `author` eagerly loaded (a
        fresh `SELECT` rather than `db.refresh`, so the `lazy="selectin"`
        relationship is populated for immediate serialization).
    """
    comment = Comment(task_id=task.id, author_id=author_id, body=body)
    db.add(comment)
    await db.commit()

    result = await db.execute(select(Comment).where(Comment.id == comment.id))
    return result.scalar_one()
