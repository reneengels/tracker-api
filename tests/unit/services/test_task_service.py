"""
File: test_task_service.py
Project: tracker-api
Created: Sunday, 12th July 2026
Author: Rene Engels

Copyright (c) 2025 Factory. All rights reserved.
"""

from collections.abc import AsyncGenerator
import uuid

import pytest
from sqlalchemy.ext.asyncio import (
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from app.core import NotFoundException
from app.db import Base
from app.models import Task
from app.services.task_service import format_task_key, get_task_or_404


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


@pytest.mark.unit
class TestFormatTaskKey:
    """Rendering a raw sequence value as a readable task key — pure logic.

    `create_task`'s call to `nextval('task_key_seq')` is Postgres-specific
    and covered by the integration suite instead (self-skips without a
    real database).
    """

    @pytest.mark.parametrize(
        ("sequence_value", "expected"),
        [(1, "FAC-1"), (42, "FAC-42"), (123456, "FAC-123456")],
    )
    def test_formats_with_fac_prefix(
        self, sequence_value: int, expected: str
    ) -> None:
        """Every value is rendered as `FAC-<n>`."""
        assert format_task_key(sequence_value) == expected


@pytest.mark.unit
class TestGetTaskOr404:
    """Fetching a task by id."""

    async def test_returns_the_matching_task(
        self, db_session: AsyncSession
    ) -> None:
        """An existing task id resolves to that task."""
        task = Task(task_key="FAC-1", title="Some task")
        db_session.add(task)
        await db_session.commit()
        await db_session.refresh(task)

        found = await get_task_or_404(db_session, task.id)

        assert found.id == task.id

    async def test_raises_not_found_for_a_missing_id(
        self, db_session: AsyncSession
    ) -> None:
        """A well-formed but non-existent id raises, not returns None."""
        with pytest.raises(NotFoundException):
            await get_task_or_404(db_session, uuid.uuid4())
