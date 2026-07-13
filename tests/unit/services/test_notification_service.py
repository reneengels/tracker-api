"""
File: test_notification_service.py
Project: tracker-api
Created: Sunday, 12th July 2026
Author: Rene Engels

Copyright (c) 2025 Factory. All rights reserved.
"""

from collections.abc import AsyncGenerator

import pytest
from sqlalchemy.ext.asyncio import (
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from app.db import Base
from app.models import NotificationConfig, Task
from app.services.notification_service import (
    get_effective_notification_config,
    notify_evaluation_arrived,
    notify_queue_low,
    notify_rework,
)


@pytest.fixture
async def db_session() -> AsyncGenerator[AsyncSession]:
    """Real, isolated SQLAlchemy async session backed by in-memory SQLite."""
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    session_factory = async_sessionmaker(bind=engine, expire_on_commit=False)
    async with session_factory() as session:
        yield session

    await engine.dispose()


class FakeSender:
    """Records every attempted delivery instead of hitting real network."""

    def __init__(self, *, fail: bool = False) -> None:
        """Set up an empty call log; `fail=True` makes `send` raise."""
        self.calls: list[tuple[str, dict]] = []
        self._fail = fail

    async def send(self, url: str, payload: dict) -> None:
        """Record the call, optionally raising to simulate a failure."""
        self.calls.append((url, payload))
        if self._fail:
            raise RuntimeError("simulated delivery failure")


async def _seed_config(
    db: AsyncSession,
    *,
    webhook_url: str | None = "https://hooks.example.com/webhook",
    webhook_enabled: bool = True,
    queue_low_threshold: int | None = None,
    network_egress_enabled: bool = True,
) -> NotificationConfig:
    config = NotificationConfig(
        id=1,
        webhook_url=webhook_url,
        webhook_enabled=webhook_enabled,
        queue_low_threshold=queue_low_threshold,
        network_egress_enabled=network_egress_enabled,
    )
    db.add(config)
    await db.commit()
    return config


def _make_task(**overrides: object) -> Task:
    defaults = {"task_key": "FAC-1", "title": "Escrever specs"}
    defaults.update(overrides)
    return Task(**defaults)


class TestGetEffectiveNotificationConfig:
    """Lenient config lookup used by the notify_* call sites."""

    async def test_degrades_to_safe_defaults_when_row_missing(
        self, db_session: AsyncSession
    ) -> None:
        """No row (e.g. schema-only `create_all()` fixtures) never raises."""
        config = await get_effective_notification_config(db_session)

        assert config.network_egress_enabled is True
        assert config.webhook_enabled is False
        assert config.webhook_url is None
        assert config.queue_low_threshold is None

    async def test_reads_the_real_row_when_present(
        self, db_session: AsyncSession
    ) -> None:
        """When the row exists, its real values are returned as-is."""
        await _seed_config(db_session, webhook_enabled=True)

        config = await get_effective_notification_config(db_session)

        assert config.webhook_enabled is True


class TestNotifyRework:
    """Gating behavior of the Rework-arrival notification."""

    async def test_sends_when_enabled_and_egress_allowed(
        self, db_session: AsyncSession
    ) -> None:
        """Both toggles on and a URL configured: the message goes out."""
        await _seed_config(db_session)
        sender = FakeSender()

        await notify_rework(
            db_session, _make_task(), "não passou no teste", sender
        )

        assert len(sender.calls) == 1
        url, payload = sender.calls[0]
        assert url == "https://hooks.example.com/webhook"
        assert "FAC-1" in payload["text"]
        assert "Rework" in payload["text"]

    async def test_air_gapped_toggle_suppresses_even_when_webhook_enabled(
        self, db_session: AsyncSession
    ) -> None:
        """The hard kill switch wins regardless of the feature toggle/URL."""
        await _seed_config(
            db_session, webhook_enabled=True, network_egress_enabled=False
        )
        sender = FakeSender()

        await notify_rework(db_session, _make_task(), None, sender)

        assert sender.calls == []

    async def test_webhook_disabled_suppresses(
        self, db_session: AsyncSession
    ) -> None:
        """The ordinary feature toggle off means no delivery attempt."""
        await _seed_config(db_session, webhook_enabled=False)
        sender = FakeSender()

        await notify_rework(db_session, _make_task(), None, sender)

        assert sender.calls == []

    async def test_no_url_configured_suppresses(
        self, db_session: AsyncSession
    ) -> None:
        """Enabled but no URL set: nothing to POST to, so nothing sends."""
        await _seed_config(db_session, webhook_enabled=True, webhook_url=None)
        sender = FakeSender()

        await notify_rework(db_session, _make_task(), None, sender)

        assert sender.calls == []

    async def test_delivery_failure_is_swallowed_not_raised(
        self, db_session: AsyncSession
    ) -> None:
        """A raising sender must never propagate back to the caller."""
        await _seed_config(db_session)
        sender = FakeSender(fail=True)

        await notify_rework(
            db_session, _make_task(), None, sender
        )  # must not raise

        assert len(sender.calls) == 1  # the attempt still happened


class TestNotifyQueueLow:
    """The queue-low notification's message content."""

    async def test_sends_with_count_and_threshold_in_message(
        self, db_session: AsyncSession
    ) -> None:
        """The message names both the current count and the threshold."""
        await _seed_config(db_session)
        sender = FakeSender()

        await notify_queue_low(db_session, 2, 5, sender)

        assert len(sender.calls) == 1
        assert "2/5" in sender.calls[0][1]["text"]


class TestNotifyEvaluationArrived:
    """The evaluation-arrived notification's message content."""

    async def test_sends_with_stage_in_message(
        self, db_session: AsyncSession
    ) -> None:
        """The message names both the task and the stage it arrived at."""
        await _seed_config(db_session)
        sender = FakeSender()

        await notify_evaluation_arrived(
            db_session, _make_task(), "Triagem", sender
        )

        assert len(sender.calls) == 1
        assert "Triagem" in sender.calls[0][1]["text"]
        assert "FAC-1" in sender.calls[0][1]["text"]
