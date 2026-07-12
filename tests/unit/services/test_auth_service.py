"""
File: test_auth_service.py
Project: tracker-api
Created: Sunday, 12th July 2026
Author: Rene Engels

Copyright (c) 2025 Factory. All rights reserved.
"""

from collections.abc import AsyncGenerator

import pytest
from sqlalchemy.ext.asyncio import (
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from app.core.security import TokenType, decode_token, hash_password
from app.db import Base
from app.models import Actor, ActorRole, ActorType
from app.services.auth_service import authenticate_actor, issue_tokens


@pytest.fixture
async def db_session() -> AsyncGenerator[AsyncSession]:
    """
    A real, isolated SQLAlchemy async session backed by in-memory SQLite.

    Exercises the actual ORM query in `authenticate_actor` (not a mock),
    while staying fast/isolated per the `unit` marker — Postgres-specific
    behaviour (native enum types, etc.) is covered separately by the
    Postgres-backed integration test.
    """
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    session_factory = async_sessionmaker(bind=engine, expire_on_commit=False)
    async with session_factory() as session:
        yield session

    await engine.dispose()


async def _seed_human(
    db: AsyncSession,
    *,
    email: str = "po@factory.dev",
    password: str = "correct horse",
    role: ActorRole = ActorRole.PO,
    active: bool = True,
) -> Actor:
    actor = Actor(
        type=ActorType.HUMAN,
        name="Test PO",
        email=email,
        role=role,
        active=active,
        password_hash=hash_password(password),
    )
    db.add(actor)
    await db.commit()
    await db.refresh(actor)
    return actor


@pytest.mark.unit
class TestAuthenticateActor:
    """Login credential verification against the ACTOR table."""

    async def test_valid_credentials_return_the_actor(
        self, db_session: AsyncSession
    ) -> None:
        """Correct email/password returns the matching actor."""
        seeded = await _seed_human(db_session)

        actor = await authenticate_actor(
            db_session, "po@factory.dev", "correct horse"
        )

        assert actor is not None
        assert actor.id == seeded.id
        assert actor.role == ActorRole.PO

    async def test_wrong_password_returns_none(
        self, db_session: AsyncSession
    ) -> None:
        """A wrong password never matches, even for a real actor."""
        await _seed_human(db_session)

        actor = await authenticate_actor(
            db_session, "po@factory.dev", "wrong password"
        )

        assert actor is None

    async def test_unknown_email_returns_none(
        self, db_session: AsyncSession
    ) -> None:
        """An email with no matching actor is rejected, not a 500."""
        actor = await authenticate_actor(
            db_session, "nobody@factory.dev", "anything"
        )

        assert actor is None

    async def test_inactive_actor_returns_none(
        self, db_session: AsyncSession
    ) -> None:
        """A deactivated actor cannot log in even with the right password."""
        await _seed_human(db_session, active=False)

        actor = await authenticate_actor(
            db_session, "po@factory.dev", "correct horse"
        )

        assert actor is None

    async def test_ai_agent_actor_cannot_log_in_with_a_password(
        self, db_session: AsyncSession
    ) -> None:
        """AI-agent actors have no password and can't use this login path."""
        agent = Actor(
            type=ActorType.AI_AGENT,
            name="Agent Smith",
            email=None,
            role=ActorRole.AI_AGENT,
            active=True,
            password_hash=None,
        )
        db_session.add(agent)
        await db_session.commit()

        actor = await authenticate_actor(
            db_session, "agent@factory.dev", "irrelevant"
        )

        assert actor is None


@pytest.mark.unit
class TestIssueTokens:
    """Token pair issuance carries the actor's identity and role."""

    async def test_issued_tokens_embed_actor_id_and_role(
        self, db_session: AsyncSession
    ) -> None:
        """Both access and refresh tokens carry the actor's id and role."""
        actor = await _seed_human(db_session, role=ActorRole.QA)

        access_token, refresh_token = issue_tokens(actor)

        access_payload = decode_token(access_token, TokenType.ACCESS)
        refresh_payload = decode_token(refresh_token, TokenType.REFRESH)

        assert access_payload["sub"] == str(actor.id)
        assert access_payload["role"] == "QA"
        assert refresh_payload["sub"] == str(actor.id)
        assert refresh_payload["role"] == "QA"
