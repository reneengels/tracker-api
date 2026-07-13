"""
File: user_service.py
Project: tracker-api
Created: Sunday, 12th July 2026
Author: Rene Engels

Copyright (c) 2025 Factory. All rights reserved.
"""

import uuid

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import NotFoundException
from app.core.security import hash_password
from app.models import Actor, ActorRole, ActorType


async def list_users(db: AsyncSession) -> list[Actor]:
    """
    List every Actor (human and ai_agent) for the Admin users screen.

    Args:
        db: Request-scoped async database session.

    Returns:
        list[Actor]: All actors, ordered by name.
    """
    result = await db.execute(select(Actor).order_by(Actor.name))
    return list(result.scalars().all())


async def create_user(
    db: AsyncSession,
    name: str,
    type_: ActorType,
    role: ActorRole,
    email: str | None,
    password: str | None,
) -> Actor:
    """
    Create an Actor — human (with a login password) or ai_agent (passwordless,
    authenticates later via a per-agent token minted separately).

    Args:
        db: Request-scoped async database session.
        name: Display name.
        type_: `human` or `ai_agent`.
        role: `PO`/`Dev`/`QA`/`Admin`/`AI_Agent`.
        email: Login email — only meaningful for `type_=human`.
        password: Plaintext login password — only meaningful for
            `type_=human`; hashed before storage, never persisted raw.

    Returns:
        Actor: The newly created, persisted actor.
    """
    actor = Actor(
        name=name,
        type=type_,
        role=role,
        email=email if type_ == ActorType.HUMAN else None,
        password_hash=(
            hash_password(password)
            if type_ == ActorType.HUMAN and password
            else None
        ),
    )
    db.add(actor)
    await db.commit()
    await db.refresh(actor)
    return actor


async def update_user(
    db: AsyncSession,
    actor_id: uuid.UUID,
    name: str | None,
    role: ActorRole | None,
    active: bool | None,
) -> Actor:
    """
    Apply a partial edit to an existing Actor — name/role/active only.

    Args:
        db: Request-scoped async database session.
        actor_id: The actor being edited.
        name: New display name, if provided.
        role: New role, if provided.
        active: New active flag, if provided.

    Returns:
        Actor: The updated actor.

    Raises:
        NotFoundException: If no actor with `actor_id` exists.
    """
    result = await db.execute(select(Actor).where(Actor.id == actor_id))
    actor = result.scalar_one_or_none()
    if actor is None:
        raise NotFoundException(f"User {actor_id!s} not found")

    if name is not None:
        actor.name = name
    if role is not None:
        actor.role = role
    if active is not None:
        actor.active = active

    await db.commit()
    await db.refresh(actor)
    return actor
