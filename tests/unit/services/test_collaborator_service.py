"""
File: test_collaborator_service.py
Project: tracker-api
Created: Sunday, 12th July 2026
Author: Rene Engels

Copyright (c) 2025 Factory. All rights reserved.
"""

from collections.abc import AsyncGenerator

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import (
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from app.db import Base
from app.models import Actor, ActorRole, ActorType, Task, TaskActor, TaskStatus
from app.services.collaborator_service import join_task, leave_task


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


async def _seed_task(
    db: AsyncSession, *, status: TaskStatus = TaskStatus.TRIAGEM
) -> Task:
    task = Task(task_key="FAC-1", title="Some task", status=status)
    db.add(task)
    await db.commit()
    await db.refresh(task)
    return task


async def _seed_actor(db: AsyncSession, *, name: str = "Test Dev") -> Actor:
    actor = Actor(
        type=ActorType.HUMAN,
        name=name,
        email=f"{name.lower().replace(' ', '.')}@factory.dev",
        role=ActorRole.DEV,
        active=True,
    )
    db.add(actor)
    await db.commit()
    await db.refresh(actor)
    return actor


async def _collaborator_ids(db: AsyncSession, task_id) -> set:
    result = await db.execute(
        select(TaskActor.actor_id).where(TaskActor.task_id == task_id)
    )
    return set(result.scalars().all())


@pytest.mark.unit
class TestJoinTask:
    """Joining never touches `status` and is idempotent."""

    async def test_adds_a_row_to_task_actor(
        self, db_session: AsyncSession
    ) -> None:
        """Joining inserts a `(task_id, actor_id)` row."""
        task = await _seed_task(db_session)
        actor = await _seed_actor(db_session)

        await join_task(db_session, task, actor.id)

        assert await _collaborator_ids(db_session, task.id) == {actor.id}

    async def test_is_idempotent(self, db_session: AsyncSession) -> None:
        """Joining twice leaves a single row, not an error."""
        task = await _seed_task(db_session)
        actor = await _seed_actor(db_session)

        await join_task(db_session, task, actor.id)
        await join_task(db_session, task, actor.id)

        assert await _collaborator_ids(db_session, task.id) == {actor.id}

    async def test_does_not_change_status(
        self, db_session: AsyncSession
    ) -> None:
        """Joining never writes to `task.status`."""
        task = await _seed_task(db_session, status=TaskStatus.EM_PROGRESSO)
        actor = await _seed_actor(db_session)

        await join_task(db_session, task, actor.id)

        assert task.status == TaskStatus.EM_PROGRESSO

    async def test_supports_multiple_simultaneous_collaborators(
        self, db_session: AsyncSession
    ) -> None:
        """Two different actors can both collaborate on the same task."""
        task = await _seed_task(db_session)
        first = await _seed_actor(db_session, name="First Dev")
        second = await _seed_actor(db_session, name="Second Dev")

        await join_task(db_session, task, first.id)
        await join_task(db_session, task, second.id)

        assert await _collaborator_ids(db_session, task.id) == {
            first.id,
            second.id,
        }


@pytest.mark.unit
class TestLeaveTask:
    """Leaving never touches `status` and is idempotent."""

    async def test_removes_the_row(self, db_session: AsyncSession) -> None:
        """Leaving deletes the `(task_id, actor_id)` row."""
        task = await _seed_task(db_session)
        actor = await _seed_actor(db_session)
        await join_task(db_session, task, actor.id)

        await leave_task(db_session, task, actor.id)

        assert await _collaborator_ids(db_session, task.id) == set()

    async def test_is_idempotent_when_not_a_collaborator(
        self, db_session: AsyncSession
    ) -> None:
        """Leaving when never a collaborator is a no-op, not an error."""
        task = await _seed_task(db_session)
        actor = await _seed_actor(db_session)

        await leave_task(db_session, task, actor.id)

        assert await _collaborator_ids(db_session, task.id) == set()

    async def test_does_not_change_status(
        self, db_session: AsyncSession
    ) -> None:
        """Leaving never writes to `task.status`."""
        task = await _seed_task(db_session, status=TaskStatus.QA)
        actor = await _seed_actor(db_session)
        await join_task(db_session, task, actor.id)

        await leave_task(db_session, task, actor.id)

        assert task.status == TaskStatus.QA

    async def test_leaving_one_collaborator_keeps_the_others(
        self, db_session: AsyncSession
    ) -> None:
        """Removing one collaborator leaves the rest untouched."""
        task = await _seed_task(db_session)
        first = await _seed_actor(db_session, name="First Dev")
        second = await _seed_actor(db_session, name="Second Dev")
        await join_task(db_session, task, first.id)
        await join_task(db_session, task, second.id)

        await leave_task(db_session, task, first.id)

        assert await _collaborator_ids(db_session, task.id) == {second.id}
