"""
File: auth_service.py
Project: tracker-api
Created: Sunday, 12th July 2026
Author: Rene Engels

Copyright (c) 2025 Factory. All rights reserved.
"""

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.security import (
    create_access_token,
    create_refresh_token,
    verify_password,
)
from app.models import Actor, ActorType


async def authenticate_actor(
    db: AsyncSession, email: str, password: str
) -> Actor | None:
    """
    Verify human login credentials against the ACTOR table.

    Args:
        db: Request-scoped async database session.
        email: Email supplied at login.
        password: Plaintext password supplied at login.

    Returns:
        Actor | None: The matching, active, human actor if the credentials
            are valid; None otherwise (unknown email, wrong password,
            inactive actor, or an AI-agent/passwordless actor).
    """
    result = await db.execute(select(Actor).where(Actor.email == email))
    actor = result.scalar_one_or_none()

    if (
        actor is None
        or not actor.active
        or actor.type != ActorType.HUMAN
        or actor.password_hash is None
    ):
        return None

    if not verify_password(password, actor.password_hash):
        return None

    return actor


def issue_tokens(actor: Actor) -> tuple[str, str]:
    """
    Issue a fresh access/refresh token pair for an authenticated actor.

    Args:
        actor: The authenticated actor.

    Returns:
        tuple[str, str]: `(access_token, refresh_token)`.
    """
    subject = str(actor.id)
    role = actor.role.value
    return create_access_token(subject, role), create_refresh_token(
        subject, role
    )
