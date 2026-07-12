"""
File: dependecies.py
Project: tracker-api
Created: Sunday, 12th July 2026
Author: Rene Engels

Copyright (c) 2025 Factory. All rights reserved.
"""

from typing import Annotated
import uuid

from fastapi import Depends
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select

from app.core import UnauthorizedException
from app.core.security import InvalidTokenError, TokenType, decode_token
from app.db import DbSessionDep
from app.models import Actor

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
