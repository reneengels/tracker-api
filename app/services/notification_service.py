"""
File: notification_service.py
Project: tracker-api
Created: Sunday, 12th July 2026
Author: Rene Engels

Copyright (c) 2025 Factory. All rights reserved.
"""

from typing import Protocol

import httpx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.logger import get_logger
from app.models import NotificationConfig, Task

logger = get_logger(__name__)

# Safe, non-persisted fallback matching the migration's own seed defaults
# (webhook disabled, no queue threshold, egress allowed) — used only when
# the singleton row genuinely doesn't exist yet (e.g. a test fixture that
# builds schema via `Base.metadata.create_all()`, which — correctly —
# doesn't run data migrations, or a deployment mid-migration). Degrading
# to "notifications off" here is deliberate: this internal lookup must
# never raise and break the domain operation it's gating, unlike the
# Admin-facing `notification_config_service.get_notification_config`,
# which SHOULD raise if the row is unexpectedly missing in a real
# deployment — that's a real problem worth surfacing, not silently
# masking.
_SAFE_DEFAULT_CONFIG = NotificationConfig(
    id=1,
    webhook_url=None,
    webhook_enabled=False,
    queue_low_threshold=None,
    network_egress_enabled=True,
)


async def get_effective_notification_config(
    db: AsyncSession,
) -> NotificationConfig:
    """
    Lenient config lookup for notification-gating decisions — never
    raises, degrades to safe defaults if the singleton row is missing.

    Used by this module's own `_send_notification` and by
    `TransitionService`'s queue-low crossing check, wherever the
    consequence of a missing row must be "notifications off", not an
    unhandled exception breaking the caller's actual domain operation.
    """
    result = await db.execute(
        select(NotificationConfig).where(NotificationConfig.id == 1)
    )
    return result.scalar_one_or_none() or _SAFE_DEFAULT_CONFIG


class NotificationSender(Protocol):
    """
    Delivery boundary for outbound Slack/Teams notifications (ticket 13).

    Mirrors the `EventBus` dependency-injection pattern from ticket 06:
    a real `HttpNotificationSender` for production, swappable for a
    stub/mock in tests so the actual call sites in `TransitionService`/
    `task_service` are exercised directly without ever touching real
    network.
    """

    async def send(self, url: str, payload: dict) -> None:
        """POST `payload` as JSON to `url`. Raise on failure — the
        caller (`_send_notification`) is responsible for swallowing
        errors; this method stays a simple, honest HTTP call."""
        ...


class HttpNotificationSender:
    """Real sender — a plain JSON POST via `httpx`."""

    async def send(self, url: str, payload: dict) -> None:
        """
        POST `payload` to `url`, raising on any non-2xx response or
        network error — resilience (never let this break the caller)
        is `_send_notification`'s job, not this class's.
        """
        async with httpx.AsyncClient(timeout=5.0) as client:
            response = await client.post(url, json=payload)
            response.raise_for_status()


_DEFAULT_SENDER = HttpNotificationSender()


async def _send_notification(
    db: AsyncSession, message: str, sender: NotificationSender = _DEFAULT_SENDER
) -> None:
    """
    Deliver `message` to the configured webhook, if and only if both
    toggles allow it.

    Two independent checks, deliberately not collapsed into one:
    `network_egress_enabled` is a hard, air-gapped-deployment kill
    switch checked FIRST — when false, no outbound call is EVER
    attempted, full stop, regardless of `webhook_enabled` or whether a
    URL is configured. Only once that passes does the ordinary
    `webhook_enabled` + `webhook_url`-present feature check apply.

    A delivery failure (network error, timeout, non-2xx) is logged and
    swallowed — notifications are a fire-and-forget side effect and
    must never block or fail the caller's actual domain operation (task
    creation, a status transition).

    Args:
        db: Request-scoped async database session (to read current
            settings — they can change at any time via the Admin
            screen, so this is never cached).
        message: Plain-text PT-BR message body.
        sender: Delivery mechanism; defaults to a real HTTP POST,
            swappable in tests.
    """
    config = await get_effective_notification_config(db)
    if not config.network_egress_enabled:
        return
    if not config.webhook_enabled or not config.webhook_url:
        return

    try:
        await sender.send(config.webhook_url, {"text": message})
    except Exception:
        logger.warning(
            "Failed to deliver Slack/Teams notification", exc_info=True
        )


async def notify_rework(
    db: AsyncSession,
    task: Task,
    reason: str | None,
    sender: NotificationSender = _DEFAULT_SENDER,
) -> None:
    """
    Notify that a task just bounced to Rework (ticket 03's automation —
    this is the actual delivery, previously only verifiable via stub).

    Args:
        db: Request-scoped async database session.
        task: The task that entered Rework.
        reason: The optional reason given on the transition, if any.
        sender: Delivery mechanism; defaults to a real HTTP POST.
    """
    suffix = f": {reason}" if reason else ""
    message = f"⚠️ {task.task_key} ({task.title}) caiu em Rework{suffix}"
    await _send_notification(db, message, sender)


async def notify_queue_low(
    db: AsyncSession,
    current_count: int,
    threshold: int,
    sender: NotificationSender = _DEFAULT_SENDER,
) -> None:
    """
    Notify that the Fila count just crossed below its configured
    threshold — a signal to schedule a backlog-refill meeting.

    Args:
        db: Request-scoped async database session.
        current_count: The Fila count after the departure that
            triggered this check.
        threshold: The configured `queue_low_threshold` that was
            crossed.
        sender: Delivery mechanism; defaults to a real HTTP POST.
    """
    message = (
        f"📉 Fila abaixo do limite configurado: {current_count}/{threshold}"
    )
    await _send_notification(db, message, sender)


async def notify_evaluation_arrived(
    db: AsyncSession,
    task: Task,
    stage: str,
    sender: NotificationSender = _DEFAULT_SENDER,
) -> None:
    """
    Notify that a task just arrived somewhere needing human evaluation
    (Triagem, Review Humano, or QA).

    Args:
        db: Request-scoped async database session.
        task: The task that arrived.
        stage: A PT-BR label for where it landed, e.g. "Triagem",
            "Review Humano", "QA".
        sender: Delivery mechanism; defaults to a real HTTP POST.
    """
    message = (
        f"🔔 {task.task_key} ({task.title}) chegou em {stage} para avaliação"
    )
    await _send_notification(db, message, sender)
