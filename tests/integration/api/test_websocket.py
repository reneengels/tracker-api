"""
File: test_websocket.py
Project: tracker-api
Created: Sunday, 12th July 2026
Author: Rene Engels

Copyright (c) 2025 Factory. All rights reserved.
"""

import asyncio
from collections.abc import AsyncGenerator, Generator

from fastapi.testclient import TestClient
import pytest
from sqlalchemy.exc import OperationalError
from sqlalchemy.ext.asyncio import (
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.pool import StaticPool

from app.config import settings
from app.core.security import create_access_token
from app.db import Base, async_session_factory, engine, get_db_session
from app.dependecies import get_event_bus
from app.main import app
from app.models import Actor, ActorRole, ActorType, Task
from app.routers.ws import get_event_bus_ws
from app.services.event_bus import InMemoryEventBus, PostgresEventBus


@pytest.fixture
async def real_db_session() -> AsyncGenerator[AsyncSession]:
    """
    A session bound to the real Postgres configured via `DATABASE_URL`.

    Skips (rather than fails) when no Postgres instance is reachable,
    matching `tests/integration/api/test_tasks.py`'s `real_db_session`.
    """
    try:
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
    except OperationalError as exc:
        pytest.skip(f"Postgres not reachable, skipping: {exc}")

    async with async_session_factory() as session:
        yield session
        await session.rollback()

    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.drop_all)


@pytest.fixture
def client(
    real_db_session: AsyncSession,
) -> Generator[TestClient]:
    """
    A `TestClient` wired to the real Postgres-backed DB and a fresh,
    isolated `InMemoryEventBus` — proves the WebSocket transport and
    auth mechanics (connect, auth, fan-out to a connected client)
    without the added complexity of a second event loop for the
    Postgres LISTEN connection. The real `PostgresEventBus` delivery
    path itself is covered separately by
    `TestPostgresEventBusRealListenNotify`, in the same event loop as
    the publishing session to avoid asyncpg connections crossing
    pytest-asyncio's per-test loop boundary.
    """
    bus = InMemoryEventBus()

    def _db_override() -> Generator[AsyncSession]:
        yield real_db_session

    app.dependency_overrides[get_db_session] = _db_override
    app.dependency_overrides[get_event_bus] = lambda: bus
    app.dependency_overrides[get_event_bus_ws] = lambda: bus
    try:
        yield TestClient(app)
    finally:
        app.dependency_overrides.pop(get_db_session, None)
        app.dependency_overrides.pop(get_event_bus, None)
        app.dependency_overrides.pop(get_event_bus_ws, None)


async def _seed_actor_and_token(db: AsyncSession) -> str:
    actor = Actor(
        type=ActorType.HUMAN,
        name="Test Dev",
        email="dev@factory.dev",
        role=ActorRole.DEV,
        active=True,
    )
    db.add(actor)
    await db.commit()
    await db.refresh(actor)
    return create_access_token(str(actor.id), actor.role.value)


def _auth_headers(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


@pytest.mark.integration
class TestWebSocketAuth:
    """The `/ws` handshake authenticates via a `?token=` query param."""

    def test_missing_token_closes_the_connection(
        self, client: TestClient
    ) -> None:
        """No `?token=` at all is rejected the same as an invalid one."""
        with (
            pytest.raises(Exception),  # noqa: B017, PT011
            client.websocket_connect("/ws") as ws,
        ):
            ws.receive_json()

    def test_invalid_token_closes_the_connection(
        self, client: TestClient
    ) -> None:
        """A malformed/garbage token closes the connection."""
        with (
            pytest.raises(Exception),  # noqa: B017, PT011
            client.websocket_connect("/ws?token=not-a-real-token") as ws,
        ):
            ws.receive_json()

    async def test_valid_token_connects_successfully(
        self, client: TestClient, real_db_session: AsyncSession
    ) -> None:
        """A real, unexpired access token connects without error."""
        token = await _seed_actor_and_token(real_db_session)

        # Connecting and cleanly closing without an exception is itself
        # the assertion — an invalid handshake would raise on `__enter__`
        # or immediately on the first receive, per the tests above.
        with client.websocket_connect(f"/ws?token={token}"):
            pass


@pytest.fixture
async def sqlite_session() -> AsyncGenerator[AsyncSession]:
    """
    A SQLite in-memory engine (via `StaticPool`, shared across every
    session the app's `get_db_session` override yields per request).

    Used only by `TestWebSocketFanOut`: `TestClient` runs the ASGI app
    on its own thread with its own event loop (an anyio `BlockingPortal`)
    — sharing `real_db_session`'s asyncpg-backed session across that
    boundary raises `RuntimeError: ... attached to a different loop`
    (asyncpg's protocol futures are loop-bound; aiosqlite tolerates this
    fine since its actual I/O runs on a plain worker thread). Real
    Postgres delivery is what `TestPostgresEventBusRealListenNotify`
    verifies directly, on a single loop — this fixture only needs to
    prove the WebSocket transport/fan-out mechanics work, which don't
    depend on which database backs them.
    """
    engine_ = create_async_engine(
        "sqlite+aiosqlite:///:memory:",
        poolclass=StaticPool,
        connect_args={"check_same_thread": False},
    )
    async with engine_.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    session_factory = async_sessionmaker(bind=engine_, expire_on_commit=False)
    async with session_factory() as session:
        yield session

    await engine_.dispose()


@pytest.fixture
def sqlite_client(sqlite_session: AsyncSession) -> Generator[TestClient]:
    """`TestClient` wired to the SQLite session + a fresh `InMemoryEventBus`."""
    bus = InMemoryEventBus()

    def _db_override() -> Generator[AsyncSession]:
        yield sqlite_session

    app.dependency_overrides[get_db_session] = _db_override
    app.dependency_overrides[get_event_bus] = lambda: bus
    app.dependency_overrides[get_event_bus_ws] = lambda: bus
    try:
        yield TestClient(app)
    finally:
        app.dependency_overrides.pop(get_db_session, None)
        app.dependency_overrides.pop(get_event_bus, None)
        app.dependency_overrides.pop(get_event_bus_ws, None)


async def _seed_task(db: AsyncSession, task_key: str = "FAC-1") -> Task:
    """Seed a task directly via the ORM — bypasses `_next_task_key`'s
    `nextval('task_key_seq')`, a real Postgres sequence with no SQLite
    equivalent, which these transport-focused tests don't need."""
    task = Task(task_key=task_key, title="Escrever specs")
    db.add(task)
    await db.commit()
    await db.refresh(task)
    return task


@pytest.mark.integration
class TestWebSocketFanOut:
    """
    A REST-triggered transition/comment reaches a connected WebSocket
    client — the full ticket-06 pipeline, SQLite-backed (see
    `sqlite_session`'s docstring for why). `InMemoryEventBus` backs
    fan-out here to isolate the WebSocket transport mechanics from the
    Postgres LISTEN/NOTIFY delivery mechanism, which is verified
    separately and directly (against real Postgres) by
    `TestPostgresEventBusRealListenNotify` below.
    """

    async def test_a_status_transition_reaches_the_connected_client(
        self, sqlite_client: TestClient, sqlite_session: AsyncSession
    ) -> None:
        """A REST transition arrives at the connected WS client."""
        token = await _seed_actor_and_token(sqlite_session)
        task = await _seed_task(sqlite_session)
        headers = _auth_headers(token)

        with sqlite_client.websocket_connect(f"/ws?token={token}") as ws:
            sqlite_client.post(
                f"/tasks/{task.id}/transitions",
                json={"to_status": "BACKLOG"},
                headers=headers,
            )

            event = ws.receive_json()

        assert event == {
            "event": "status_transition",
            "task_id": str(task.id),
            "from_status": "TRIAGEM",
            "to_status": "BACKLOG",
            "actor_id": event["actor_id"],
        }

    async def test_a_comment_reaches_the_connected_client(
        self, sqlite_client: TestClient, sqlite_session: AsyncSession
    ) -> None:
        """A REST comment arrives at the connected WS client."""
        token = await _seed_actor_and_token(sqlite_session)
        task = await _seed_task(sqlite_session)
        headers = _auth_headers(token)

        with sqlite_client.websocket_connect(f"/ws?token={token}") as ws:
            sqlite_client.post(
                f"/tasks/{task.id}/comments",
                json={"body": "Contexto para o próximo agente"},
                headers=headers,
            )

            event = ws.receive_json()

        assert event["event"] == "comment_created"
        assert event["task_id"] == str(task.id)
        assert event["transition_id"] is None


@pytest.mark.integration
class TestPostgresEventBusRealListenNotify:
    """
    The actual mechanism this ticket exists for: `PostgresEventBus`
    issuing real `pg_notify` on one connection and a real, dedicated
    `LISTEN` connection genuinely receiving it back from Postgres —
    no in-memory shortcut anywhere in this path. Deliberately doesn't go
    through the WebSocket/TestClient layer (which runs the ASGI app on
    its own thread/event loop) — everything here runs on this single
    test's event loop, so the `LISTEN` connection's asyncpg callback and
    the publishing session are never split across loops.
    """

    async def test_a_real_postgres_notify_reaches_a_subscriber(
        self, real_db_session: AsyncSession
    ) -> None:
        """A published event genuinely round-trips through Postgres."""
        bus = PostgresEventBus(settings.DATABASE_URL)
        try:
            await bus.start()
        except OSError as exc:
            pytest.skip(f"Postgres not reachable, skipping: {exc}")

        try:
            queue = bus.subscribe()

            await bus.publish(
                real_db_session, {"event": "status_transition", "task_id": "t1"}
            )
            # The NOTIFY is deferred until this transaction commits —
            # docs/04-arquitetura-tecnica.md §6 "NOTIFY só dispara se a
            # transação commitou" — so nothing arrives before this.
            await real_db_session.commit()

            event = await asyncio.wait_for(queue.get(), timeout=5)
            assert event == {"event": "status_transition", "task_id": "t1"}
        finally:
            await bus.stop()

    async def test_notify_does_not_fire_if_the_transaction_rolls_back(
        self, real_db_session: AsyncSession
    ) -> None:
        """A rolled-back transaction never delivers its NOTIFY."""
        bus = PostgresEventBus(settings.DATABASE_URL)
        try:
            await bus.start()
        except OSError as exc:
            pytest.skip(f"Postgres not reachable, skipping: {exc}")

        try:
            queue = bus.subscribe()

            await bus.publish(
                real_db_session,
                {"event": "status_transition", "task_id": "rolled-back"},
            )
            await real_db_session.rollback()

            with pytest.raises(TimeoutError):
                await asyncio.wait_for(queue.get(), timeout=1)
        finally:
            await bus.stop()
