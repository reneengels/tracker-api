"""
File: task_label.py
Project: tracker-api
Created: Sunday, 12th July 2026
Author: Rene Engels

Copyright (c) 2025 Factory. All rights reserved.
"""

import uuid

from sqlalchemy import ForeignKey
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base


class TaskLabel(Base):
    """A task's label — N:N join row between `Task` and `Label`."""

    __tablename__ = "task_label"

    task_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("task.id"), primary_key=True
    )
    label_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("label.id"), primary_key=True
    )
