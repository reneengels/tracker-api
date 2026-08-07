"""
File: admin.py
Project: tracker-api
Created: Sunday, 12th July 2026
Author: Rene Engels

Copyright (c) 2025 Factory. All rights reserved.
"""

from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict, EmailStr

from app.models import ActorRole, ActorType, TaskStatus


class UserResponse(BaseModel):
    """An Actor as managed by the Admin users screen (no password hash)."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    name: str
    email: str | None
    type: ActorType
    role: ActorRole
    active: bool


class UserCreateRequest(BaseModel):
    """
    Create an Actor — human or ai_agent.

    `password` is required (and hashed) when `type=human`; ignored when
    `type=ai_agent` (an AI agent has no password — it authenticates via a
    separate per-agent token, minted afterward via the agent-tokens
    endpoints once this Actor exists).
    """

    name: str
    type: ActorType
    role: ActorRole
    email: EmailStr | None = None
    password: str | None = None


class UserUpdateRequest(BaseModel):
    """Partial edit — name/role/active; no password reset/type change."""

    model_config = ConfigDict(extra="forbid")

    name: str | None = None
    role: ActorRole | None = None
    active: bool | None = None


class LabelCreateRequest(BaseModel):
    """Create a label — open vocabulary, `dimension` is free-form."""

    name: str
    dimension: str
    color: str


class LabelUpdateRequest(BaseModel):
    """Partial edit of an existing label."""

    model_config = ConfigDict(extra="forbid")

    name: str | None = None
    dimension: str | None = None
    color: str | None = None


class WorkflowConfigResponse(BaseModel):
    """A single status's WIP limit configuration."""

    model_config = ConfigDict(from_attributes=True)

    status: TaskStatus
    wip_limit: int | None


class WorkflowConfigUpdateRequest(BaseModel):
    """Set (or unset, via `null`) a status's WIP limit."""

    model_config = ConfigDict(extra="forbid")

    wip_limit: int | None


class AgentTokenResponse(BaseModel):
    """An agent token's metadata — never the raw secret or its hash."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    actor_id: UUID
    actor_name: str
    scope: list[str]
    active: bool
    created_at: datetime


class AgentTokenCreateRequest(BaseModel):
    """Mint a new token for an existing `ai_agent` Actor."""

    actor_id: UUID
    scope: list[str]


class AgentTokenCreateResponse(AgentTokenResponse):
    """
    The one-time response to a successful token mint.

    `token` is the raw plaintext secret — shown here once; only its hash
    is persisted, so it is never retrievable again after this response.
    """

    token: str


class NotificationConfigResponse(BaseModel):
    """The singleton Slack/Teams notification settings row (ticket 13)."""

    model_config = ConfigDict(from_attributes=True)

    webhook_url: str | None
    webhook_enabled: bool
    queue_low_threshold: int | None
    network_egress_enabled: bool


class NotificationConfigUpdateRequest(BaseModel):
    """
    Partial update of the notification settings.

    `webhook_url`/`queue_low_threshold` are themselves nullable (an
    Admin can deliberately clear either), so only fields actually
    present in the request body are applied — see
    `model_dump(exclude_unset=True)` at the call site, mirroring
    `TaskUpdateRequest`'s existing convention.
    """

    model_config = ConfigDict(extra="forbid")

    webhook_url: str | None = None
    webhook_enabled: bool | None = None
    queue_low_threshold: int | None = None
    network_egress_enabled: bool | None = None
