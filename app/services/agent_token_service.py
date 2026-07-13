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

from app.core.security import generate_agent_token, hash_agent_token
from app.models import AgentToken


async def create_agent_token(
    db: AsyncSession, actor_id: uuid.UUID, scope: list[str]
) -> str:
    """
    Mint a new opaque service token for an agent.

    A plain internal helper, not a public HTTP endpoint — full admin
    create/revoke UI is ticket 12's job. Used here to seed tokens for
    tests and local/manual setup.

    Args:
        db: Request-scoped async database session.
        actor_id: The `Actor` (`type=ai_agent`) this token authenticates.
        scope: Permitted MCP tool names, e.g. `["list_backlog",
            "claim_task", "get_task_detail"]`.

    Returns:
        str: The raw plaintext token — shown once; only its hash is
        persisted, so this is the caller's only chance to see it.
    """
    raw_token = generate_agent_token()
    db.add(
        AgentToken(
            actor_id=actor_id,
            token_hash=hash_agent_token(raw_token),
            scope=scope,
        )
    )
    await db.commit()
    return raw_token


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
