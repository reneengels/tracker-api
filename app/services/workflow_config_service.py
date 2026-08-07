"""
File: workflow_config_service.py
Project: tracker-api
Created: Sunday, 12th July 2026
Author: Rene Engels

Copyright (c) 2025 Factory. All rights reserved.
"""

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import NotFoundException
from app.models import TaskStatus, WorkflowConfig


async def list_workflow_config(db: AsyncSession) -> list[WorkflowConfig]:
    """
    List every status's WIP limit row (Admin-only at the router layer).

    All 10 rows already exist, seeded `wip_limit=NULL` by ticket 03's
    migration — this never returns a partial set.

    Args:
        db: Request-scoped async database session.

    Returns:
        list[WorkflowConfig]: All 10 rows.
    """
    result = await db.execute(
        select(WorkflowConfig).order_by(WorkflowConfig.status)
    )
    return list(result.scalars().all())


async def update_workflow_config(
    db: AsyncSession, status_: TaskStatus, wip_limit: int | None
) -> WorkflowConfig:
    """
    Set (or unset, via `None`) a status's WIP limit (Admin-only at the
    router layer).

    `None` matches ticket 03's "no limit configured = never gates"
    semantics — it doesn't delete the row, every status always has one.

    Args:
        db: Request-scoped async database session.
        status_: Which status's row to update.
        wip_limit: The new limit, or `None` to unset it.

    Returns:
        WorkflowConfig: The updated row.

    Raises:
        NotFoundException: If somehow no row exists for `status_` (should
            never happen — all 10 are seeded by migration).
    """
    result = await db.execute(
        select(WorkflowConfig).where(WorkflowConfig.status == status_)
    )
    config = result.scalar_one_or_none()
    if config is None:
        raise NotFoundException(f"No workflow_config row for {status_!s}")

    config.wip_limit = wip_limit
    await db.commit()
    await db.refresh(config)
    return config
