"""
File: test_agent_token_service.py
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

from app.db import Base
from app.models import Actor, ActorRole, ActorType
from app.services.agent_token_service import (
    create_agent_token,
    resolve_agent_token,
)


@pytest.fixture
async def db_session() -> AsyncGenerator[AsyncSession]:
    """Real, isolated SQLAlchemy async session backed by in-memory SQLite."""
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    session_factory = async_sessionmaker(bind=engine, expire_on_commit=False)
    async with session_factory() as session:
        yield session

    await engine.dispose()


async def _seed_agent_actor(db: AsyncSession) -> Actor:
    """Create and persist a minimal AI-agent Actor."""
    actor = Actor(
        type=ActorType.AI_AGENT, name="Agent Smith", role=ActorRole.AI_AGENT
    )
    db.add(actor)
    await db.commit()
    await db.refresh(actor)
    return actor


class TestCreateAgentToken:
    """Minting an opaque token for an agent actor."""

    async def test_mints_a_token_resolvable_back_to_the_actor(
        self, db_session: AsyncSession
    ) -> None:
        """The minted raw token resolves back to its actor and scope."""
        actor = await _seed_agent_actor(db_session)
        scope = ["list_backlog", "claim_task"]

        raw_token, _ = await create_agent_token(db_session, actor.id, scope)

        resolved = await resolve_agent_token(db_session, raw_token)
        assert resolved is not None
        assert resolved.actor_id == actor.id
        assert resolved.scope == scope
        assert resolved.active is True

    async def test_token_is_not_stored_in_plaintext(
        self, db_session: AsyncSession
    ) -> None:
        """Only the hash is persisted, never the raw token value."""
        actor = await _seed_agent_actor(db_session)
        raw_token, _ = await create_agent_token(db_session, actor.id, [])

        resolved = await resolve_agent_token(db_session, raw_token)
        assert resolved is not None
        assert resolved.token_hash != raw_token


class TestResolveAgentToken:
    """Looking up a presented token."""

    async def test_unknown_token_resolves_to_none(
        self, db_session: AsyncSession
    ) -> None:
        """A token that was never minted resolves to None."""
        assert await resolve_agent_token(db_session, "bogus") is None

    async def test_revoked_token_resolves_to_none(
        self, db_session: AsyncSession
    ) -> None:
        """A token flipped to inactive no longer resolves."""
        actor = await _seed_agent_actor(db_session)
        raw_token, _ = await create_agent_token(db_session, actor.id, [])

        resolved = await resolve_agent_token(db_session, raw_token)
        assert resolved is not None
        resolved.active = False
        await db_session.commit()

        assert await resolve_agent_token(db_session, raw_token) is None
