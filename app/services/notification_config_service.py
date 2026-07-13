"""
File: notification_config_service.py
Project: tracker-api
Created: Sunday, 12th July 2026
Author: Rene Engels

Copyright (c) 2025 Factory. All rights reserved.
"""

from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import NotificationConfig

_SINGLETON_ID = 1


async def get_notification_config(db: AsyncSession) -> NotificationConfig:
    """
    Fetch the singleton notification settings row (Admin-only at the
    router layer; also read internally by `notification_service`).

    The row always exists — seeded by migration `11f8857895da`.

    Args:
        db: Request-scoped async database session.

    Returns:
        NotificationConfig: The single settings row (`id=1`).
    """
    result = await db.execute(
        select(NotificationConfig).where(NotificationConfig.id == _SINGLETON_ID)
    )
    return result.scalar_one()


async def update_notification_config(
    db: AsyncSession, fields: dict[str, Any]
) -> NotificationConfig:
    """
    Partially update the singleton settings row (Admin-only at the
    router layer).

    Takes a plain dict of column name -> new value for any subset of
    the editable fields (mirrors `task_service.update_task_fields`'s
    pattern) rather than individual `| None` parameters: `webhook_url`
    and `queue_low_threshold` are themselves legitimately nullable
    (an Admin can deliberately clear either), so `None`-as-sentinel-for
    -"leave unchanged" would be ambiguous. The router builds this dict
    via the request model's `model_dump(exclude_unset=True)`, so a key
    is only present here when the caller actually sent it — including
    when they explicitly sent `null`.

    Args:
        db: Request-scoped async database session.
        fields: Column name -> new value, for any subset of
            `webhook_url`, `webhook_enabled`, `queue_low_threshold`,
            `network_egress_enabled`.

    Returns:
        NotificationConfig: The updated row.
    """
    config = await get_notification_config(db)
    for name, value in fields.items():
        setattr(config, name, value)

    await db.commit()
    await db.refresh(config)
    return config
