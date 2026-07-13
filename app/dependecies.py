"""
File: dependecies.py
Project: tracker-api
Created: Sunday, 12th July 2026
Author: Rene Engels

Copyright (c) 2025 Factory. All rights reserved.
"""

from typing import Annotated
import uuid

from fastapi import Depends, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select

from app.core import ForbiddenException, UnauthorizedException
from app.core.security import InvalidTokenError, TokenType, decode_token
from app.db import DbSessionDep
from app.models import Actor, ActorRole
from app.services.event_bus import EventBus
from app.services.notification_service import (
    HttpNotificationSender,
    NotificationSender,
)

_bearer_scheme = HTTPBearer(auto_error=False)


async def get_current_actor(
    db: DbSessionDep,
    credentials: Annotated[
        HTTPAuthorizationCredentials | None, Depends(_bearer_scheme)
    ] = None,
) -> Actor:
    """
    Resolve and validate the actor behind the request's session JWT.

    This is the service-layer session-validation gate referenced by ticket
    01 (RBAC itself — restricting *which* roles may call *which*
    endpoints — is out of scope until ticket 12; this dependency only
    proves "is there a valid, active session").

    Args:
        db: Request-scoped async database session.
        credentials: Bearer token extracted from the `Authorization` header,
            if present.

    Returns:
        Actor: The authenticated, active actor.

    Raises:
        UnauthorizedException: If the header is missing, the token is
            invalid/expired/not an access token, or the actor no longer
            exists or is inactive.
    """
    if credentials is None:
        raise UnauthorizedException("Missing bearer token")

    try:
        payload = decode_token(credentials.credentials, TokenType.ACCESS)
        actor_id = uuid.UUID(payload["sub"])
    except (InvalidTokenError, ValueError) as exc:
        raise UnauthorizedException(str(exc)) from exc

    result = await db.execute(select(Actor).where(Actor.id == actor_id))
    actor = result.scalar_one_or_none()

    if actor is None or not actor.active:
        raise UnauthorizedException("Actor no longer active")

    return actor


CurrentActorDep = Annotated[Actor, Depends(get_current_actor)]


def require_admin(actor: CurrentActorDep) -> Actor:
    """
    Enforce Admin-only access (ticket 12's RBAC coarse restriction).

    The first ticket to restrict *which* roles may call *which*
    endpoints — everything before this only validated that a session
    exists, not what its role permits. Field edits and status
    transitions remain open to any authenticated human role; only the
    admin surfaces (users, labels, WIP limits, agent tokens) gate on
    this.

    Args:
        actor: The already session-validated actor (`CurrentActorDep`).

    Returns:
        Actor: The same actor, now proven to hold the Admin role.

    Raises:
        ForbiddenException: If the actor's role isn't `Admin`.
    """
    if actor.role != ActorRole.ADMIN:
        raise ForbiddenException("Admin role required")
    return actor


RequireAdminDep = Annotated[Actor, Depends(require_admin)]


def get_event_bus(request: Request) -> EventBus:
    """
    Resolve the app-wide event bus for real-time fan-out (ticket 06).

    Set once in `app.main`'s lifespan (a `PostgresEventBus`, or an
    `InMemoryEventBus` fallback if Postgres isn't reachable at startup)
    and overridden in tests via `app.dependency_overrides`.

    Args:
        request: The current request, used only to reach `app.state`.

    Returns:
        EventBus: The app-wide event bus instance.
    """
    return request.app.state.event_bus


EventBusDep = Annotated[EventBus, Depends(get_event_bus)]


def get_notification_sender() -> NotificationSender:
    """
    Resolve the Slack/Teams notification sender (ticket 13).

    A real `HttpNotificationSender` is fully stateless (each call opens
    its own `httpx.AsyncClient`), so — unlike `EventBusDep` — this
    doesn't need `app.state`; it's overridden directly in tests via
    `app.dependency_overrides`, mirroring the same pattern.

    Returns:
        NotificationSender: A real HTTP-based sender.
    """
    return HttpNotificationSender()


NotificationSenderDep = Annotated[
    NotificationSender, Depends(get_notification_sender)
]
