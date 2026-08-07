"""
File: test_auth.py
Project: tracker-api
Created: Sunday, 12th July 2026
Author: Rene Engels

Copyright (c) 2025 Factory. All rights reserved.
"""

from collections.abc import AsyncGenerator, Generator

from httpx import ASGITransport, AsyncClient
import pytest
from sqlalchemy.exc import OperationalError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.security import hash_password
from app.db import Base, async_session_factory, engine, get_db_session
from app.main import app
from app.models import Actor, ActorRole, ActorType


@pytest.fixture
async def real_db_session() -> AsyncGenerator[AsyncSession]:
    """
    A session bound to the real Postgres configured via `DATABASE_URL`.

    Skips the test (rather than failing) when no Postgres instance is
    reachable, matching the pattern established in
    `tests/integration/database/test_connection.py` — this suite proves
    real login behaviour whenever a database is available (e.g. via
    `docker-compose.yml`'s `db` service), and stays green without one.
    """
    try:
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
    except (OperationalError, OSError) as exc:
        pytest.skip(f"Postgres not reachable, skipping: {exc}")

    async with async_session_factory() as session:
        yield session
        await session.rollback()

    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.drop_all)


@pytest.fixture
async def client(
    real_db_session: AsyncSession,
) -> AsyncGenerator[AsyncClient]:
    """`AsyncClient` wired to the app with the real Postgres session."""

    def _override() -> Generator[AsyncSession]:
        yield real_db_session

    app.dependency_overrides[get_db_session] = _override
    transport = ASGITransport(app=app)
    async with AsyncClient(
        transport=transport, base_url="http://test"
    ) as async_client:
        yield async_client
    app.dependency_overrides.pop(get_db_session, None)


async def _seed_human(
    db: AsyncSession,
    *,
    email: str = "po@factory.dev",
    password: str = "correct horse",
    role: ActorRole = ActorRole.PO,
) -> Actor:
    actor = Actor(
        type=ActorType.HUMAN,
        name="Test PO",
        email=email,
        role=role,
        active=True,
        password_hash=hash_password(password),
    )
    db.add(actor)
    await db.commit()
    await db.refresh(actor)
    return actor


@pytest.mark.integration
class TestLoginEndpoint:
    """`POST /auth/login` against a real Postgres-backed ACTOR table."""

    async def test_valid_login_returns_jwt_with_correct_role(
        self, client: AsyncClient, real_db_session: AsyncSession
    ) -> None:
        """Correct credentials return an access/refresh pair with the role."""
        await _seed_human(real_db_session, role=ActorRole.QA)

        response = await client.post(
            "/auth/login",
            json={"email": "po@factory.dev", "password": "correct horse"},
        )

        assert response.status_code == 200
        data = response.json()["data"]
        assert data["role"] == "QA"
        assert data["token_type"] == "bearer"
        assert data["access_token"]
        assert data["refresh_token"]

    async def test_invalid_password_is_rejected(
        self, client: AsyncClient, real_db_session: AsyncSession
    ) -> None:
        """A wrong password against a real actor is rejected with 401."""
        await _seed_human(real_db_session)

        response = await client.post(
            "/auth/login",
            json={"email": "po@factory.dev", "password": "wrong password"},
        )

        assert response.status_code == 401

    async def test_unknown_email_is_rejected(self, client: AsyncClient) -> None:
        """An email with no matching actor is rejected with 401."""
        response = await client.post(
            "/auth/login",
            json={"email": "nobody@factory.dev", "password": "irrelevant"},
        )

        assert response.status_code == 401


@pytest.mark.integration
class TestMeEndpoint:
    """`GET /auth/me` proves the session-validation dependency end-to-end."""

    async def test_valid_token_returns_the_actor(
        self, client: AsyncClient, real_db_session: AsyncSession
    ) -> None:
        """A valid bearer token resolves to the actor who logged in."""
        await _seed_human(real_db_session, role=ActorRole.DEV)
        login_response = await client.post(
            "/auth/login",
            json={"email": "po@factory.dev", "password": "correct horse"},
        )
        access_token = login_response.json()["data"]["access_token"]

        response = await client.get(
            "/auth/me",
            headers={"Authorization": f"Bearer {access_token}"},
        )

        assert response.status_code == 200
        assert response.json()["data"]["role"] == "Dev"

    async def test_missing_token_is_rejected(self, client: AsyncClient) -> None:
        """No `Authorization` header at all is rejected with 401."""
        response = await client.get("/auth/me")
        assert response.status_code == 401

    async def test_garbage_token_is_rejected(self, client: AsyncClient) -> None:
        """A malformed bearer token is rejected with 401, not a 500."""
        response = await client.get(
            "/auth/me", headers={"Authorization": "Bearer not-a-jwt"}
        )
        assert response.status_code == 401
