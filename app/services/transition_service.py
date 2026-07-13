"""
File: transition_service.py
Project: tracker-api
Created: Sunday, 12th July 2026
Author: Rene Engels

Copyright (c) 2025 Factory. All rights reserved.
"""

from datetime import UTC, datetime
import uuid

from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import (
    AgentGateForbiddenException,
    InvalidTransitionException,
    TaskAlreadyClaimedException,
)
from app.models import (
    TASK_STATUS_LABELS_PT,
    Actor,
    ActorType,
    Comment,
    ReworkOriginStage,
    StatusTransition,
    Task,
    TaskActor,
    TaskPriority,
    TaskStatus,
    TaskType,
    WorkflowConfig,
)
from app.services.collaborator_service import _insert_ignoring_conflict
from app.services.event_bus import EventBus, InMemoryEventBus
from app.services.notification_service import (
    HttpNotificationSender,
    NotificationSender,
    get_effective_notification_config,
    notify_evaluation_arrived,
    notify_queue_low,
    notify_rework,
)

# Shared no-op-in-practice default for callers that don't care about
# real-time fan-out (most existing tests) — no one subscribes to this
# instance, so it's inert. Callers that DO care (the router, and
# ticket-06 tests asserting on published events) pass their own bus.
_DEFAULT_EVENT_BUS = InMemoryEventBus()

# Local default sender (ticket 13) — mirrors `_DEFAULT_EVENT_BUS`'s
# pattern exactly: a real implementation by default, swappable per call
# for tests that want to assert on attempted deliveries without hitting
# real network.
_DEFAULT_NOTIFICATION_SENDER = HttpNotificationSender()

# PT-BR stage label for the "arrived for evaluation" notification —
# only Review Humano/QA go through TransitionService (Triagem arrivals
# are task creation, handled in task_service.create_task instead).
_EVALUATION_STAGE_LABELS: dict[TaskStatus, str] = {
    TaskStatus.REVIEW_HUMANO: "Review Humano",
    TaskStatus.QA: "QA",
}

# The full legal transition graph for the 10-status Scrumban flow
# (docs/02-workflow-scrumban.md §3). Ticket 02 implemented graph validation
# + persistence; ticket 03 (this file) adds the Rework/WIP-limit automation
# side-effects on top — it does not change which (from, to) pairs are legal.
_TRANSITION_GRAPH: dict[TaskStatus, frozenset[TaskStatus]] = {
    TaskStatus.TRIAGEM: frozenset(
        {TaskStatus.BACKLOG, TaskStatus.REJEITADO_CANCELADO}
    ),
    TaskStatus.BACKLOG: frozenset(
        {TaskStatus.FILA, TaskStatus.REJEITADO_CANCELADO}
    ),
    TaskStatus.FILA: frozenset({TaskStatus.EM_PROGRESSO}),
    TaskStatus.REWORK: frozenset({TaskStatus.EM_PROGRESSO}),
    TaskStatus.EM_PROGRESSO: frozenset({TaskStatus.REVIEW_AGENTICO}),
    TaskStatus.REVIEW_AGENTICO: frozenset(
        {TaskStatus.REVIEW_HUMANO, TaskStatus.EM_PROGRESSO}
    ),
    TaskStatus.REVIEW_HUMANO: frozenset({TaskStatus.QA, TaskStatus.REWORK}),
    TaskStatus.QA: frozenset({TaskStatus.PRONTO, TaskStatus.REWORK}),
    TaskStatus.PRONTO: frozenset(),
    TaskStatus.REJEITADO_CANCELADO: frozenset(),
}

# A rework return escalates priority by one step, capped at URGENT — a
# task that has already returned as many times as it takes to reach
# URGENT simply stays there on further returns.
_PRIORITY_ESCALATION: dict[TaskPriority, TaskPriority] = {
    TaskPriority.LOW: TaskPriority.NORMAL,
    TaskPriority.NORMAL: TaskPriority.HIGH,
    TaskPriority.HIGH: TaskPriority.URGENT,
    TaskPriority.URGENT: TaskPriority.URGENT,
}

# The two human bottlenecks whose occupancy gates Backlog→Fila releases,
# when a WIP limit is configured for them (docs/02-workflow-scrumban.md
# §6). `workflow_config` has a row for every status (for the Admin
# editor's uniformity, ticket 12) but only these two are read here.
_WIP_GATED_STATUSES: tuple[TaskStatus, ...] = (
    TaskStatus.REVIEW_HUMANO,
    TaskStatus.QA,
)

# The single "forward/approve" edge per status, for statuses with more
# than one legal destination — the Detalhe da Tarefa screen's quick-access
# shortcut (ticket 05). Reject/bounce paths (Rework, Rejeitado/Cancelado,
# the Review Agêntico "reprova" loop) are never the suggestion; they stay
# reachable only via the free status selector. Hardcoded rather than
# derived from "first item in the graph's set" — that would be
# non-deterministic (sets are unordered) and semantically wrong (it could
# just as easily suggest the reject path).
_SUGGESTED_NEXT: dict[TaskStatus, TaskStatus | None] = {
    TaskStatus.TRIAGEM: TaskStatus.BACKLOG,
    TaskStatus.BACKLOG: TaskStatus.FILA,
    TaskStatus.FILA: TaskStatus.EM_PROGRESSO,
    TaskStatus.REWORK: TaskStatus.EM_PROGRESSO,
    TaskStatus.EM_PROGRESSO: TaskStatus.REVIEW_AGENTICO,
    TaskStatus.REVIEW_AGENTICO: TaskStatus.REVIEW_HUMANO,
    TaskStatus.REVIEW_HUMANO: TaskStatus.QA,
    TaskStatus.QA: TaskStatus.PRONTO,
    TaskStatus.PRONTO: None,
    TaskStatus.REJEITADO_CANCELADO: None,
}


class TransitionService:
    """
    The single write-port for `Task.status`.

    Called identically by the REST adapter (this ticket) and, in a future
    ticket, the MCP adapter — no other code path may assign `task.status`
    directly (docs/04-arquitetura-tecnica.md §9 "Regra de invariante").
    """

    @staticmethod
    def is_valid(from_status: TaskStatus, to_status: TaskStatus) -> bool:
        """
        Check whether a status move is legal per the flow graph.

        Args:
            from_status: The task's current status.
            to_status: The requested destination status.

        Returns:
            bool: True if the move is a legal edge in the flow graph.
        """
        return to_status in _TRANSITION_GRAPH.get(from_status, frozenset())

    @staticmethod
    def valid_transitions(from_status: TaskStatus) -> list[TaskStatus]:
        """
        The full set of legal destinations from a status, for the "próximo
        status sugerido" endpoint's `valid_transitions` field (ticket 05).

        Args:
            from_status: The task's current status.

        Returns:
            list[TaskStatus]: Every legal destination, in `TaskStatus`
            declaration order (deterministic, not set-iteration order).
        """
        legal = _TRANSITION_GRAPH.get(from_status, frozenset())
        return [status for status in TaskStatus if status in legal]

    @staticmethod
    def suggested_next_status(from_status: TaskStatus) -> TaskStatus | None:
        """
        The single "forward/approve" shortcut destination from a status,
        or `None` for a terminal status — see `_SUGGESTED_NEXT`.

        Args:
            from_status: The task's current status.

        Returns:
            TaskStatus | None: The suggested destination, if any.
        """
        return _SUGGESTED_NEXT[from_status]

    @staticmethod
    async def _check_wip_gate(db: AsyncSession) -> None:
        """
        Reject Backlog→Fila if a gated bottleneck status is at its
        configured WIP limit.

        Statuses with no configured limit (`wip_limit IS NULL`) never
        gate — this is the default until an Admin sets one (ticket 12).

        Raises:
            InvalidTransitionException: If any gated status is at or over
                its configured limit, naming which one and its current
                occupancy in a PT-BR message safe to show the user.
        """
        result = await db.execute(
            select(WorkflowConfig).where(
                WorkflowConfig.status.in_(_WIP_GATED_STATUSES),
                WorkflowConfig.wip_limit.is_not(None),
            )
        )
        for config in result.scalars().all():
            count_result = await db.execute(
                select(func.count())
                .select_from(Task)
                .where(Task.status == config.status)
            )
            current_count = count_result.scalar_one()
            if current_count >= config.wip_limit:
                label = TASK_STATUS_LABELS_PT[config.status]
                raise InvalidTransitionException(
                    f"Não é possível liberar para a Fila: {label!s} está "
                    f"no limite de WIP ({current_count}/{config.wip_limit})."
                )

    @staticmethod
    async def _count_fila(db: AsyncSession) -> int:
        """Current count of `FILA` tasks (ticket 13's queue-low check)."""
        result = await db.execute(
            select(func.count())
            .select_from(Task)
            .where(Task.status == TaskStatus.FILA)
        )
        return result.scalar_one()

    @classmethod
    async def _notify_if_queue_crossed_low(
        cls,
        db: AsyncSession,
        count_before: int,
        notification_sender: NotificationSender,
    ) -> None:
        """
        Fire the queue-low notification only on the actual crossing —
        `count_before` was `>= threshold` and the post-departure count
        (`count_before - 1`, since exactly one task just left `FILA`) is
        `< threshold` — never on every subsequent departure while
        already below it (that would spam the same meeting signal
        repeatedly). No-ops if no threshold is configured.

        Args:
            db: Request-scoped async database session.
            count_before: The `FILA` count as it was immediately before
                this specific task's departure.
            notification_sender: Delivery mechanism for the notification.
        """
        config = await get_effective_notification_config(db)
        threshold = config.queue_low_threshold
        if threshold is None:
            return

        count_after = count_before - 1
        if count_before >= threshold and count_after < threshold:
            await notify_queue_low(
                db, count_after, threshold, notification_sender
            )

    @classmethod
    async def transition(
        cls,
        db: AsyncSession,
        task: Task,
        to_status: TaskStatus,
        actor_id: uuid.UUID,
        reason: str | None = None,
        event_bus: EventBus = _DEFAULT_EVENT_BUS,
        notification_sender: NotificationSender = _DEFAULT_NOTIFICATION_SENDER,
    ) -> Task:
        """
        Move a task to a new status, recording the transition and applying
        the Rework/WIP-limit automations (docs/04-arquitetura-tecnica.md §9).

        Args:
            db: Request-scoped async database session.
            task: The task to transition.
            to_status: The requested destination status.
            actor_id: The actor performing the move.
            reason: Optional free-text reason. Persisted on the transition
                row always, and — regardless of destination status —
                written as a `Comment` linked to the transition (ticket 05:
                the optional comment-on-status-change applies to any
                move, not just Rework). If the destination is a
                Review-Humano/QA→Rework bounce specifically, the same
                text is ALSO written to `task.last_return_reason` (one
                input, two writes for that one case; the `Comment` write
                itself only ever happens once per transition).
            event_bus: Real-time fan-out sink (ticket 06). Publishes a
                `status_transition` event always, and a `comment_created`
                event too when `reason` is given. Defaults to a shared,
                unsubscribed instance for callers that don't care.
            notification_sender: Slack/Teams delivery mechanism (ticket
                13) for Rework/queue-low/evaluation-arrived notifications.
                Defaults to a real HTTP sender, swappable in tests.

        Returns:
            Task: The task with its updated status and any automation
            side-effects (rework fields, priority) applied.

        Raises:
            InvalidTransitionException: If `to_status` is not a legal move
                from the task's current status, or if a Backlog→Fila move
                is blocked by a gated bottleneck at its WIP limit. The
                message is PT-BR and safe to show directly to the user.
            AgentGateForbiddenException: If the acting actor is an
                `ai_agent` and the task's current status is
                `REVIEW_HUMANO` or `QA` (ticket 09, barreira dupla) —
                checked before graph validity, and independent of the
                caller's token scope (Barreira 1 is a token-issuance
                concern; this is the domain-level redundancy).
        """
        from_status = task.status
        if from_status in (TaskStatus.REVIEW_HUMANO, TaskStatus.QA):
            actor = await db.get(Actor, actor_id)
            if actor is not None and actor.type == ActorType.AI_AGENT:
                raise AgentGateForbiddenException()

        if not cls.is_valid(from_status, to_status):
            from_label = TASK_STATUS_LABELS_PT[from_status]
            to_label = TASK_STATUS_LABELS_PT[to_status]
            raise InvalidTransitionException(
                f"Não é possível mover de {from_label!s} para {to_label!s}."
            )

        if from_status == TaskStatus.BACKLOG and to_status == TaskStatus.FILA:
            await cls._check_wip_gate(db)

        # Snapshot the Fila count before this departure, if relevant —
        # needed to detect an actual threshold crossing after commit
        # (ticket 13). `None` means "not a Fila departure, skip the
        # queue-low check entirely."
        fila_count_before = (
            await cls._count_fila(db)
            if from_status == TaskStatus.FILA
            else None
        )

        transition_id = uuid.uuid4()
        db.add(
            StatusTransition(
                id=transition_id,
                task_id=task.id,
                from_status=from_status,
                to_status=to_status,
                actor_id=actor_id,
                reason=reason,
            )
        )
        # Explicit flush before adding the (possibly) FK-linked Comment:
        # SQLAlchemy's unit-of-work only orders inserts by dependency
        # when an ORM `relationship()` connects the two pending objects;
        # `Comment.transition_id` is a bare id match, not a navigated
        # relationship, so without this the two inserts can flush in
        # registration order and Postgres (unlike SQLite's default
        # unenforced FK checking) rejects the Comment row outright when
        # its own StatusTransition hasn't landed yet.
        await db.flush()

        comment_id: uuid.UUID | None = None
        if reason:
            comment_id = uuid.uuid4()
            db.add(
                Comment(
                    id=comment_id,
                    task_id=task.id,
                    author_id=actor_id,
                    body=reason,
                    transition_id=transition_id,
                )
            )

        is_rework_return = to_status == TaskStatus.REWORK and from_status in (
            TaskStatus.REVIEW_HUMANO,
            TaskStatus.QA,
        )
        if is_rework_return:
            task.rework_origin_stage = ReworkOriginStage(from_status.value)
            task.return_count += 1
            task.type = TaskType.REWORK
            task.priority = _PRIORITY_ESCALATION[task.priority]
            if reason:
                task.last_return_reason = reason

        task.status = to_status

        await event_bus.publish(
            db,
            {
                "event": "status_transition",
                "task_id": str(task.id),
                "from_status": from_status.value,
                "to_status": to_status.value,
                "actor_id": str(actor_id),
            },
        )
        if comment_id is not None:
            await event_bus.publish(
                db,
                {
                    "event": "comment_created",
                    "task_id": str(task.id),
                    "comment_id": str(comment_id),
                    "author_id": str(actor_id),
                    "created_at": datetime.now(UTC).isoformat(),
                    "transition_id": str(transition_id),
                },
            )

        await db.commit()
        await db.refresh(task)

        # Notifications fire only after a successful commit — never for
        # a change that didn't actually persist (ticket 13). A delivery
        # failure here is swallowed internally by `_send_notification`
        # and never propagates back to this caller.
        if is_rework_return:
            await notify_rework(db, task, reason, notification_sender)
        if to_status in _EVALUATION_STAGE_LABELS:
            await notify_evaluation_arrived(
                db,
                task,
                _EVALUATION_STAGE_LABELS[to_status],
                notification_sender,
            )
        if fila_count_before is not None:
            await cls._notify_if_queue_crossed_low(
                db, fila_count_before, notification_sender
            )

        return task

    @classmethod
    async def claim(
        cls,
        db: AsyncSession,
        task_id: uuid.UUID,
        actor_id: uuid.UUID,
        event_bus: EventBus = _DEFAULT_EVENT_BUS,
        notification_sender: NotificationSender = _DEFAULT_NOTIFICATION_SENDER,
    ) -> Task:
        """
        Atomically claim a `FILA`/`REWORK` task for an agent (ticket 07):
        move it to `EM_PROGRESSO` and add the caller as a collaborator, in
        a single race-safe operation. If two callers race for the same
        item, exactly one succeeds.

        Unlike `transition()`'s read-then-write pattern (fine for a single
        human clicking once), this issues a genuinely atomic conditional
        `UPDATE ... WHERE id = :id AND status = :candidate` per candidate
        origin status, checked in priority order (`REWORK` before `FILA`,
        docs/02-workflow-scrumban.md §3 "Rework é sempre drenado
        primeiro"). Postgres's row-level locking makes the WHERE clause
        the actual mutex: a concurrent caller's UPDATE blocks on the same
        row until the winner's transaction commits, then re-evaluates its
        predicate against the now-`EM_PROGRESSO` row and affects zero rows
        — no explicit `SELECT ... FOR UPDATE` needed. This remains the
        sole write-port for `task.status` (docs/04-arquitetura-tecnica.md
        §4 invariant) — just a second, specialized method on the same
        class, not a bypass.

        Args:
            db: Request-scoped async database session.
            task_id: The task to claim.
            actor_id: The claiming agent's actor id.
            event_bus: Real-time fan-out sink (ticket 06). Defaults to a
                shared, unsubscribed instance for callers that don't care.
            notification_sender: Slack/Teams delivery mechanism (ticket
                13) for the queue-low notification, if claiming from
                `FILA` crosses the configured threshold. Defaults to a
                real HTTP sender, swappable in tests.

        Returns:
            Task: The claimed task, now `EM_PROGRESSO`, with the caller
            among its collaborators.

        Raises:
            NotFoundException: If `task_id` doesn't exist.
            TaskAlreadyClaimedException: If the task isn't currently
                `FILA`/`REWORK` — already claimed by another agent, or in
                some other status entirely.
        """
        # Snapshot the Fila count up front (cheap, and we don't yet know
        # whether Fila is the candidate that will actually win below) —
        # only used for the queue-low check if `from_status` turns out
        # to be `FILA` (ticket 13).
        fila_count_before = await cls._count_fila(db)

        from_status: TaskStatus | None = None
        for candidate in (TaskStatus.REWORK, TaskStatus.FILA):
            result = await db.execute(
                update(Task)
                .where(Task.id == task_id, Task.status == candidate)
                .values(
                    status=TaskStatus.EM_PROGRESSO, version=Task.version + 1
                )
            )
            if result.rowcount == 1:
                from_status = candidate
                break

        if from_status is None:
            # Avoid a needless import cycle: task_service doesn't import
            # this module, so importing it here (not at module scope) is
            # the simplest way to reuse its existing 404 lookup.
            from app.services.task_service import get_task_or_404

            await get_task_or_404(db, task_id)  # raises if truly missing
            raise TaskAlreadyClaimedException()

        transition_id = uuid.uuid4()
        db.add(
            StatusTransition(
                id=transition_id,
                task_id=task_id,
                from_status=from_status,
                to_status=TaskStatus.EM_PROGRESSO,
                actor_id=actor_id,
            )
        )
        await db.flush()

        insert = _insert_ignoring_conflict(db.bind.dialect.name)
        await db.execute(
            insert(TaskActor)
            .values(task_id=task_id, actor_id=actor_id)
            .on_conflict_do_nothing(index_elements=["task_id", "actor_id"])
        )

        await event_bus.publish(
            db,
            {
                "event": "status_transition",
                "task_id": str(task_id),
                "from_status": from_status.value,
                "to_status": TaskStatus.EM_PROGRESSO.value,
                "actor_id": str(actor_id),
            },
        )

        await db.commit()

        if from_status == TaskStatus.FILA:
            await cls._notify_if_queue_crossed_low(
                db, fila_count_before, notification_sender
            )

        from app.services.task_service import get_task_or_404

        return await get_task_or_404(db, task_id)
