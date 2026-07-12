"""
File: transition_service.py
Project: tracker-api
Created: Sunday, 12th July 2026
Author: Rene Engels

Copyright (c) 2025 Factory. All rights reserved.
"""

import uuid

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import InvalidTransitionException
from app.models import (
    TASK_STATUS_LABELS_PT,
    Comment,
    ReworkOriginStage,
    StatusTransition,
    Task,
    TaskPriority,
    TaskStatus,
    TaskType,
    WorkflowConfig,
)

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

    @classmethod
    async def transition(
        cls,
        db: AsyncSession,
        task: Task,
        to_status: TaskStatus,
        actor_id: uuid.UUID,
        reason: str | None = None,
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
                row always; if the destination is Rework, the same text is
                also written to `task.last_return_reason` and as a
                `Comment` linked to the transition (one input, two writes).

        Returns:
            Task: The task with its updated status and any automation
            side-effects (rework fields, priority) applied.

        Raises:
            InvalidTransitionException: If `to_status` is not a legal move
                from the task's current status, or if a Backlog→Fila move
                is blocked by a gated bottleneck at its WIP limit. The
                message is PT-BR and safe to show directly to the user.
        """
        from_status = task.status
        if not cls.is_valid(from_status, to_status):
            from_label = TASK_STATUS_LABELS_PT[from_status]
            to_label = TASK_STATUS_LABELS_PT[to_status]
            raise InvalidTransitionException(
                f"Não é possível mover de {from_label!s} para {to_label!s}."
            )

        if from_status == TaskStatus.BACKLOG and to_status == TaskStatus.FILA:
            await cls._check_wip_gate(db)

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
                db.add(
                    Comment(
                        task_id=task.id,
                        author_id=actor_id,
                        body=reason,
                        transition_id=transition_id,
                    )
                )

        task.status = to_status

        await db.commit()
        await db.refresh(task)
        return task
