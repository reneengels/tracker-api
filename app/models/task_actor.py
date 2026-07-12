"""
File: task_actor.py
Project: tracker-api
Created: Sunday, 12th July 2026
Author: Rene Engels

Copyright (c) 2025 Factory. All rights reserved.
"""

from datetime import datetime
import uuid

from sqlalchemy import DateTime, ForeignKey, func
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base


class TaskActor(Base):
    """
    A collaborator on a task — N:N join row between `Task` and `Actor`.

    Ticket 04 scope only: this is the human join/leave contract (a pure
    set operation, idempotent, no `status` side-effect, valid in any
    status — docs/04-arquitetura-tecnica.md §5 contract #2). The MCP
    agent claim (contract #1, which couples joining with a conditional
    status transition) is a separate write path introduced in ticket 07;
    it reuses this same table but is not implemented here.
    """

    __tablename__ = "task_actor"

    task_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("task.id"), primary_key=True
    )
    actor_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("actor.id"), primary_key=True
    )
    added_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
