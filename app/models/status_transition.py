"""
File: status_transition.py
Project: tracker-api
Created: Sunday, 12th July 2026
Author: Rene Engels

Copyright (c) 2025 Factory. All rights reserved.
"""

from datetime import datetime
import uuid

from sqlalchemy import DDL, DateTime, ForeignKey, Text, event, func
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db import Base, pg_enum
from app.models.task import TaskStatus


class StatusTransition(Base):
    """
    Append-only log of every `Task.status` change.

    Primary enforcement: no route or service method in this codebase
    performs an UPDATE or DELETE against this table. A Postgres trigger
    (registered below, only on the `postgresql` dialect) is defense in
    depth against anything bypassing the app layer.
    """

    __tablename__ = "status_transition"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    task_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("task.id"), nullable=False, index=True
    )
    from_status: Mapped[TaskStatus] = mapped_column(
        pg_enum(TaskStatus, name="task_status", native_enum=True),
        nullable=False,
    )
    to_status: Mapped[TaskStatus] = mapped_column(
        pg_enum(TaskStatus, name="task_status", native_enum=True),
        nullable=False,
    )
    actor_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("actor.id"), nullable=False
    )
    reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    actor: Mapped["Actor"] = relationship(  # noqa: F821, UP037
        "Actor", lazy="selectin", viewonly=True
    )


# Registered here (not just in the Alembic migration) so the same
# Postgres-only append-only guard is created whether the schema comes from
# `alembic upgrade head` (production/CI) or `Base.metadata.create_all`
# (this repo's integration-test fixtures) — `execute_if(dialect=...)` keeps
# it a no-op against the SQLite engine used by the unit-test suite.
#
# `%%` (not a single `%`) is deliberate here, unlike the equivalent literal
# SQL string in the migration (`op.execute("...")`, a plain string sent
# to Postgres as-is): SQLAlchemy's `DDL` class performs its own `%`-style
# substitution against a context dict before the string ever reaches
# Postgres, so `%%` is what actually produces the single literal `%` that
# plpgsql's `RAISE` format string needs for its one `TG_OP` argument.
_APPEND_ONLY_FUNCTION = DDL(
    """
    CREATE OR REPLACE FUNCTION status_transition_append_only()
    RETURNS TRIGGER AS $$
    BEGIN
        RAISE EXCEPTION
            'status_transition is append-only: %% not allowed', TG_OP;
    END;
    $$ LANGUAGE plpgsql
    """
)
_APPEND_ONLY_TRIGGER = DDL(
    """
    CREATE TRIGGER status_transition_no_update_delete
    BEFORE UPDATE OR DELETE ON status_transition
    FOR EACH ROW EXECUTE FUNCTION status_transition_append_only()
    """
)

event.listen(
    StatusTransition.__table__,
    "after_create",
    _APPEND_ONLY_FUNCTION.execute_if(dialect="postgresql"),
)
event.listen(
    StatusTransition.__table__,
    "after_create",
    _APPEND_ONLY_TRIGGER.execute_if(dialect="postgresql"),
)
