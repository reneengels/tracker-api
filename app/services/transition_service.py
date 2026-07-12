"""
File: transition_service.py
Project: tracker-api
Created: Sunday, 12th July 2026
Author: Rene Engels

Copyright (c) 2025 Factory. All rights reserved.
"""

import uuid

from sqlalchemy.ext.asyncio import AsyncSession

from app.core import InvalidTransitionException
from app.models import TASK_STATUS_LABELS_PT, StatusTransition, Task, TaskStatus

# The full legal transition graph for the 10-status Scrumban flow
# (docs/02-workflow-scrumban.md §3). This ticket implements ONLY graph
# validation + persistence — the Rework/WIP-limit automations (auto-deriving
# `rework_origin_stage`, incrementing `return_count`, priority escalation,
# the Backlog→Fila WIP gate) are deliberately out of scope until ticket 03.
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
        Move a task to a new status, recording the transition.

        Args:
            db: Request-scoped async database session.
            task: The task to transition.
            to_status: The requested destination status.
            actor_id: The actor performing the move.
            reason: Optional free-text reason, persisted on the transition.

        Returns:
            Task: The task with its updated status.

        Raises:
            InvalidTransitionException: If `to_status` is not a legal move
                from the task's current status. The message is PT-BR and
                safe to show directly to the user.
        """
        from_status = task.status
        if not cls.is_valid(from_status, to_status):
            from_label = TASK_STATUS_LABELS_PT[from_status]
            to_label = TASK_STATUS_LABELS_PT[to_status]
            raise InvalidTransitionException(
                f"Não é possível mover de {from_label!s} para {to_label!s}."
            )

        db.add(
            StatusTransition(
                task_id=task.id,
                from_status=from_status,
                to_status=to_status,
                actor_id=actor_id,
                reason=reason,
            )
        )
        task.status = to_status

        await db.commit()
        await db.refresh(task)
        return task
