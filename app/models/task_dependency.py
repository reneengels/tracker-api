"""
File: task_dependency.py
Project: tracker-api
Created: Sunday, 12th July 2026
Author: Rene Engels

Copyright (c) 2025 Factory. All rights reserved.
"""

from datetime import datetime
import uuid

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, func
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base


class TaskDependency(Base):
    """
    A "blocked by" reference — N:N self-join row between two `Task` rows.

    `task_id` is the blocked task, `depends_on_task_id` is the task
    blocking it. Purely informational (docs/04-arquitetura-tecnica.md §4):
    no transition of `Task.status` is gated by this table,
    consistent with the MVP's "free transitions, everything editable"
    stance — it only surfaces as a reference plus a visual indicator.
    """

    __tablename__ = "task_dependency"
    __table_args__ = (
        CheckConstraint(
            "task_id <> depends_on_task_id",
            name="ck_task_dependency_no_self_reference",
        ),
    )

    task_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("task.id"), primary_key=True
    )
    depends_on_task_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("task.id"), primary_key=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
