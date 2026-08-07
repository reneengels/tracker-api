"""
File: agent_token.py
Project: tracker-api
Created: Sunday, 12th July 2026
Author: Rene Engels

Copyright (c) 2025 Factory. All rights reserved.
"""

from datetime import datetime
import uuid

from sqlalchemy import JSON, Boolean, DateTime, ForeignKey, String, func
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base


class AgentToken(Base):
    """
    An opaque service token authenticating one AI agent over MCP.

    Individual per agent — never shared by pool/type
    (docs/04-arquitetura-tecnica.md §8) — so every MCP action is
    attributable to a single `Actor` (`type=ai_agent`), the same way a
    human's JWT attributes REST actions to them. `token_hash` is a SHA-256
    digest, not a slow per-attempt password hash: this is a lookup-by-hash
    credential (like an API key), verified by an indexed equality query,
    not a rate-limited login attempt.

    Full admin CRUD (create/revoke via a UI) is ticket 12's job — this
    ticket only needs the table, verification, and a plain internal
    minting helper for tests/seeding.
    """

    __tablename__ = "agent_token"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    actor_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("actor.id"), nullable=False, index=True
    )
    token_hash: Mapped[str] = mapped_column(
        String, nullable=False, unique=True, index=True
    )
    # List of permitted MCP tool names, e.g. ["list_backlog", "claim_task",
    # "get_task_detail"]. JSON rather than a Postgres ARRAY for the same
    # portability reason as Task.tags (SQLite-backed unit tests + real
    # Postgres integration tests share one column type).
    scope: Mapped[list[str]] = mapped_column(JSON, nullable=False)
    active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
