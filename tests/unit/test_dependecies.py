"""
File: test_dependecies.py
Project: tracker-api
Created: Sunday, 12th July 2026
Author: Rene Engels

Copyright (c) 2025 Factory. All rights reserved.
"""

from collections.abc import AsyncGenerator

from fastapi.security import HTTPAuthorizationCredentials
import pytest
from sqlalchemy.ext.asyncio import (
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from app.core import UnauthorizedException
from app.core.security import create_access_token, hash_password
from app.db import Base
from app.dependecies import get_current_actor
from app.models import Actor, ActorRole, ActorType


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


def _bearer(token: str) -> HTTPAuthorizationCredentials:
    return HTTPAuthorizationCredentials(scheme="Bearer", credentials=token)


@pytest.mark.unit
class TestGetCurrentActor:
    """The session-validation dependency behind every protected endpoint."""

    async def test_valid_token_resolves_the_real_actor(
        self, db_session: AsyncSession
    ) -> None:
        """A valid access token for a real (UUID-keyed) actor resolves it.

        Regression test: `Actor.id` is a native `Uuid` column, so the
        dependency must convert the JWT's stringified `sub` claim back to a
        `uuid.UUID` before querying — comparing it as a bare string raises
        at the DBAPI layer instead of returning the actor.
        """
        actor = Actor(
            type=ActorType.HUMAN,
            name="Test PO",
            email="po@factory.dev",
            role=ActorRole.PO,
            active=True,
            password_hash=hash_password("s3cr3t"),
        )
        db_session.add(actor)
        await db_session.commit()
        await db_session.refresh(actor)

        token = create_access_token(str(actor.id), actor.role.value)

        resolved = await get_current_actor(db_session, _bearer(token))

        assert resolved.id == actor.id

    async def test_missing_credentials_raise_unauthorized(
        self, db_session: AsyncSession
    ) -> None:
        """No bearer credentials at all is rejected, not a crash."""
        with pytest.raises(UnauthorizedException):
            await get_current_actor(db_session, None)

    async def test_malformed_token_raises_unauthorized(
        self, db_session: AsyncSession
    ) -> None:
        """A token that isn't a valid JWT is rejected cleanly."""
        with pytest.raises(UnauthorizedException):
            await get_current_actor(db_session, _bearer("not-a-jwt"))

    async def test_token_for_a_deleted_actor_raises_unauthorized(
        self, db_session: AsyncSession
    ) -> None:
        """A structurally valid token with no matching actor row is rejected."""
        token = create_access_token(
            "00000000-0000-0000-0000-000000000000", "PO"
        )

        with pytest.raises(UnauthorizedException):
            await get_current_actor(db_session, _bearer(token))
