"""
File: comment_service.py
Project: tracker-api
Created: Sunday, 12th July 2026
Author: Rene Engels

Copyright (c) 2025 Factory. All rights reserved.
"""

from datetime import UTC, datetime
import uuid

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Comment, Task
from app.services.event_bus import EventBus, InMemoryEventBus

# See transition_service.py for why this default exists: a shared,
# unsubscribed instance for callers that don't care about fan-out.
_DEFAULT_EVENT_BUS = InMemoryEventBus()


async def create_comment(
    db: AsyncSession,
    task: Task,
    author_id: uuid.UUID,
    body: str,
    event_bus: EventBus = _DEFAULT_EVENT_BUS,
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
        event_bus: Real-time fan-out sink (ticket 06); publishes a
            `comment_created` event. Defaults to a shared, unsubscribed
            instance for callers that don't care.

    Returns:
        Comment: The created comment, with `author` eagerly loaded (a
        fresh `SELECT` rather than `db.refresh`, so the `lazy="selectin"`
        relationship is populated for immediate serialization).
    """
    comment_id = uuid.uuid4()
    comment = Comment(
        id=comment_id, task_id=task.id, author_id=author_id, body=body
    )
    db.add(comment)

    await event_bus.publish(
        db,
        {
            "event": "comment_created",
            "task_id": str(task.id),
            "comment_id": str(comment_id),
            "author_id": str(author_id),
            "created_at": datetime.now(UTC).isoformat(),
            "transition_id": None,
        },
    )

    await db.commit()

    result = await db.execute(select(Comment).where(Comment.id == comment_id))
    return result.scalar_one()
