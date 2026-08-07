"""
File: admin.py
Project: tracker-api
Created: Sunday, 12th July 2026
Author: Rene Engels

Copyright (c) 2025 Factory. All rights reserved.
"""

from uuid import UUID

from fastapi import APIRouter, status

from app.db import DbSessionDep
from app.dependecies import CurrentActorDep, RequireAdminDep
from app.models import Actor, TaskStatus
from app.schemas.api import (
    AgentTokenCreateRequest,
    AgentTokenCreateResponse,
    AgentTokenResponse,
    LabelCreateRequest,
    LabelLite,
    LabelUpdateRequest,
    NotificationConfigResponse,
    NotificationConfigUpdateRequest,
    SuccessResponse,
    UserCreateRequest,
    UserResponse,
    UserUpdateRequest,
    WorkflowConfigResponse,
    WorkflowConfigUpdateRequest,
)
from app.services.agent_token_service import (
    create_agent_token,
    list_agent_tokens,
    revoke_agent_token,
)
from app.services.label_service import create_label, list_labels, update_label
from app.services.notification_config_service import (
    get_notification_config,
    update_notification_config,
)
from app.services.user_service import create_user, list_users, update_user
from app.services.workflow_config_service import (
    list_workflow_config,
    update_workflow_config,
)

router = APIRouter(tags=["admin"])


# --- Users ---------------------------------------------------------------


@router.get("/admin/users", response_model=SuccessResponse[list[UserResponse]])
async def list_users_endpoint(
    db: DbSessionDep, _admin: RequireAdminDep
) -> SuccessResponse[list[UserResponse]]:
    """List every Actor (human and ai_agent). Admin-only."""
    users = await list_users(db)
    return SuccessResponse(
        data=[UserResponse.model_validate(user) for user in users]
    )


@router.post(
    "/admin/users",
    response_model=SuccessResponse[UserResponse],
    status_code=status.HTTP_201_CREATED,
)
async def create_user_endpoint(
    payload: UserCreateRequest, db: DbSessionDep, _admin: RequireAdminDep
) -> SuccessResponse[UserResponse]:
    """Create an Actor: human (password) or ai_agent (passwordless).

    Admin-only.
    """
    user = await create_user(
        db,
        payload.name,
        payload.type,
        payload.role,
        payload.email,
        payload.password,
    )
    return SuccessResponse(
        message="User created", data=UserResponse.model_validate(user)
    )


@router.patch(
    "/admin/users/{user_id}", response_model=SuccessResponse[UserResponse]
)
async def update_user_endpoint(
    user_id: UUID,
    payload: UserUpdateRequest,
    db: DbSessionDep,
    _admin: RequireAdminDep,
) -> SuccessResponse[UserResponse]:
    """Edit name/role/active for an existing Actor. Admin-only."""
    user = await update_user(
        db, user_id, payload.name, payload.role, payload.active
    )
    return SuccessResponse(
        message="User updated", data=UserResponse.model_validate(user)
    )


# --- Labels ----------------------------------------------------------------


@router.get("/labels", response_model=SuccessResponse[list[LabelLite]])
async def list_labels_endpoint(
    db: DbSessionDep, _actor: CurrentActorDep
) -> SuccessResponse[list[LabelLite]]:
    """
    List every label — open to any authenticated user (the List View's
    filters need this), not Admin-restricted.
    """
    labels = await list_labels(db)
    return SuccessResponse(
        data=[LabelLite.model_validate(label) for label in labels]
    )


@router.post(
    "/admin/labels",
    response_model=SuccessResponse[LabelLite],
    status_code=status.HTTP_201_CREATED,
)
async def create_label_endpoint(
    payload: LabelCreateRequest, db: DbSessionDep, _admin: RequireAdminDep
) -> SuccessResponse[LabelLite]:
    """Create a label. Admin-only."""
    label = await create_label(
        db, payload.name, payload.dimension, payload.color
    )
    return SuccessResponse(
        message="Label created", data=LabelLite.model_validate(label)
    )


@router.patch(
    "/admin/labels/{label_id}", response_model=SuccessResponse[LabelLite]
)
async def update_label_endpoint(
    label_id: UUID,
    payload: LabelUpdateRequest,
    db: DbSessionDep,
    _admin: RequireAdminDep,
) -> SuccessResponse[LabelLite]:
    """Edit an existing label. Admin-only."""
    label = await update_label(
        db, label_id, payload.name, payload.dimension, payload.color
    )
    return SuccessResponse(
        message="Label updated", data=LabelLite.model_validate(label)
    )


# --- Workflow config (WIP limits) ------------------------------------------


@router.get(
    "/admin/workflow-config",
    response_model=SuccessResponse[list[WorkflowConfigResponse]],
)
async def list_workflow_config_endpoint(
    db: DbSessionDep, _admin: RequireAdminDep
) -> SuccessResponse[list[WorkflowConfigResponse]]:
    """List every status's WIP limit row. Admin-only."""
    configs = await list_workflow_config(db)
    return SuccessResponse(
        data=[WorkflowConfigResponse.model_validate(c) for c in configs]
    )


@router.patch(
    "/admin/workflow-config/{status_}",
    response_model=SuccessResponse[WorkflowConfigResponse],
)
async def update_workflow_config_endpoint(
    status_: TaskStatus,
    payload: WorkflowConfigUpdateRequest,
    db: DbSessionDep,
    _admin: RequireAdminDep,
) -> SuccessResponse[WorkflowConfigResponse]:
    """Set (or unset, via `null`) a status's WIP limit. Admin-only."""
    config = await update_workflow_config(db, status_, payload.wip_limit)
    return SuccessResponse(
        message="WIP limit updated",
        data=WorkflowConfigResponse.model_validate(config),
    )


# --- Agent tokens ------------------------------------------------------------


@router.get(
    "/admin/agent-tokens",
    response_model=SuccessResponse[list[AgentTokenResponse]],
)
async def list_agent_tokens_endpoint(
    db: DbSessionDep, _admin: RequireAdminDep
) -> SuccessResponse[list[AgentTokenResponse]]:
    """List every agent token's metadata (never the raw secret). Admin-only."""
    tokens = await list_agent_tokens(db)
    return SuccessResponse(
        data=[
            AgentTokenResponse(
                id=token.id,
                actor_id=token.actor_id,
                actor_name=actor_name,
                scope=token.scope,
                active=token.active,
                created_at=token.created_at,
            )
            for token, actor_name in tokens
        ]
    )


@router.post(
    "/admin/agent-tokens",
    response_model=SuccessResponse[AgentTokenCreateResponse],
    status_code=status.HTTP_201_CREATED,
)
async def create_agent_token_endpoint(
    payload: AgentTokenCreateRequest, db: DbSessionDep, _admin: RequireAdminDep
) -> SuccessResponse[AgentTokenCreateResponse]:
    """
    Mint a new token for an existing `ai_agent` Actor. Admin-only.

    The response's `token` field is the raw secret, returned exactly
    once — it is never retrievable again afterward.
    """
    raw_token, token_row = await create_agent_token(
        db, payload.actor_id, payload.scope
    )
    actor = await db.get(Actor, payload.actor_id)
    return SuccessResponse(
        message="Agent token created",
        data=AgentTokenCreateResponse(
            id=token_row.id,
            actor_id=token_row.actor_id,
            actor_name=actor.name if actor else "",
            scope=token_row.scope,
            active=token_row.active,
            created_at=token_row.created_at,
            token=raw_token,
        ),
    )


@router.delete(
    "/admin/agent-tokens/{token_id}",
    response_model=SuccessResponse[AgentTokenResponse],
)
async def revoke_agent_token_endpoint(
    token_id: UUID, db: DbSessionDep, _admin: RequireAdminDep
) -> SuccessResponse[AgentTokenResponse]:
    """
    Revoke exactly one token — never any other token, including other
    tokens belonging to the same agent. Admin-only.
    """
    token = await revoke_agent_token(db, token_id)
    actor = await db.get(Actor, token.actor_id)
    return SuccessResponse(
        message="Agent token revoked",
        data=AgentTokenResponse(
            id=token.id,
            actor_id=token.actor_id,
            actor_name=actor.name if actor else "",
            scope=token.scope,
            active=token.active,
            created_at=token.created_at,
        ),
    )


# --- Notification config (Slack/Teams webhook) -----------------------------


@router.get(
    "/admin/notification-config",
    response_model=SuccessResponse[NotificationConfigResponse],
)
async def get_notification_config_endpoint(
    db: DbSessionDep, _admin: RequireAdminDep
) -> SuccessResponse[NotificationConfigResponse]:
    """Get the current Slack/Teams notification settings. Admin-only."""
    config = await get_notification_config(db)
    return SuccessResponse(
        data=NotificationConfigResponse.model_validate(config)
    )


@router.patch(
    "/admin/notification-config",
    response_model=SuccessResponse[NotificationConfigResponse],
)
async def update_notification_config_endpoint(
    payload: NotificationConfigUpdateRequest,
    db: DbSessionDep,
    _admin: RequireAdminDep,
) -> SuccessResponse[NotificationConfigResponse]:
    """
    Partially update the Slack/Teams notification settings. Admin-only.

    Only fields actually present in the request body are applied.
    """
    config = await update_notification_config(
        db, payload.model_dump(exclude_unset=True)
    )
    return SuccessResponse(
        message="Notification config updated",
        data=NotificationConfigResponse.model_validate(config),
    )
