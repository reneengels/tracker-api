"""
File: comment.py
Project: tracker-api
Created: Sunday, 12th July 2026
Author: Rene Engels

Copyright (c) 2025 Factory. All rights reserved.
"""

from datetime import datetime
import uuid

from sqlalchemy import DateTime, ForeignKey, Text, func
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db import Base


class Comment(Base):
    """
    A comment on a task.

    `transition_id` links a comment to the status transition it was
    written alongside (e.g. the optional reason text on a Rework move,
    written here by `TransitionService` — see ticket 03). It is nullable
    because most comments (ticket 05's full thread) are freestanding,
    not tied to a status change.
    """

    __tablename__ = "comment"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    task_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("task.id"), nullable=False, index=True
    )
    author_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("actor.id"), nullable=False
    )
    body: Mapped[str] = mapped_column(Text, nullable=False)
    transition_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("status_transition.id"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    author: Mapped["Actor"] = relationship(  # noqa: F821, UP037
        "Actor", lazy="selectin", viewonly=True
    )
