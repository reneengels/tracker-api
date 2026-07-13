"""
File: test_comment_service.py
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
from app.models import Actor, ActorRole, ActorType, Task
from app.services.comment_service import create_comment
from app.services.event_bus import InMemoryEventBus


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


async def _seed_task(db: AsyncSession) -> Task:
    task = Task(task_key="FAC-1", title="Some task")
    db.add(task)
    await db.commit()
    await db.refresh(task)
    return task


async def _seed_actor(db: AsyncSession) -> Actor:
    actor = Actor(
        type=ActorType.HUMAN,
        name="Test PO",
        email="po@factory.dev",
        role=ActorRole.PO,
        active=True,
    )
    db.add(actor)
    await db.commit()
    await db.refresh(actor)
    return actor


@pytest.mark.unit
class TestCreateComment:
    """Freestanding comments — never linked to a transition from this path."""

    async def test_creates_a_comment_with_no_transition_link(
        self, db_session: AsyncSession
    ) -> None:
        """A comment created here always has `transition_id = None`."""
        task = await _seed_task(db_session)
        actor = await _seed_actor(db_session)

        comment = await create_comment(
            db_session, task, actor.id, "Contexto para o próximo agente"
        )

        assert comment.body == "Contexto para o próximo agente"
        assert comment.author_id == actor.id
        assert comment.transition_id is None
        assert comment.task_id == task.id

    async def test_author_is_eagerly_loaded(
        self, db_session: AsyncSession
    ) -> None:
        """The returned comment's `author` relationship is populated,
        so the router can serialize it without a follow-up query.
        """
        task = await _seed_task(db_session)
        actor = await _seed_actor(db_session)

        comment = await create_comment(db_session, task, actor.id, "Oi")

        assert comment.author.id == actor.id
        assert comment.author.name == "Test PO"


@pytest.mark.unit
class TestCommentEventPublishing:
    """Ticket 06: `create_comment` publishes a `comment_created` event."""

    async def test_publishes_a_comment_created_event(
        self, db_session: AsyncSession
    ) -> None:
        """Creating a comment publishes the exact expected payload."""
        task = await _seed_task(db_session)
        actor = await _seed_actor(db_session)
        bus = InMemoryEventBus()
        queue = bus.subscribe()

        comment = await create_comment(
            db_session, task, actor.id, "Contexto", event_bus=bus
        )

        event = queue.get_nowait()
        created_at = event.pop("created_at")
        assert event == {
            "event": "comment_created",
            "task_id": str(task.id),
            "comment_id": str(comment.id),
            "author_id": str(actor.id),
            "transition_id": None,
        }
        assert isinstance(created_at, str)
        assert created_at
