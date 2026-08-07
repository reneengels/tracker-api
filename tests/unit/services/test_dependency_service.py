"""
File: test_dependency_service.py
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

from app.core import NotFoundException, ValidationException
from app.db import Base
from app.models import Task, TaskDependency, TaskStatus
from app.services.dependency_service import add_dependency, remove_dependency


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
    db: AsyncSession,
    *,
    key: str = "FAC-1",
    status: TaskStatus = TaskStatus.TRIAGEM,
) -> Task:
    task = Task(task_key=key, title=f"Task {key}", status=status)
    db.add(task)
    await db.commit()
    await db.refresh(task)
    return task


async def _blocker_ids(db: AsyncSession, task_id) -> set:
    result = await db.execute(
        select(TaskDependency.depends_on_task_id).where(
            TaskDependency.task_id == task_id
        )
    )
    return set(result.scalars().all())


@pytest.mark.unit
class TestAddDependency:
    """Registering a blocker never touches `status` and is idempotent."""

    async def test_adds_a_row_to_task_dependency(
        self, db_session: AsyncSession
    ) -> None:
        """Adding a blocker inserts a `(task_id, depends_on_task_id)` row."""
        task = await _seed_task(db_session, key="FAC-1")
        blocker = await _seed_task(db_session, key="FAC-2")

        await add_dependency(db_session, task, blocker.id)

        assert await _blocker_ids(db_session, task.id) == {blocker.id}

    async def test_is_idempotent(self, db_session: AsyncSession) -> None:
        """Adding the same blocker twice leaves a single row, not an error."""
        task = await _seed_task(db_session, key="FAC-1")
        blocker = await _seed_task(db_session, key="FAC-2")

        await add_dependency(db_session, task, blocker.id)
        await add_dependency(db_session, task, blocker.id)

        assert await _blocker_ids(db_session, task.id) == {blocker.id}

    async def test_does_not_change_status(
        self, db_session: AsyncSession
    ) -> None:
        """Adding a blocker never writes to `task.status`."""
        task = await _seed_task(
            db_session, key="FAC-1", status=TaskStatus.EM_PROGRESSO
        )
        blocker = await _seed_task(db_session, key="FAC-2")

        await add_dependency(db_session, task, blocker.id)

        assert task.status == TaskStatus.EM_PROGRESSO

    async def test_supports_multiple_blockers(
        self, db_session: AsyncSession
    ) -> None:
        """A task can be blocked by more than one other task."""
        task = await _seed_task(db_session, key="FAC-1")
        first = await _seed_task(db_session, key="FAC-2")
        second = await _seed_task(db_session, key="FAC-3")

        await add_dependency(db_session, task, first.id)
        await add_dependency(db_session, task, second.id)

        assert await _blocker_ids(db_session, task.id) == {first.id, second.id}

    async def test_rejects_a_task_blocking_itself(
        self, db_session: AsyncSession
    ) -> None:
        """A task cannot be registered as its own blocker."""
        task = await _seed_task(db_session, key="FAC-1")

        with pytest.raises(ValidationException):
            await add_dependency(db_session, task, task.id)

    async def test_rejects_a_nonexistent_blocker(
        self, db_session: AsyncSession
    ) -> None:
        """Referencing a blocker id that doesn't exist raises 404."""
        task = await _seed_task(db_session, key="FAC-1")
        import uuid

        with pytest.raises(NotFoundException):
            await add_dependency(db_session, task, uuid.uuid4())


@pytest.mark.unit
class TestRemoveDependency:
    """Removing a blocker never touches `status` and is idempotent."""

    async def test_removes_the_row(self, db_session: AsyncSession) -> None:
        """Removing deletes the `(task_id, depends_on_task_id)` row."""
        task = await _seed_task(db_session, key="FAC-1")
        blocker = await _seed_task(db_session, key="FAC-2")
        await add_dependency(db_session, task, blocker.id)

        await remove_dependency(db_session, task, blocker.id)

        assert await _blocker_ids(db_session, task.id) == set()

    async def test_is_idempotent_when_not_a_blocker(
        self, db_session: AsyncSession
    ) -> None:
        """Removing a blocker that was never set is a no-op, not an error."""
        task = await _seed_task(db_session, key="FAC-1")
        blocker = await _seed_task(db_session, key="FAC-2")

        await remove_dependency(db_session, task, blocker.id)

        assert await _blocker_ids(db_session, task.id) == set()

    async def test_does_not_change_status(
        self, db_session: AsyncSession
    ) -> None:
        """Removing a blocker never writes to `task.status`."""
        task = await _seed_task(db_session, key="FAC-1", status=TaskStatus.QA)
        blocker = await _seed_task(db_session, key="FAC-2")
        await add_dependency(db_session, task, blocker.id)

        await remove_dependency(db_session, task, blocker.id)

        assert task.status == TaskStatus.QA

    async def test_removing_one_blocker_keeps_the_others(
        self, db_session: AsyncSession
    ) -> None:
        """Removing one blocker leaves the rest untouched."""
        task = await _seed_task(db_session, key="FAC-1")
        first = await _seed_task(db_session, key="FAC-2")
        second = await _seed_task(db_session, key="FAC-3")
        await add_dependency(db_session, task, first.id)
        await add_dependency(db_session, task, second.id)

        await remove_dependency(db_session, task, first.id)

        assert await _blocker_ids(db_session, task.id) == {second.id}
