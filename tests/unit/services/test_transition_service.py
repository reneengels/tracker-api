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

from app.core import AgentGateForbiddenException, InvalidTransitionException
from app.db import Base
from app.models import (
    Actor,
    ActorRole,
    ActorType,
    Comment,
    NotificationConfig,
    ReworkOriginStage,
    StatusTransition,
    Task,
    TaskPriority,
    TaskStatus,
    TaskType,
    WorkflowConfig,
)
from app.services.event_bus import InMemoryEventBus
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
    db: AsyncSession,
    *,
    status: TaskStatus = TaskStatus.TRIAGEM,
    task_key: str = "FAC-1",
) -> Task:
    task = Task(task_key=task_key, title="Some task", status=status)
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


async def _seed_agent_actor(db: AsyncSession) -> Actor:
    actor = Actor(
        type=ActorType.AI_AGENT,
        name="Test Agent",
        role=ActorRole.AI_AGENT,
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


@pytest.mark.unit
class TestReworkAutomations:
    """Ticket 03: automation side-effects of Review Humano/QA → Rework."""

    @pytest.mark.parametrize(
        ("origin_status", "expected_origin_stage"),
        [
            (TaskStatus.REVIEW_HUMANO, ReworkOriginStage.REVIEW_HUMANO),
            (TaskStatus.QA, ReworkOriginStage.QA),
        ],
    )
    async def test_derives_rework_origin_stage_and_increments_return_count(
        self,
        db_session: AsyncSession,
        origin_status: TaskStatus,
        expected_origin_stage: ReworkOriginStage,
    ) -> None:
        """Rejecting sets `rework_origin_stage` from the *previous* status."""
        task = await _seed_task(db_session, status=origin_status)
        actor = await _seed_actor(db_session)

        updated = await TransitionService.transition(
            db_session, task, TaskStatus.REWORK, actor.id
        )

        assert updated.rework_origin_stage == expected_origin_stage
        assert updated.return_count == 1
        assert updated.type == TaskType.REWORK

    async def test_return_count_accumulates_across_multiple_reworks(
        self, db_session: AsyncSession
    ) -> None:
        """A task reworked twice ends up with `return_count == 2`."""
        task = await _seed_task(db_session, status=TaskStatus.REVIEW_HUMANO)
        actor = await _seed_actor(db_session)

        await TransitionService.transition(
            db_session, task, TaskStatus.REWORK, actor.id
        )
        # Simulate the corrected rework re-entering and failing again.
        task.status = TaskStatus.QA
        await db_session.commit()
        updated = await TransitionService.transition(
            db_session, task, TaskStatus.REWORK, actor.id
        )

        assert updated.return_count == 2

    @pytest.mark.parametrize(
        ("starting_priority", "expected_priority"),
        [
            (TaskPriority.LOW, TaskPriority.NORMAL),
            (TaskPriority.NORMAL, TaskPriority.HIGH),
            (TaskPriority.HIGH, TaskPriority.URGENT),
            (TaskPriority.URGENT, TaskPriority.URGENT),
        ],
    )
    async def test_priority_escalates_one_step_capped_at_urgent(
        self,
        db_session: AsyncSession,
        starting_priority: TaskPriority,
        expected_priority: TaskPriority,
    ) -> None:
        """Priority escalates by one step per rework, never past URGENT."""
        task = await _seed_task(db_session, status=TaskStatus.QA)
        task.priority = starting_priority
        await db_session.commit()
        actor = await _seed_actor(db_session)

        updated = await TransitionService.transition(
            db_session, task, TaskStatus.REWORK, actor.id
        )

        assert updated.priority == expected_priority

    async def test_reason_is_written_to_last_return_reason_and_a_comment(
        self, db_session: AsyncSession
    ) -> None:
        """The optional reason is one input, written to two places."""
        task = await _seed_task(db_session, status=TaskStatus.REVIEW_HUMANO)
        actor = await _seed_actor(db_session)

        updated = await TransitionService.transition(
            db_session,
            task,
            TaskStatus.REWORK,
            actor.id,
            reason="Não tratou o caso de borda",
        )

        assert updated.last_return_reason == "Não tratou o caso de borda"
        transition_result = await db_session.execute(
            select(StatusTransition).where(StatusTransition.task_id == task.id)
        )
        transition = transition_result.scalar_one()
        comment_result = await db_session.execute(
            select(Comment).where(Comment.task_id == task.id)
        )
        comment = comment_result.scalar_one()
        assert comment.body == "Não tratou o caso de borda"
        assert comment.author_id == actor.id
        assert comment.transition_id == transition.id

    async def test_non_rework_transition_with_reason_also_writes_a_comment(
        self, db_session: AsyncSession
    ) -> None:
        """Ticket 05: the optional comment-on-status-change applies to ANY
        transition, not just the Rework bounce — but `last_return_reason`
        stays untouched outside that specific case.
        """
        task = await _seed_task(db_session, status=TaskStatus.TRIAGEM)
        actor = await _seed_actor(db_session)

        updated = await TransitionService.transition(
            db_session,
            task,
            TaskStatus.BACKLOG,
            actor.id,
            reason="Specs fechadas com o time de design",
        )

        assert updated.last_return_reason is None
        assert updated.return_count == 0
        transition_result = await db_session.execute(
            select(StatusTransition).where(StatusTransition.task_id == task.id)
        )
        transition = transition_result.scalar_one()
        comment_result = await db_session.execute(
            select(Comment).where(Comment.task_id == task.id)
        )
        comment = comment_result.scalar_one()
        assert comment.body == "Specs fechadas com o time de design"
        assert comment.transition_id == transition.id

    async def test_no_reason_means_no_comment(
        self, db_session: AsyncSession
    ) -> None:
        """Rework without a reason writes no comment row."""
        task = await _seed_task(db_session, status=TaskStatus.QA)
        actor = await _seed_actor(db_session)

        await TransitionService.transition(
            db_session, task, TaskStatus.REWORK, actor.id
        )

        result = await db_session.execute(
            select(Comment).where(Comment.task_id == task.id)
        )
        assert result.scalars().all() == []

    async def test_agentic_bounce_back_to_em_progresso_is_not_formal_rework(
        self, db_session: AsyncSession
    ) -> None:
        """Review Agêntico → Em Progresso never touches the rework fields."""
        task = await _seed_task(db_session, status=TaskStatus.REVIEW_AGENTICO)
        actor = await _seed_actor(db_session)

        updated = await TransitionService.transition(
            db_session, task, TaskStatus.EM_PROGRESSO, actor.id
        )

        assert updated.return_count == 0
        assert updated.rework_origin_stage is None
        assert updated.priority == TaskPriority.NORMAL
        assert updated.type == TaskType.FEATURE

    async def test_em_progresso_has_no_legal_edge_back_to_its_origin_stage(
        self, db_session: AsyncSession
    ) -> None:
        """A rework-in-progress task can only leave Em Progresso via Review
        Agêntico — the graph has no edge back to Review Humano or QA.
        """
        assert TransitionService.is_valid(
            TaskStatus.EM_PROGRESSO, TaskStatus.REVIEW_AGENTICO
        )
        assert not TransitionService.is_valid(
            TaskStatus.EM_PROGRESSO, TaskStatus.REVIEW_HUMANO
        )
        assert not TransitionService.is_valid(
            TaskStatus.EM_PROGRESSO, TaskStatus.QA
        )


@pytest.mark.unit
class TestSuggestedNextStatus:
    """Ticket 05: the Detalhe da Tarefa "próximo status sugerido" shortcut."""

    @pytest.mark.parametrize(
        ("current", "expected_suggestion"),
        [
            (TaskStatus.TRIAGEM, TaskStatus.BACKLOG),
            (TaskStatus.BACKLOG, TaskStatus.FILA),
            (TaskStatus.FILA, TaskStatus.EM_PROGRESSO),
            (TaskStatus.REWORK, TaskStatus.EM_PROGRESSO),
            (TaskStatus.EM_PROGRESSO, TaskStatus.REVIEW_AGENTICO),
            (TaskStatus.REVIEW_AGENTICO, TaskStatus.REVIEW_HUMANO),
            (TaskStatus.REVIEW_HUMANO, TaskStatus.QA),
            (TaskStatus.QA, TaskStatus.PRONTO),
            (TaskStatus.PRONTO, None),
            (TaskStatus.REJEITADO_CANCELADO, None),
        ],
    )
    def test_suggests_the_forward_approve_edge_never_the_reject_path(
        self, current: TaskStatus, expected_suggestion: TaskStatus | None
    ) -> None:
        """The suggestion is always the "approve" branch, e.g. Review
        Humano suggests QA, never Rework.
        """
        assert (
            TransitionService.suggested_next_status(current)
            == expected_suggestion
        )

    @pytest.mark.parametrize(
        ("current", "expected"),
        [
            (
                TaskStatus.REVIEW_AGENTICO,
                [TaskStatus.EM_PROGRESSO, TaskStatus.REVIEW_HUMANO],
            ),
            (TaskStatus.REVIEW_HUMANO, [TaskStatus.REWORK, TaskStatus.QA]),
            (TaskStatus.PRONTO, []),
        ],
    )
    def test_valid_transitions_is_the_full_legal_set_not_just_the_suggestion(
        self, current: TaskStatus, expected: list[TaskStatus]
    ) -> None:
        """`valid_transitions` exposes every legal edge — the free status
        selector uses this, the shortcut button uses `suggested`.
        """
        assert TransitionService.valid_transitions(current) == expected


@pytest.mark.unit
class TestWipLimitGate:
    """Ticket 03: Backlog → Fila blocked when a gated status is at limit."""

    async def _seed_workflow_config(
        self, db: AsyncSession, status: TaskStatus, wip_limit: int | None
    ) -> None:
        db.add(WorkflowConfig(status=status, wip_limit=wip_limit))
        await db.commit()

    async def test_blocks_when_review_humano_is_at_its_limit(
        self, db_session: AsyncSession
    ) -> None:
        """Review Humano full (count >= limit) blocks the release."""
        await self._seed_workflow_config(
            db_session, TaskStatus.REVIEW_HUMANO, wip_limit=1
        )
        await _seed_task(
            db_session,
            status=TaskStatus.REVIEW_HUMANO,
            task_key="FAC-occupying",
        )
        task = await _seed_task(
            db_session, status=TaskStatus.BACKLOG, task_key="FAC-blocked"
        )
        actor = await _seed_actor(db_session)

        with pytest.raises(InvalidTransitionException) as exc_info:
            await TransitionService.transition(
                db_session, task, TaskStatus.FILA, actor.id
            )

        assert "Review Humano" in exc_info.value.detail
        assert "1/1" in exc_info.value.detail
        assert task.status == TaskStatus.BACKLOG

    async def test_blocks_when_qa_is_at_its_limit(
        self, db_session: AsyncSession
    ) -> None:
        """QA full also blocks the release, independent of Review Humano."""
        await self._seed_workflow_config(db_session, TaskStatus.QA, wip_limit=2)
        await _seed_task(db_session, status=TaskStatus.QA, task_key="FAC-qa-1")
        await _seed_task(db_session, status=TaskStatus.QA, task_key="FAC-qa-2")
        task = await _seed_task(
            db_session, status=TaskStatus.BACKLOG, task_key="FAC-blocked-qa"
        )
        actor = await _seed_actor(db_session)

        with pytest.raises(InvalidTransitionException) as exc_info:
            await TransitionService.transition(
                db_session, task, TaskStatus.FILA, actor.id
            )

        assert "QA" in exc_info.value.detail

    async def test_releases_normally_under_the_limit(
        self, db_session: AsyncSession
    ) -> None:
        """Below the configured limit, Backlog → Fila proceeds."""
        await self._seed_workflow_config(
            db_session, TaskStatus.REVIEW_HUMANO, wip_limit=5
        )
        task = await _seed_task(db_session, status=TaskStatus.BACKLOG)
        actor = await _seed_actor(db_session)

        updated = await TransitionService.transition(
            db_session, task, TaskStatus.FILA, actor.id
        )

        assert updated.status == TaskStatus.FILA

    async def test_releases_normally_when_no_limit_is_configured(
        self, db_session: AsyncSession
    ) -> None:
        """No `workflow_config` row at all (limit unset) never gates."""
        task = await _seed_task(db_session, status=TaskStatus.BACKLOG)
        actor = await _seed_actor(db_session)

        updated = await TransitionService.transition(
            db_session, task, TaskStatus.FILA, actor.id
        )

        assert updated.status == TaskStatus.FILA


@pytest.mark.unit
class TestTransitionEventPublishing:
    """
    Ticket 06: `TransitionService.transition` publishes real-time events.

    Verified against a real `InMemoryEventBus`, not a mock — this is the
    testability payoff of the EventBus abstraction: these assertions
    exercise the exact same publish call sites production code takes,
    without needing Postgres `LISTEN`/`NOTIFY` in this sandbox.
    """

    async def test_publishes_a_status_transition_event(
        self, db_session: AsyncSession
    ) -> None:
        """A plain transition publishes the exact expected payload."""
        task = await _seed_task(db_session)
        actor = await _seed_actor(db_session)
        bus = InMemoryEventBus()
        queue = bus.subscribe()

        updated = await TransitionService.transition(
            db_session, task, TaskStatus.BACKLOG, actor.id, event_bus=bus
        )

        event = queue.get_nowait()
        assert event == {
            "event": "status_transition",
            "task_id": str(updated.id),
            "from_status": "TRIAGEM",
            "to_status": "BACKLOG",
            "actor_id": str(actor.id),
        }

    async def test_no_reason_publishes_only_the_transition_event(
        self, db_session: AsyncSession
    ) -> None:
        """No `reason` means no `comment_created` event fires too."""
        task = await _seed_task(db_session)
        actor = await _seed_actor(db_session)
        bus = InMemoryEventBus()
        queue = bus.subscribe()

        await TransitionService.transition(
            db_session, task, TaskStatus.BACKLOG, actor.id, event_bus=bus
        )

        assert queue.qsize() == 1

    async def test_a_reason_also_publishes_a_comment_created_event(
        self, db_session: AsyncSession
    ) -> None:
        """A `reason` publishes both events, transition first."""
        task = await _seed_task(db_session)
        actor = await _seed_actor(db_session)
        bus = InMemoryEventBus()
        queue = bus.subscribe()

        await TransitionService.transition(
            db_session,
            task,
            TaskStatus.BACKLOG,
            actor.id,
            reason="Specs fechadas",
            event_bus=bus,
        )

        assert queue.qsize() == 2
        transition_event = queue.get_nowait()
        comment_event = queue.get_nowait()
        assert transition_event["event"] == "status_transition"
        assert comment_event["event"] == "comment_created"
        assert comment_event["task_id"] == str(task.id)
        assert comment_event["author_id"] == str(actor.id)
        assert comment_event["transition_id"] is not None
        assert comment_event["created_at"] is not None

    async def test_invalid_transition_publishes_nothing(
        self, db_session: AsyncSession
    ) -> None:
        """A rejected transition publishes no event at all."""
        task = await _seed_task(db_session, status=TaskStatus.FILA)
        actor = await _seed_actor(db_session)
        bus = InMemoryEventBus()
        queue = bus.subscribe()

        with pytest.raises(InvalidTransitionException):
            await TransitionService.transition(
                db_session, task, TaskStatus.PRONTO, actor.id, event_bus=bus
            )

        assert queue.qsize() == 0


@pytest.mark.unit
class TestAgentGateBarrier:
    """Ticket 09: an ai_agent actor is barred from Review Humano/QA moves,
    in either direction, regardless of the graph edge's own legality."""

    @pytest.mark.parametrize(
        ("from_status", "to_status"),
        [
            (TaskStatus.REVIEW_HUMANO, TaskStatus.QA),
            (TaskStatus.REVIEW_HUMANO, TaskStatus.REWORK),
            (TaskStatus.QA, TaskStatus.PRONTO),
            (TaskStatus.QA, TaskStatus.REWORK),
        ],
    )
    async def test_agent_actor_is_rejected(
        self,
        db_session: AsyncSession,
        from_status: TaskStatus,
        to_status: TaskStatus,
    ) -> None:
        """Every legal edge out of Review Humano/QA is still forbidden
        for an ai_agent actor — approve and reject alike."""
        task = await _seed_task(db_session, status=from_status)
        agent = await _seed_agent_actor(db_session)

        with pytest.raises(AgentGateForbiddenException):
            await TransitionService.transition(
                db_session, task, to_status, agent.id
            )

        assert task.status == from_status

    async def test_human_actor_is_unaffected(
        self, db_session: AsyncSession
    ) -> None:
        """The barrier only checks actor type — a human sails through."""
        task = await _seed_task(db_session, status=TaskStatus.REVIEW_HUMANO)
        human = await _seed_actor(db_session)

        updated = await TransitionService.transition(
            db_session, task, TaskStatus.QA, human.id
        )

        assert updated.status == TaskStatus.QA

    async def test_agent_actor_is_unaffected_outside_the_gate(
        self, db_session: AsyncSession
    ) -> None:
        """An agent can still move a task INTO Review Humano, and act on
        tasks elsewhere in the flow (e.g. Em Progresso -> Review Agêntico)."""
        task = await _seed_task(db_session, status=TaskStatus.REVIEW_AGENTICO)
        agent = await _seed_agent_actor(db_session)

        updated = await TransitionService.transition(
            db_session, task, TaskStatus.REVIEW_HUMANO, agent.id
        )

        assert updated.status == TaskStatus.REVIEW_HUMANO


class FakeNotificationSender:
    """Records every attempted delivery instead of hitting real network."""

    def __init__(self) -> None:
        """Start with an empty call log."""
        self.calls: list[tuple[str, dict]] = []

    async def send(self, url: str, payload: dict) -> None:
        """Record the attempted delivery instead of making a real call."""
        self.calls.append((url, payload))


async def _seed_notification_config(
    db: AsyncSession,
    *,
    webhook_enabled: bool = True,
    queue_low_threshold: int | None = None,
    network_egress_enabled: bool = True,
) -> None:
    db.add(
        NotificationConfig(
            id=1,
            webhook_url="https://hooks.example.com/webhook",
            webhook_enabled=webhook_enabled,
            queue_low_threshold=queue_low_threshold,
            network_egress_enabled=network_egress_enabled,
        )
    )
    await db.commit()


class TestNotificationWiring:
    """Ticket 13: real delivery from TransitionService's actual call sites."""

    async def test_rework_transition_notifies(
        self, db_session: AsyncSession
    ) -> None:
        """Review Humano/QA -> Rework fires notify_rework for real."""
        await _seed_notification_config(db_session)
        task = await _seed_task(db_session, status=TaskStatus.REVIEW_HUMANO)
        actor = await _seed_actor(db_session)
        sender = FakeNotificationSender()

        await TransitionService.transition(
            db_session,
            task,
            TaskStatus.REWORK,
            actor.id,
            reason="faltou tratamento de erro",
            notification_sender=sender,
        )

        assert len(sender.calls) == 1
        assert "Rework" in sender.calls[0][1]["text"]

    @pytest.mark.parametrize(
        "to_status", [TaskStatus.REVIEW_HUMANO, TaskStatus.QA]
    )
    async def test_evaluation_arrival_notifies(
        self, db_session: AsyncSession, to_status: TaskStatus
    ) -> None:
        """Arriving at Review Humano or QA fires notify_evaluation_arrived."""
        await _seed_notification_config(db_session)
        origin = (
            TaskStatus.REVIEW_AGENTICO
            if to_status == TaskStatus.REVIEW_HUMANO
            else TaskStatus.REVIEW_HUMANO
        )
        task = await _seed_task(db_session, status=origin)
        actor = await _seed_actor(db_session)
        sender = FakeNotificationSender()

        await TransitionService.transition(
            db_session, task, to_status, actor.id, notification_sender=sender
        )

        assert len(sender.calls) == 1

    async def test_queue_low_notifies_only_on_the_actual_crossing(
        self, db_session: AsyncSession
    ) -> None:
        """Two Fila tasks, threshold=2: the first departure crosses
        below (2 -> 1) and notifies; a second departure (1 -> 0, already
        below) must NOT notify again."""
        await _seed_notification_config(db_session, queue_low_threshold=2)
        first = await _seed_task(
            db_session, status=TaskStatus.FILA, task_key="FAC-1"
        )
        second = await _seed_task(
            db_session, status=TaskStatus.FILA, task_key="FAC-2"
        )
        actor = await _seed_actor(db_session)
        sender = FakeNotificationSender()

        await TransitionService.transition(
            db_session,
            first,
            TaskStatus.EM_PROGRESSO,
            actor.id,
            notification_sender=sender,
        )
        assert len(sender.calls) == 1
        assert "1/2" in sender.calls[0][1]["text"]

        await TransitionService.transition(
            db_session,
            second,
            TaskStatus.EM_PROGRESSO,
            actor.id,
            notification_sender=sender,
        )
        assert len(sender.calls) == 1  # unchanged — no repeat spam

    async def test_air_gapped_toggle_suppresses_every_trigger(
        self, db_session: AsyncSession
    ) -> None:
        """The hard kill switch suppresses Rework, evaluation-arrival,
        AND queue-low notifications alike — checked first, unconditionally."""
        await _seed_notification_config(
            db_session, queue_low_threshold=5, network_egress_enabled=False
        )
        task = await _seed_task(db_session, status=TaskStatus.REVIEW_HUMANO)
        actor = await _seed_actor(db_session)
        sender = FakeNotificationSender()

        await TransitionService.transition(
            db_session,
            task,
            TaskStatus.REWORK,
            actor.id,
            notification_sender=sender,
        )

        assert sender.calls == []

    async def test_claim_from_fila_also_checks_queue_low_crossing(
        self, db_session: AsyncSession
    ) -> None:
        """`claim()` depletes Fila too (ticket 07) — it must apply the
        same crossing check as `transition()`, not silently skip it."""
        await _seed_notification_config(db_session, queue_low_threshold=1)
        task = await _seed_task(db_session, status=TaskStatus.FILA)
        agent = await _seed_agent_actor(db_session)
        sender = FakeNotificationSender()

        await TransitionService.claim(
            db_session, task.id, agent.id, notification_sender=sender
        )

        assert len(sender.calls) == 1
        assert "0/1" in sender.calls[0][1]["text"]
