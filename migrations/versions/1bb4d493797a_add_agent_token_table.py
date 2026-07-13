"""add agent_token table

Revision ID: 1bb4d493797a
Revises: 7ab21f4d9c3e
Create Date: 2026-07-13 10:00:45.274147

"""

from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision: str = "1bb4d493797a"
down_revision: str | Sequence[str] | None = "7ab21f4d9c3e"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table(
        "agent_token",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("actor_id", sa.Uuid(), nullable=False),
        sa.Column("token_hash", sa.String(), nullable=False),
        sa.Column("scope", sa.JSON(), nullable=False),
        sa.Column(
            "active", sa.Boolean(), nullable=False, server_default=sa.true()
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.ForeignKeyConstraint(["actor_id"], ["actor.id"]),
        sa.UniqueConstraint("token_hash"),
    )
    op.create_index("ix_agent_token_actor_id", "agent_token", ["actor_id"])
    op.create_index("ix_agent_token_token_hash", "agent_token", ["token_hash"])


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_index("ix_agent_token_token_hash", table_name="agent_token")
    op.drop_index("ix_agent_token_actor_id", table_name="agent_token")
    op.drop_table("agent_token")
