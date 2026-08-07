"""
File: task.py
Project: tracker-api
Created: Sunday, 12th July 2026
Author: Rene Engels

Copyright (c) 2025 Factory. All rights reserved.
"""

from datetime import date, datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict

from app.models import (
    ActorType,
    CodeArtifactKind,
    DemandSource,
    EstimateUnit,
    ReworkOriginStage,
    TaskPriority,
    TaskStatus,
    TaskType,
)


class TaskCreateRequest(BaseModel):
    """Minimal human-supplied fields to create a task."""

    title: str
    description: str | None = None


class TaskTransitionRequest(BaseModel):
    """Requested status move for a task."""

    to_status: TaskStatus
    reason: str | None = None


class TaskDependencyCreateRequest(BaseModel):
    """The task to register as a blocker of the target task."""

    depends_on_task_id: UUID


class TaskUpdateRequest(BaseModel):
    """
    Partial scalar-field edit, guarded by optimistic lock on `version`.

    `status` is deliberately excluded — status changes must go exclusively
    through `POST /tasks/{id}/transitions` (docs/04-arquitetura-tecnica.md
    §9 "nenhuma escrita de task.status acontece fora do TransitionService").
    `parent_task_id` is also excluded — no UI/logic for it yet (ticket 02).

    Only fields actually present in the request body are applied (see
    `model_dump(exclude_unset=True)` at the call site) — omitting a field
    leaves it unchanged, it is not reset to `None`.
    """

    model_config = ConfigDict(extra="forbid")

    version: int
    title: str | None = None
    description: str | None = None
    priority: TaskPriority | None = None
    due_date: date | None = None
    estimate_value: float | None = None
    estimate_unit: EstimateUnit | None = None
    type: TaskType | None = None
    tags: list[str] | None = None
    demand_source: DemandSource | None = None
    return_count: int | None = None
    rework_origin_stage: ReworkOriginStage | None = None
    last_return_reason: str | None = None


class CommentCreateRequest(BaseModel):
    """A freestanding comment, not tied to a status transition."""

    body: str


class NextStatusResponse(BaseModel):
    """
    The flow-graph-derived "suggested next status" shortcut, plus the
    full set of legal destinations from the task's current status.
    """

    suggested: TaskStatus | None
    valid_transitions: list[TaskStatus]


class ActorLite(BaseModel):
    """
    Minimal, non-sensitive projection of an `Actor` for embedding in
    other responses (e.g. a task's collaborator avatar stack) — no
    email or role, just enough to render an avatar with a human/agent
    indicator (docs/tickets/board-kanban.md req.2).
    """

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    name: str
    type: ActorType


class TaskLite(BaseModel):
    """
    Minimal projection of a `Task` for embedding as a blocker reference
    (`TaskResponse.blocked_by`) — enough to render a reference chip
    (key, title, status) without a follow-up request per blocker.
    """

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    task_key: str
    title: str
    status: TaskStatus


class LabelLite(BaseModel):
    """
    Minimal projection of a `Label` for embedding in a task response —
    enough to render a label chip (docs/tickets/visao-lista.md req.1).
    """

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    name: str
    dimension: str
    color: str


class TaskResponse(BaseModel):
    """Full task representation returned by the API."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    task_key: str
    title: str
    description: str | None
    status: TaskStatus
    priority: TaskPriority
    due_date: date | None
    estimate_value: float | None
    estimate_unit: EstimateUnit | None
    type: TaskType
    rework_origin_stage: ReworkOriginStage | None
    last_return_reason: str | None
    return_count: int
    tags: list[str] | None
    demand_source: DemandSource
    parent_task_id: UUID | None
    version: int
    created_at: datetime
    updated_at: datetime
    collaborators: list[ActorLite]
    blocked_by: list[TaskLite]
    labels: list[LabelLite]


class CommentResponse(BaseModel):
    """A single comment, with its author embedded (no follow-up lookup)."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    body: str
    author: ActorLite
    transition_id: UUID | None
    created_at: datetime


class StatusTransitionResponse(BaseModel):
    """A single row of the task's status history, actor embedded."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    from_status: TaskStatus
    to_status: TaskStatus
    actor: ActorLite
    reason: str | None
    created_at: datetime


class CodeArtifactResponse(BaseModel):
    """A PR/branch/commit reference (always empty until ticket 08 writes)."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    kind: CodeArtifactKind
    url: str
    label: str
    created_by: ActorLite
    created_at: datetime


class TaskDetailResponse(TaskResponse):
    """
    Full Detalhe da Tarefa payload: every `TaskResponse` field plus the
    comment thread, transition history, and code artifacts collection.
    """

    comments: list[CommentResponse]
    transitions: list[StatusTransitionResponse]
    code_artifacts: list[CodeArtifactResponse]


class TaskSearchResponse(BaseModel):
    """
    A page of the List View's cursor-paginated, filtered task stream
    (ticket 10) — flat and ordered by priority; client-side grouping by
    status + secondary priority sort happens over the accumulated pages.
    """

    tasks: list[TaskResponse]
    next_cursor: str | None
