"""
File: task.py
Project: tracker-api
Created: Sunday, 12th July 2026
Author: Rene Engels

Copyright (c) 2025 Factory. All rights reserved.
"""

from datetime import date, datetime
import enum
import uuid

from sqlalchemy import (
    JSON,
    Date,
    DateTime,
    ForeignKey,
    Integer,
    Numeric,
    String,
    Text,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db import Base, pg_enum


class TaskStatus(enum.StrEnum):
    """The 10 statuses of the Scrumban flow, in flow order."""

    TRIAGEM = "TRIAGEM"
    BACKLOG = "BACKLOG"
    FILA = "FILA"
    REWORK = "REWORK"
    EM_PROGRESSO = "EM_PROGRESSO"
    REVIEW_AGENTICO = "REVIEW_AGENTICO"
    REVIEW_HUMANO = "REVIEW_HUMANO"
    QA = "QA"
    PRONTO = "PRONTO"
    REJEITADO_CANCELADO = "REJEITADO_CANCELADO"


TASK_STATUS_LABELS_PT: dict[TaskStatus, str] = {
    TaskStatus.TRIAGEM: "Triagem",
    TaskStatus.BACKLOG: "Backlog",
    TaskStatus.FILA: "Fila",
    TaskStatus.REWORK: "Rework",
    TaskStatus.EM_PROGRESSO: "Em Progresso",
    TaskStatus.REVIEW_AGENTICO: "Review Agêntico",
    TaskStatus.REVIEW_HUMANO: "Review Humano",
    TaskStatus.QA: "QA",
    TaskStatus.PRONTO: "Pronto",
    TaskStatus.REJEITADO_CANCELADO: "Rejeitado/Cancelado",
}


class TaskPriority(enum.StrEnum):
    """Task priority."""

    URGENT = "URGENT"
    HIGH = "HIGH"
    NORMAL = "NORMAL"
    LOW = "LOW"


class TaskType(enum.StrEnum):
    """Task type."""

    FEATURE = "FEATURE"
    AJUSTE = "AJUSTE"
    SUGESTAO = "SUGESTAO"
    REWORK = "REWORK"


class DemandSource(enum.StrEnum):
    """Where a task's demand originated from."""

    PO = "PO"
    BOT = "BOT"
    CANAL = "CANAL"
    AGENTE_PO = "AGENTE_PO"


class EstimateUnit(enum.StrEnum):
    """Unit for `estimate_value`. Only `POINTS` is used in the MVP."""

    POINTS = "POINTS"


class ReworkOriginStage(enum.StrEnum):
    """Which verification-chain stage a reworked task was returned from.

    Nullable on `Task` — only set once a task has actually gone through
    Rework (ticket 03 derives this automatically; this ticket only defines
    the column).
    """

    REVIEW_HUMANO = "REVIEW_HUMANO"
    QA = "QA"


class Task(Base):
    """
    A unit of work moving through the Scrumban flow.

    `status` is only ever written by `TransitionService` — see
    `app/services/transition_service.py` — never assigned directly, so
    every status change is paired with a `StatusTransition` row.
    """

    __tablename__ = "task"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    task_key: Mapped[str] = mapped_column(String, nullable=False, unique=True)
    title: Mapped[str] = mapped_column(String, nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    status: Mapped[TaskStatus] = mapped_column(
        pg_enum(TaskStatus, name="task_status", native_enum=True),
        nullable=False,
        default=TaskStatus.TRIAGEM,
    )
    priority: Mapped[TaskPriority] = mapped_column(
        pg_enum(TaskPriority, name="task_priority", native_enum=True),
        nullable=False,
        default=TaskPriority.NORMAL,
    )
    due_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    estimate_value: Mapped[float | None] = mapped_column(Numeric, nullable=True)
    estimate_unit: Mapped[EstimateUnit | None] = mapped_column(
        pg_enum(EstimateUnit, name="task_estimate_unit", native_enum=True),
        nullable=True,
    )
    type: Mapped[TaskType] = mapped_column(
        pg_enum(TaskType, name="task_type", native_enum=True),
        nullable=False,
        default=TaskType.FEATURE,
    )
    rework_origin_stage: Mapped[ReworkOriginStage | None] = mapped_column(
        pg_enum(
            ReworkOriginStage, name="task_rework_origin_stage", native_enum=True
        ),
        nullable=True,
    )
    last_return_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    return_count: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0
    )
    # Stored as JSON rather than a native Postgres ARRAY: this ticket only
    # needs the column to exist per the conceptual schema (no tag
    # read/write logic yet), and JSON keeps the type portable across the
    # SQLite-backed unit tests and the real Postgres integration tests.
    tags: Mapped[list[str] | None] = mapped_column(JSON, nullable=True)
    demand_source: Mapped[DemandSource] = mapped_column(
        pg_enum(DemandSource, name="task_demand_source", native_enum=True),
        nullable=False,
        default=DemandSource.PO,
    )
    parent_task_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("task.id"), nullable=True
    )
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False,
    )
    collaborators: Mapped[list["Actor"]] = relationship(  # noqa: F821, UP037
        "Actor",
        secondary="task_actor",
        lazy="selectin",
        viewonly=True,
        order_by="TaskActor.added_at",
    )
    blocked_by: Mapped[list["Task"]] = relationship(  # noqa: UP037
        "Task",
        secondary="task_dependency",
        primaryjoin="Task.id==TaskDependency.task_id",
        secondaryjoin="Task.id==TaskDependency.depends_on_task_id",
        lazy="selectin",
        viewonly=True,
        order_by="TaskDependency.created_at",
    )
    comments: Mapped[list["Comment"]] = relationship(  # noqa: F821, UP037
        "Comment",
        lazy="selectin",
        viewonly=True,
        order_by="Comment.created_at",
    )
    transitions: Mapped[list["StatusTransition"]] = relationship(  # noqa: F821, UP037
        "StatusTransition",
        lazy="selectin",
        viewonly=True,
        order_by="StatusTransition.created_at",
    )
    code_artifacts: Mapped[list["CodeArtifact"]] = relationship(  # noqa: F821, UP037
        "CodeArtifact",
        lazy="selectin",
        viewonly=True,
        order_by="CodeArtifact.created_at",
    )
    labels: Mapped[list["Label"]] = relationship(  # noqa: F821, UP037
        "Label",
        secondary="task_label",
        lazy="selectin",
        viewonly=True,
        order_by="Label.name",
    )
