"""
File: workflow_config.py
Project: tracker-api
Created: Sunday, 12th July 2026
Author: Rene Engels

Copyright (c) 2025 Factory. All rights reserved.
"""

from sqlalchemy import Integer
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base, pg_enum
from app.models.task import TaskStatus


class WorkflowConfig(Base):
    """
    Per-status WIP limit configuration.

    One row per `TaskStatus`, seeded with `wip_limit=NULL` (unconfigured —
    never gates anything) for all 10 statuses by the ticket-03 migration.
    Only `REVIEW_HUMANO` and `QA` are actually read by `TransitionService`'s
    Backlog→Fila gate in the MVP (docs/02-workflow-scrumban.md §6), but the
    table covers every status since the Admin-facing editor (ticket 12)
    exposes the same shape uniformly rather than special-casing two rows.
    No write endpoint exists yet — that's ticket 12's job.
    """

    __tablename__ = "workflow_config"

    status: Mapped[TaskStatus] = mapped_column(
        pg_enum(TaskStatus, name="task_status", native_enum=True),
        primary_key=True,
    )
    wip_limit: Mapped[int | None] = mapped_column(Integer, nullable=True)
