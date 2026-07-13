"""add notification_config table

Revision ID: 11f8857895da
Revises: 9e2c4a7f1d3b
Create Date: 2026-07-13 14:56:43.129485

"""

from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision: str = "11f8857895da"
down_revision: str | Sequence[str] | None = "9e2c4a7f1d3b"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table(
        "notification_config",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("webhook_url", sa.String(), nullable=True),
        sa.Column(
            "webhook_enabled",
            sa.Boolean(),
            nullable=False,
            server_default=sa.false(),
        ),
        sa.Column("queue_low_threshold", sa.Integer(), nullable=True),
        sa.Column(
            "network_egress_enabled",
            sa.Boolean(),
            nullable=False,
            server_default=sa.true(),
        ),
        sa.PrimaryKeyConstraint("id"),
    )

    # Seed the single settings row (id=1). Defaults: webhook disabled, no
    # queue threshold, network egress allowed — nothing actually fires
    # until an Admin both sets a URL AND enables the webhook, so there's
    # no accidental notification spam out of the box.
    notification_config_table = sa.table(
        "notification_config",
        sa.column("id", sa.Integer()),
        sa.column("webhook_url", sa.String()),
        sa.column("webhook_enabled", sa.Boolean()),
        sa.column("queue_low_threshold", sa.Integer()),
        sa.column("network_egress_enabled", sa.Boolean()),
    )
    op.bulk_insert(
        notification_config_table,
        [
            {
                "id": 1,
                "webhook_url": None,
                "webhook_enabled": False,
                "queue_low_threshold": None,
                "network_egress_enabled": True,
            }
        ],
    )


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_table("notification_config")
