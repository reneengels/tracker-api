"""
File: test_transition_service.py
Project: tracker-api
Created: Sunday, 12th July 2026
Author: Rene Engels

Copyright (c) 2025 Factory. All rights reserved.
"""

from collections.abc import AsyncGenerator
import uuid

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import (
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from app.core import InvalidTransitionException
from app.db import Base
from app.models import (
    Actor,
    ActorRole,
    ActorType,
    StatusTransition,
    Task,
    TaskStatus,
)
from app.services.transition_service import TransitionService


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


async def _seed_actor(db: AsyncSession) -> Actor:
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
    return actor


@pytest.mark.unit
class TestIsValid:
    """Pure graph-membership checks — no I/O."""

    @pytest.mark.parametrize(
        ("from_status", "to_status"),
        [
            (TaskStatus.TRIAGEM, TaskStatus.BACKLOG),
            (TaskStatus.TRIAGEM, TaskStatus.REJEITADO_CANCELADO),
            (TaskStatus.BACKLOG, TaskStatus.FILA),
            (TaskStatus.BACKLOG, TaskStatus.REJEITADO_CANCELADO),
            (TaskStatus.FILA, TaskStatus.EM_PROGRESSO),
            (TaskStatus.REWORK, TaskStatus.EM_PROGRESSO),
            (TaskStatus.EM_PROGRESSO, TaskStatus.REVIEW_AGENTICO),
            (TaskStatus.REVIEW_AGENTICO, TaskStatus.REVIEW_HUMANO),
            (TaskStatus.REVIEW_AGENTICO, TaskStatus.EM_PROGRESSO),
            (TaskStatus.REVIEW_HUMANO, TaskStatus.QA),
            (TaskStatus.REVIEW_HUMANO, TaskStatus.REWORK),
            (TaskStatus.QA, TaskStatus.PRONTO),
            (TaskStatus.QA, TaskStatus.REWORK),
        ],
    )
    def test_legal_edges_are_valid(
        self, from_status: TaskStatus, to_status: TaskStatus
    ) -> None:
        """Every documented edge in the flow graph is accepted."""
        assert TransitionService.is_valid(from_status, to_status) is True

    @pytest.mark.parametrize(
        ("from_status", "to_status"),
        [
            (TaskStatus.FILA, TaskStatus.PRONTO),
            (TaskStatus.TRIAGEM, TaskStatus.EM_PROGRESSO),
            (TaskStatus.PRONTO, TaskStatus.TRIAGEM),
            (TaskStatus.REJEITADO_CANCELADO, TaskStatus.BACKLOG),
            (TaskStatus.QA, TaskStatus.EM_PROGRESSO),
        ],
    )
    def test_illegal_edges_are_invalid(
        self, from_status: TaskStatus, to_status: TaskStatus
    ) -> None:
        """Skipping the chain, or leaving a terminal status, is rejected."""
        assert TransitionService.is_valid(from_status, to_status) is False

    def test_terminal_statuses_have_no_outgoing_edges(self) -> None:
        """`PRONTO` and `REJEITADO_CANCELADO` accept no further transitions."""
        for status in TaskStatus:
            assert (
                TransitionService.is_valid(TaskStatus.PRONTO, status) is False
            )
            assert (
                TransitionService.is_valid(
                    TaskStatus.REJEITADO_CANCELADO, status
                )
                is False
            )


@pytest.mark.unit
class TestTransition:
    """`TransitionService.transition` persistence + rejection behaviour."""

    async def test_valid_transition_updates_status_and_logs_it(
        self, db_session: AsyncSession
    ) -> None:
        """A legal move updates `task.status` and appends a transition row."""
        task = await _seed_task(db_session, status=TaskStatus.TRIAGEM)
        actor = await _seed_actor(db_session)

        updated = await TransitionService.transition(
            db_session,
            task,
            TaskStatus.BACKLOG,
            actor.id,
            reason="Specs fechadas",
        )

        assert updated.status == TaskStatus.BACKLOG

    async def test_invalid_transition_is_rejected_with_pt_br_message(
        self, db_session: AsyncSession
    ) -> None:
        """An illegal move raises with a readable PT-BR reason."""
        task = await _seed_task(db_session, status=TaskStatus.FILA)
        actor = await _seed_actor(db_session)

        with pytest.raises(InvalidTransitionException) as exc_info:
            await TransitionService.transition(
                db_session, task, TaskStatus.PRONTO, actor.id
            )

        assert "Fila" in exc_info.value.detail
        assert "Pronto" in exc_info.value.detail
        assert task.status == TaskStatus.FILA

    async def test_invalid_transition_does_not_write_a_transition_row(
        self, db_session: AsyncSession
    ) -> None:
        """A rejected move leaves no trace in `status_transition`."""
        task = await _seed_task(db_session, status=TaskStatus.FILA)
        actor = await _seed_actor(db_session)

        with pytest.raises(InvalidTransitionException):
            await TransitionService.transition(
                db_session, task, TaskStatus.PRONTO, actor.id
            )

        result = await db_session.execute(
            select(StatusTransition).where(StatusTransition.task_id == task.id)
        )
        assert result.scalars().all() == []

    async def test_transition_records_actor_and_reason(
        self, db_session: AsyncSession
    ) -> None:
        """The transition row carries the acting actor and free-text reason."""
        task = await _seed_task(db_session, status=TaskStatus.QA)
        actor = await _seed_actor(db_session)

        await TransitionService.transition(
            db_session,
            task,
            TaskStatus.REWORK,
            actor.id,
            reason="Falhou no teste de regressão",
        )

        result = await db_session.execute(
            select(StatusTransition).where(StatusTransition.task_id == task.id)
        )
        transition = result.scalar_one()
        assert transition.from_status == TaskStatus.QA
        assert transition.to_status == TaskStatus.REWORK
        assert transition.actor_id == actor.id
        assert transition.reason == "Falhou no teste de regressão"
        assert isinstance(transition.id, uuid.UUID)
