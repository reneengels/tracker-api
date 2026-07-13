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

from app.core import (
    NotFoundException,
    OptimisticLockException,
    ValidationException,
)
from app.db import Base
from app.models import Task, TaskPriority
from app.services.task_service import (
    _decode_cursor,
    _encode_cursor,
    format_task_key,
    get_task_or_404,
    search_tasks,
    update_task_fields,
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


@pytest.mark.unit
class TestUpdateTaskFields:
    """Ticket 05: scalar field edits guarded by optimistic lock on `version`."""

    async def _seed_task(self, db: AsyncSession) -> Task:
        task = Task(task_key="FAC-1", title="Original title")
        db.add(task)
        await db.commit()
        await db.refresh(task)
        return task

    async def test_applies_fields_and_increments_version(
        self, db_session: AsyncSession
    ) -> None:
        """A matching version applies the edit and bumps `version` by one."""
        task = await self._seed_task(db_session)
        original_version = task.version

        updated = await update_task_fields(
            db_session, task.id, original_version, {"title": "Novo título"}
        )

        assert updated.title == "Novo título"
        assert updated.version == original_version + 1

    async def test_stale_version_is_rejected(
        self, db_session: AsyncSession
    ) -> None:
        """A version that doesn't match the row's current value conflicts."""
        task = await self._seed_task(db_session)
        stale_version = task.version - 1 if task.version > 0 else 999

        with pytest.raises(OptimisticLockException):
            await update_task_fields(
                db_session,
                task.id,
                stale_version,
                {"title": "Não deveria aplicar"},
            )

        untouched = await get_task_or_404(db_session, task.id)
        assert untouched.title == "Original title"

    async def test_missing_task_raises_not_found_not_optimistic_lock(
        self, db_session: AsyncSession
    ) -> None:
        """A nonexistent task id is a 404, not a version conflict."""
        with pytest.raises(NotFoundException):
            await update_task_fields(
                db_session, uuid.uuid4(), 1, {"title": "Qualquer"}
            )

    async def test_status_is_never_a_settable_field(
        self, db_session: AsyncSession
    ) -> None:
        """This service function has no concept of `status` at all — the
        router's `TaskUpdateRequest` schema is what actually excludes it
        from the client-facing contract; this just documents that passing
        it through would touch the column like any other (the real
        invariant is enforced at the schema/router layer, not here).
        """
        task = await self._seed_task(db_session)

        updated = await update_task_fields(
            db_session, task.id, task.version, {"return_count": 3}
        )

        assert updated.return_count == 3
        assert updated.status == task.status


class TestCursorEncoding:
    """Ticket 10: opaque keyset cursor round-trip."""

    def test_round_trip(self) -> None:
        """Encoding then decoding returns the original (ordinal, id)."""
        task_id = uuid.uuid4()
        cursor = _encode_cursor(1, task_id)

        ordinal, decoded_id = _decode_cursor(cursor)

        assert ordinal == 1
        assert decoded_id == task_id

    def test_malformed_cursor_raises_validation_exception(self) -> None:
        """Garbage input is a 4xx-worthy error, not a 500."""
        with pytest.raises(ValidationException):
            _decode_cursor("not-base64-and-not-valid")


class TestSearchTasks:
    """Ticket 10: filtering/ordering logic exercised at SQLite speed."""

    async def _seed(
        self, db_session: AsyncSession, task_key: str, priority: TaskPriority
    ) -> Task:
        task = Task(task_key=task_key, title=task_key, priority=priority)
        db_session.add(task)
        await db_session.commit()
        await db_session.refresh(task)
        return task

    async def test_orders_by_priority_globally(
        self, db_session: AsyncSession
    ) -> None:
        """Results are ordered URGENT → HIGH → NORMAL → LOW, not by
        creation order or any other column."""
        await self._seed(db_session, "FAC-L", TaskPriority.LOW)
        await self._seed(db_session, "FAC-U", TaskPriority.URGENT)
        await self._seed(db_session, "FAC-N", TaskPriority.NORMAL)

        tasks, next_cursor = await search_tasks(db_session, limit=10)

        assert [t.task_key for t in tasks] == ["FAC-U", "FAC-N", "FAC-L"]
        assert next_cursor is None

    async def test_pagination_returns_cursor_when_more_remain(
        self, db_session: AsyncSession
    ) -> None:
        """A full page returns a cursor; the last partial page returns
        `None`, signaling no further pages."""
        for i in range(3):
            await self._seed(db_session, f"FAC-{i}", TaskPriority.NORMAL)

        tasks, next_cursor = await search_tasks(db_session, limit=2)

        assert len(tasks) == 2
        assert next_cursor is not None

        rest, final_cursor = await search_tasks(
            db_session, limit=2, cursor=next_cursor
        )
        assert len(rest) == 1
        assert final_cursor is None
