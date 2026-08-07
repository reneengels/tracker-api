"""
File: code_artifact.py
Project: tracker-api
Created: Sunday, 12th July 2026
Author: Rene Engels

Copyright (c) 2025 Factory. All rights reserved.
"""

from datetime import datetime
import enum
import uuid

from sqlalchemy import DateTime, ForeignKey, String, func
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db import Base, pg_enum


class CodeArtifactKind(enum.StrEnum):
    """What kind of code reference an artifact points to."""

    PR = "PR"
    BRANCH = "BRANCH"
    COMMIT = "COMMIT"


class CodeArtifact(Base):
    """
    A PR/branch/commit reference attached to a task.

    Ticket 05 only defines the schema and read path (embedded in
    `TaskDetailResponse.code_artifacts`, always empty for now) — the write
    path (humans and, later, MCP agents adding these) is ticket 08's job.
    """

    __tablename__ = "code_artifact"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    task_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("task.id"), nullable=False, index=True
    )
    kind: Mapped[CodeArtifactKind] = mapped_column(
        pg_enum(CodeArtifactKind, name="code_artifact_kind", native_enum=True),
        nullable=False,
    )
    url: Mapped[str] = mapped_column(String, nullable=False)
    label: Mapped[str] = mapped_column(String, nullable=False)
    created_by_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("actor.id"), nullable=False
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    created_by: Mapped["Actor"] = relationship(  # noqa: F821, UP037
        "Actor", lazy="selectin", viewonly=True
    )
