"""
File: notification_config.py
Project: tracker-api
Created: Sunday, 12th July 2026
Author: Rene Engels

Copyright (c) 2025 Factory. All rights reserved.
"""

from sqlalchemy import Boolean, Integer, String
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base


class NotificationConfig(Base):
    """
    Singleton row (fixed `id=1`, seeded by migration) holding the
    Slack/Teams webhook settings (ticket 13).

    Two independent toggles, deliberately not collapsed into one:
    `webhook_enabled` is an ordinary product feature flag (does the team
    want these notifications), while `network_egress_enabled` is a hard
    kill switch for air-gapped deployments — when false, no outbound
    call is ever attempted regardless of `webhook_enabled`'s value or
    whether a URL is configured (docs/04-arquitetura-tecnica.md: the
    webhook is described as the system's ONLY external network egress).
    """

    __tablename__ = "notification_config"

    id: Mapped[int] = mapped_column(primary_key=True, default=1)
    webhook_url: Mapped[str | None] = mapped_column(String, nullable=True)
    webhook_enabled: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False
    )
    queue_low_threshold: Mapped[int | None] = mapped_column(
        Integer, nullable=True
    )
    network_egress_enabled: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True
    )
