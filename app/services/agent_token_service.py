"""
File: agent_token_service.py
Project: tracker-api
Created: Sunday, 12th July 2026
Author: Rene Engels

Copyright (c) 2025 Factory. All rights reserved.
"""

import uuid

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import NotFoundException
from app.core.security import generate_agent_token, hash_agent_token
from app.models import Actor, ActorType, AgentToken


async def create_agent_token(
    db: AsyncSession, actor_id: uuid.UUID, scope: list[str]
) -> tuple[str, AgentToken]:
    """
    Mint a new opaque service token for an agent.

    Originally a plain internal helper (ticket 07, for tests/local setup)
    returning just the raw token; ticket 12 exposes it via an Admin-only
    endpoint that also needs the created row's id/created_at, and now
    validates that `actor_id` actually refers to an existing `ai_agent`
    Actor.

    Args:
        db: Request-scoped async database session.
        actor_id: The `Actor` (`type=ai_agent`) this token authenticates.
        scope: Permitted MCP tool names, e.g. `["list_backlog",
            "claim_task", "get_task_detail"]`.

    Returns:
        tuple[str, AgentToken]: The raw plaintext token — shown once;
        only its hash is persisted, so this is the caller's only chance
        to see it — paired with the persisted `AgentToken` row.

    Raises:
        NotFoundException: If `actor_id` doesn't exist or isn't an
            `ai_agent` actor.
    """
    actor = await db.get(Actor, actor_id)
    if actor is None or actor.type != ActorType.AI_AGENT:
        raise NotFoundException(f"AI agent actor {actor_id!s} not found")

    raw_token = generate_agent_token()
    token = AgentToken(
        actor_id=actor_id,
        token_hash=hash_agent_token(raw_token),
        scope=scope,
    )
    db.add(token)
    await db.commit()
    await db.refresh(token)
    return raw_token, token


async def resolve_agent_token(
    db: AsyncSession, raw_token: str
) -> AgentToken | None:
    """
    Look up an `AgentToken` by its presented plaintext value.

    Args:
        db: Request-scoped async database session.
        raw_token: The plaintext token presented by the connecting agent.

    Returns:
        AgentToken | None: The matching, active token row, or `None` if
        the token doesn't exist, is revoked, or its owning actor is
        inactive.
    """
    result = await db.execute(
        select(AgentToken).where(
            AgentToken.token_hash == hash_agent_token(raw_token),
            AgentToken.active.is_(True),
        )
    )
    return result.scalar_one_or_none()


async def list_agent_tokens(db: AsyncSession) -> list[tuple[AgentToken, str]]:
    """
    List every agent token with its owning actor's name (Admin-only at
    the router layer) — never the raw token or its hash.

    Args:
        db: Request-scoped async database session.

    Returns:
        list[tuple[AgentToken, str]]: Each token paired with its actor's
        display name.
    """
    result = await db.execute(
        select(AgentToken, Actor.name)
        .join(Actor, Actor.id == AgentToken.actor_id)
        .order_by(AgentToken.created_at)
    )
    return [(token, actor_name) for token, actor_name in result.all()]


async def revoke_agent_token(
    db: AsyncSession, token_id: uuid.UUID
) -> AgentToken:
    """
    Revoke (deactivate) exactly one token — never any other token,
    including other tokens belonging to the same agent (Admin-only at
    the router layer).

    Args:
        db: Request-scoped async database session.
        token_id: The specific token row to revoke.

    Returns:
        AgentToken: The now-inactive token.

    Raises:
        NotFoundException: If no token with `token_id` exists.
    """
    result = await db.execute(
        select(AgentToken).where(AgentToken.id == token_id)
    )
    token = result.scalar_one_or_none()
    if token is None:
        raise NotFoundException(f"Agent token {token_id!s} not found")

    token.active = False
    await db.commit()
    await db.refresh(token)
    return token
