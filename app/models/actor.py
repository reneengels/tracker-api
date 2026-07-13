"""
File: actor.py
Project: tracker-api
Created: Sunday, 12th July 2026
Author: Rene Engels

Copyright (c) 2025 Factory. All rights reserved.
"""

from datetime import datetime
import enum
import uuid

from sqlalchemy import Boolean, DateTime, String, func
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base, pg_enum


class ActorType(enum.StrEnum):
    """Whether an actor is a human user or an AI agent."""

    HUMAN = "human"
    AI_AGENT = "ai_agent"


class ActorRole(enum.StrEnum):
    """Role held by an actor, used for RBAC and JWT claims."""

    PO = "PO"
    DEV = "Dev"
    QA = "QA"
    ADMIN = "Admin"
    AI_AGENT = "AI_Agent"


class Actor(Base):
    """
    A human user or AI agent — the single "who did this" identity across the
    system (tasks, comments, transitions, code artifacts all point here).

    `email` and `password_hash` are only populated for human actors that log
    in via username/password (this ticket); AI agents authenticate via a
    separate per-agent service token mechanism introduced in a later ticket
    and have no password.
    """

    __tablename__ = "actor"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    type: Mapped[ActorType] = mapped_column(
        pg_enum(ActorType, name="actor_type", native_enum=True), nullable=False
    )
    name: Mapped[str] = mapped_column(String, nullable=False)
    email: Mapped[str | None] = mapped_column(
        String, nullable=True, unique=True
    )
    role: Mapped[ActorRole] = mapped_column(
        pg_enum(ActorRole, name="actor_role", native_enum=True), nullable=False
    )
    active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    password_hash: Mapped[str | None] = mapped_column(String, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
