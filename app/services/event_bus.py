"""
File: event_bus.py
Project: tracker-api
Created: Sunday, 12th July 2026
Author: Rene Engels

Copyright (c) 2025 Factory. All rights reserved.
"""

import asyncio
import json
from typing import Protocol

import asyncpg
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

CHANNEL = "factory_events"


class EventBus(Protocol):
    """
    Publish/subscribe boundary for real-time fan-out (ticket 06).

    Two implementations: `PostgresEventBus` (production — Postgres
    `LISTEN`/`NOTIFY`, deferred until the caller's transaction commits,
    per docs/04-arquitetura-tecnica.md §6 "NOTIFY só dispara se a
    transação commitou") and `InMemoryEventBus` (tests, and the
    same-process fallback when Postgres isn't reachable). Services and
    routers depend on this protocol, never on a concrete implementation
    — the exact same `TransitionService`/`comment_service` code paths
    are genuinely exercised in tests without a real Postgres instance.
    """

    async def publish(self, db: AsyncSession, event: dict) -> None:
        """Publish an event, deferred to commit-time where supported."""
        ...

    def subscribe(self) -> asyncio.Queue[dict]:
        """Register a new subscriber queue for WebSocket fan-out."""
        ...

    def unsubscribe(self, queue: asyncio.Queue[dict]) -> None:
        """Remove a subscriber queue (on WebSocket disconnect)."""
        ...


class InMemoryEventBus:
    """
    Same-process pub/sub.

    Used in tests (so the actual publish call sites in
    `TransitionService`/`comment_service` are verified directly) and as
    the production fallback when Postgres `LISTEN`/`NOTIFY` isn't
    reachable at startup (single-replica only — doesn't fan out across
    multiple API processes, see docs §6 "caminho de escala").

    Known limitation: unlike `PostgresEventBus`, this fires immediately
    on `publish()` rather than deferring to the caller's transaction
    commit — acceptable here since it only backs tests (which control
    whether the surrounding commit succeeds) and a degraded single-
    process fallback, never the multi-replica production path.
    """

    def __init__(self) -> None:
        """Initialize with no subscribers."""
        self._subscribers: set[asyncio.Queue] = set()

    async def publish(self, db: AsyncSession, event: dict) -> None:
        """Immediately deliver `event` to every current subscriber."""
        for queue in list(self._subscribers):
            queue.put_nowait(event)

    def subscribe(self) -> asyncio.Queue[dict]:
        """Create and register a new subscriber queue."""
        queue: asyncio.Queue = asyncio.Queue()
        self._subscribers.add(queue)
        return queue

    def unsubscribe(self, queue: asyncio.Queue[dict]) -> None:
        """Remove a subscriber queue."""
        self._subscribers.discard(queue)


def _to_asyncpg_dsn(sqlalchemy_dsn: str) -> str:
    """
    Strip the `+asyncpg` driver qualifier.

    SQLAlchemy's `postgresql+asyncpg://` DSN form isn't accepted by
    `asyncpg.connect()` directly, which wants a plain `postgresql://` URL.

    Args:
        sqlalchemy_dsn: The `DATABASE_URL` setting, in SQLAlchemy form.

    Returns:
        str: The same DSN, acceptable to `asyncpg.connect()`.
    """
    return sqlalchemy_dsn.replace("postgresql+asyncpg://", "postgresql://")


class PostgresEventBus:
    """
    Real fan-out backend for production and multi-replica deployments.

    A dedicated `asyncpg` connection (not the pooled SQLAlchemy engine —
    `LISTEN` needs to hold one connection open indefinitely) issues
    `LISTEN factory_events` and forwards whatever Postgres delivers to
    local subscriber queues. `publish()` issues `pg_notify` on the
    CALLER's own SQLAlchemy session/connection (not a separate one) so
    Postgres's native transactional semantics defer delivery until that
    session's transaction actually commits — no application code is
    needed to enforce that guarantee. Each API replica runs its own
    `PostgresEventBus` instance listening on the same channel, so this
    also works correctly across multiple replicas without code changes
    (docs §6 "cada réplica escuta o mesmo canal").
    """

    def __init__(self, dsn: str) -> None:
        """Store the DSN; the connection itself opens in `start()`."""
        self._dsn = _to_asyncpg_dsn(dsn)
        self._conn: asyncpg.Connection | None = None
        self._subscribers: set[asyncio.Queue] = set()

    async def start(self) -> None:
        """Open the dedicated `LISTEN` connection."""
        self._conn = await asyncpg.connect(self._dsn)
        await self._conn.add_listener(CHANNEL, self._on_notify)

    async def stop(self) -> None:
        """Close the dedicated `LISTEN` connection."""
        if self._conn is not None:
            await self._conn.remove_listener(CHANNEL, self._on_notify)
            await self._conn.close()
            self._conn = None

    def _on_notify(
        self, connection: object, pid: int, channel: str, payload: str
    ) -> None:
        """asyncpg's notification callback — fans out to local subscribers."""
        event = json.loads(payload)
        for queue in list(self._subscribers):
            queue.put_nowait(event)

    async def publish(self, db: AsyncSession, event: dict) -> None:
        """
        Issue `pg_notify` on the caller's own session/connection.

        Args:
            db: The request-scoped session already used for the data
                write this event describes — using it (rather than a
                separate connection) is what makes the `NOTIFY` part of
                the same transaction, so Postgres only delivers it once
                that transaction commits.
            event: JSON-serializable event payload.
        """
        await db.execute(select(func.pg_notify(CHANNEL, json.dumps(event))))

    def subscribe(self) -> asyncio.Queue[dict]:
        """Create and register a new subscriber queue."""
        queue: asyncio.Queue = asyncio.Queue()
        self._subscribers.add(queue)
        return queue

    def unsubscribe(self, queue: asyncio.Queue[dict]) -> None:
        """Remove a subscriber queue."""
        self._subscribers.discard(queue)
