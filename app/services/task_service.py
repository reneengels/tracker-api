"""
File: task_service.py
Project: tracker-api
Created: Sunday, 12th July 2026
Author: Rene Engels

Copyright (c) 2025 Factory. All rights reserved.
"""

import base64
from typing import Any
import uuid

from sqlalchemy import (
    String,
    and_,
    case,
    cast,
    exists,
    or_,
    select,
    text,
    update,
)
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core import (
    NotFoundException,
    OptimisticLockException,
    ValidationException,
)
from app.models import (
    ActorRole,
    DemandSource,
    Task,
    TaskActor,
    TaskLabel,
    TaskPriority,
    TaskStatus,
    TaskType,
)
from app.services.notification_service import (
    HttpNotificationSender,
    NotificationSender,
    notify_evaluation_arrived,
)

# Local default sender (ticket 13) — mirrors the same pattern used for
# `EventBus` defaults elsewhere: a real implementation by default,
# swappable per call for tests.
_DEFAULT_NOTIFICATION_SENDER = HttpNotificationSender()

# `Task.blocked_by` is a self-referential many-to-many relationship
# (secondary="task_dependency"); its declarative `lazy="selectin"` mapper
# default silently fails to apply under real async Postgres (it works
# under SQLite, which hid this until Postgres was actually available to
# test against) — accessing it then raises MissingGreenlet during
# serialization. Explicit eager-load options make every Task-returning
# query correct regardless of that mapper-level quirk.
_TASK_EAGER_OPTIONS = (
    selectinload(Task.collaborators),
    selectinload(Task.blocked_by),
    selectinload(Task.labels),
)

TASK_KEY_SEQUENCE = "task_key_seq"

# Mirrors app/mcp/server.py's `_PRIORITY_ORDER` CASE expression exactly
# (not imported from there to avoid a circular import — mcp/server.py
# already imports from this module). `TaskPriority` is a plain `StrEnum`
# with no inherent numeric order, so an explicit ordinal is needed for
# the List View's priority-ordered cursor (ticket 10).
_PRIORITY_ORDINALS: dict[TaskPriority, int] = {
    TaskPriority.URGENT: 0,
    TaskPriority.HIGH: 1,
    TaskPriority.NORMAL: 2,
    TaskPriority.LOW: 3,
}
_PRIORITY_ORDER = case(
    (Task.priority == TaskPriority.URGENT, 0),
    (Task.priority == TaskPriority.HIGH, 1),
    (Task.priority == TaskPriority.NORMAL, 2),
    (Task.priority == TaskPriority.LOW, 3),
    else_=4,
)

# Which statuses a role is expected to act on (ticket 11 — "Minhas
# Tarefas/Fila de Avaliação"). Hardcoded, like the suggested-next-status
# table elsewhere in this file — no ticket asks for this to be
# admin-configurable. Admin/AI_Agent have no compatible statuses here;
# this screen is human-only (reached via the JWT session, never an
# agent token), and Admin's job is configuration, not triage/review.
ROLE_COMPATIBLE_STATUSES: dict[ActorRole, tuple[TaskStatus, ...]] = {
    ActorRole.PO: (TaskStatus.TRIAGEM,),
    ActorRole.DEV: (TaskStatus.REVIEW_HUMANO,),
    ActorRole.QA: (TaskStatus.QA,),
    ActorRole.ADMIN: (),
    ActorRole.AI_AGENT: (),
}


def _encode_cursor(priority_ordinal: int, task_id: uuid.UUID) -> str:
    """Opaque keyset cursor: the last row's (priority_ordinal, id)."""
    raw = f"{priority_ordinal}:{task_id}"
    return base64.urlsafe_b64encode(raw.encode()).decode()


def _decode_cursor(cursor: str) -> tuple[int, uuid.UUID]:
    """
    Args:
        cursor: An opaque cursor previously returned by this function's
            encoder.

    Returns:
        tuple[int, uuid.UUID]: The decoded (priority_ordinal, task_id).

    Raises:
        ValidationException: If the cursor is malformed.
    """
    try:
        raw = base64.urlsafe_b64decode(cursor.encode()).decode()
        ordinal_str, id_str = raw.split(":", 1)
        return int(ordinal_str), uuid.UUID(id_str)
    except (ValueError, UnicodeDecodeError) as exc:
        raise ValidationException("Cursor inválido.") from exc


def format_task_key(sequence_value: int) -> str:
    """
    Render a raw sequence value as the human-readable task key.

    Args:
        sequence_value: The integer value pulled from `task_key_seq`.

    Returns:
        str: Readable key, e.g. `FAC-123`.
    """
    return f"FAC-{sequence_value}"


async def _next_task_key(db: AsyncSession) -> str:
    """Pull the next value from the Postgres `task_key_seq` sequence."""
    result = await db.execute(text(f"SELECT nextval('{TASK_KEY_SEQUENCE}')"))
    return format_task_key(result.scalar_one())


async def create_task(
    db: AsyncSession,
    title: str,
    description: str | None,
    demand_source: DemandSource | None = None,
    notification_sender: NotificationSender = _DEFAULT_NOTIFICATION_SENDER,
) -> Task:
    """
    Create a task with the minimal human-supplied fields.

    All other fields take their model defaults: `status=TRIAGEM`,
    `priority=NORMAL`, `type=FEATURE`, `demand_source=PO`,
    `return_count=0`.

    Args:
        db: Request-scoped async database session.
        title: Task title.
        description: Optional markdown description.
        demand_source: Explicit demand source (e.g. `AGENTE_PO` for the
            Agente PO MCP persona, ticket 09). `None` (the REST endpoint's
            behavior, unchanged) leaves it to the model's `PO` default.
        notification_sender: Slack/Teams delivery mechanism (ticket 13)
            for the "arrived for evaluation" notification — every new
            task starts in `TRIAGEM`, which is exactly that. Defaults to
            a real HTTP sender, swappable in tests.

    Returns:
        Task: The newly created, persisted task.
    """
    kwargs: dict[str, object] = {}
    if demand_source is not None:
        kwargs["demand_source"] = demand_source
    task = Task(
        task_key=await _next_task_key(db),
        title=title,
        description=description,
        **kwargs,
    )
    db.add(task)
    await db.commit()
    await db.refresh(task)

    # Fire only after a successful commit — never for a task that didn't
    # actually persist. A delivery failure is swallowed internally.
    await notify_evaluation_arrived(db, task, "Triagem", notification_sender)

    return task


async def list_tasks(db: AsyncSession) -> list[Task]:
    """
    List every task, unfiltered.

    Args:
        db: Request-scoped async database session.

    Returns:
        list[Task]: All tasks. Filtering/pagination arrive in ticket 10.
    """
    result = await db.execute(
        select(Task).order_by(Task.created_at).options(*_TASK_EAGER_OPTIONS)
    )
    return list(result.scalars().all())


async def get_task_or_404(db: AsyncSession, task_id: uuid.UUID) -> Task:
    """
    Fetch a task by id.

    Args:
        db: Request-scoped async database session.
        task_id: The task's UUID.

    Returns:
        Task: The matching task.

    Raises:
        NotFoundException: If no task with that id exists.
    """
    result = await db.execute(
        select(Task).where(Task.id == task_id).options(*_TASK_EAGER_OPTIONS)
    )
    task = result.scalar_one_or_none()
    if task is None:
        raise NotFoundException(f"Task {task_id!s} not found")
    return task


async def update_task_fields(
    db: AsyncSession,
    task_id: uuid.UUID,
    version: int,
    fields: dict[str, Any],
) -> Task:
    """
    Apply a partial scalar-field edit guarded by optimistic lock.

    Mirrors the ticket's literal SQL pattern
    (`WHERE id = :id AND version = :v`): a single conditional UPDATE that
    only succeeds if the caller's believed `version` still matches the
    row's current value, incrementing it by one on success. `status` must
    never be one of `fields` — it is not a valid target for this
    conditional UPDATE and must go through `TransitionService` instead.

    Args:
        db: Request-scoped async database session.
        task_id: The task being edited.
        version: The version the caller last saw.
        fields: Column name -> new value, for any subset of the editable
            scalar fields (already validated/whitelisted by
            `TaskUpdateRequest`).

    Returns:
        Task: The freshly reloaded task, fields applied.

    Raises:
        NotFoundException: If no task with `task_id` exists.
        OptimisticLockException: If the row's current `version` doesn't
            match `version` — someone else edited it first.
    """
    result = await db.execute(
        update(Task)
        .where(Task.id == task_id, Task.version == version)
        .values(**fields, version=Task.version + 1)
    )
    if result.rowcount == 0:
        await get_task_or_404(
            db, task_id
        )  # raises NotFoundException if missing
        raise OptimisticLockException()

    await db.commit()
    return await get_task_or_404(db, task_id)


async def search_tasks(
    db: AsyncSession,
    *,
    collaborator_ids: list[str] | None = None,
    priorities: list[TaskPriority] | None = None,
    task_type: TaskType | None = None,
    label_ids: list[uuid.UUID] | None = None,
    project_epico_label_id: uuid.UUID | None = None,
    tags: list[str] | None = None,
    q: str | None = None,
    my_queue: bool = False,
    caller_actor_id: uuid.UUID | None = None,
    caller_actor_role: ActorRole | None = None,
    cursor: str | None = None,
    limit: int = 30,
) -> tuple[list[Task], str | None]:
    """
    Filtered, cursor-paginated task search for the List View (ticket 10).

    Every filter dimension combines with AND; multiple values within one
    dimension combine with OR (docs/tickets/visao-lista.md req.4). The
    result is a flat stream ordered by priority globally — grouping by
    status and secondary priority-sort within each group are resolved
    client-side over the accumulated pages, not here.

    Args:
        db: Request-scoped async database session.
        collaborator_ids: Actor ids to match against `TASK_ACTOR`, OR'd
            together. The literal value `"unassigned"` (in place of a
            real actor id) matches tasks with zero collaborators; it can
            combine with real ids in the same call.
        priorities: `TaskPriority` values, OR'd together.
        task_type: A single `TaskType` value.
        label_ids: Label ids to match (any dimension), OR'd together —
            the general "labels" filter.
        project_epico_label_id: A single label id — a separate,
            single-select filter distinct from `label_ids`, per the
            ticket's explicit "projeto_epico (única)" vs. "labels (multi,
            OR)" distinction.
        tags: Values to match against `Task.tags` (the closed-enum string
            array already on the task, unrelated to `Label`), OR'd
            together.
        q: Free-text match against `title`, `description`, `task_key`
            (case-insensitive substring).
        my_queue: "Minhas Tarefas/Fila de Avaliação" (ticket 11) — when
            `True`, additionally restricts to `Task.status` values
            compatible with `caller_actor_role` (see
            `ROLE_COMPATIBLE_STATUSES`) AND (the caller is among the
            task's collaborators OR the task has zero collaborators).
            Combines with every other filter dimension via AND, same as
            the rest of this function. A role with no compatible statuses
            (Admin/AI_Agent) matches nothing, not everything.
        caller_actor_id: The authenticated caller's actor id — required
            when `my_queue=True`.
        caller_actor_role: The authenticated caller's role — required
            when `my_queue=True`.
        cursor: An opaque cursor from a previous call's `next_cursor`;
            omit for the first page.
        limit: Page size.

    Returns:
        tuple[list[Task], str | None]: The page of tasks (priority
        order), and the cursor for the next page, or `None` if this was
        the last page.
    """
    query = select(Task).options(*_TASK_EAGER_OPTIONS)

    if my_queue:
        compatible_statuses = ROLE_COMPATIBLE_STATUSES.get(
            caller_actor_role, ()
        )
        query = query.where(Task.status.in_(compatible_statuses))
        query = query.where(
            or_(
                Task.id.in_(
                    select(TaskActor.task_id).where(
                        TaskActor.actor_id == caller_actor_id
                    )
                ),
                ~exists(
                    select(TaskActor.task_id).where(
                        TaskActor.task_id == Task.id
                    )
                ),
            )
        )

    if collaborator_ids:
        real_ids = [cid for cid in collaborator_ids if cid != "unassigned"]
        conditions = []
        if real_ids:
            conditions.append(
                Task.id.in_(
                    select(TaskActor.task_id).where(
                        TaskActor.actor_id.in_(real_ids)
                    )
                )
            )
        if "unassigned" in collaborator_ids:
            conditions.append(
                ~exists(
                    select(TaskActor.task_id).where(
                        TaskActor.task_id == Task.id
                    )
                )
            )
        query = query.where(or_(*conditions))

    if priorities:
        query = query.where(Task.priority.in_(priorities))

    if task_type is not None:
        query = query.where(Task.type == task_type)

    if label_ids:
        query = query.where(
            Task.id.in_(
                select(TaskLabel.task_id).where(
                    TaskLabel.label_id.in_(label_ids)
                )
            )
        )

    if project_epico_label_id is not None:
        query = query.where(
            Task.id.in_(
                select(TaskLabel.task_id).where(
                    TaskLabel.label_id == project_epico_label_id
                )
            )
        )

    if tags:
        # `Task.tags` is a JSON array (no native Postgres ARRAY yet — see
        # its column comment); a portable substring match on the quoted
        # element avoids dialect-specific JSON operators, which matters
        # since this runs against both SQLite (unit tests) and Postgres.
        query = query.where(
            or_(*(cast(Task.tags, String).like(f'%"{tag}"%') for tag in tags))
        )

    if q:
        pattern = f"%{q}%"
        query = query.where(
            or_(
                Task.title.ilike(pattern),
                Task.description.ilike(pattern),
                Task.task_key.ilike(pattern),
            )
        )

    if cursor:
        cursor_ordinal, cursor_id = _decode_cursor(cursor)
        query = query.where(
            or_(
                cursor_ordinal < _PRIORITY_ORDER,
                and_(cursor_ordinal == _PRIORITY_ORDER, Task.id > cursor_id),
            )
        )

    query = query.order_by(_PRIORITY_ORDER, Task.id).limit(limit)

    result = await db.execute(query)
    tasks = list(result.scalars().all())

    next_cursor = None
    if len(tasks) == limit:
        last = tasks[-1]
        next_cursor = _encode_cursor(_PRIORITY_ORDINALS[last.priority], last.id)

    return tasks, next_cursor
