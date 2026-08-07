"""add actor table

Revision ID: d0186a19f527
Revises: 16f04cdca985
Create Date: 2026-07-12 18:15:00.000000

"""

from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "d0186a19f527"
down_revision: str | Sequence[str] | None = "16f04cdca985"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

actor_type_enum = postgresql.ENUM(
    "human", "ai_agent", name="actor_type", create_type=False
)
actor_role_enum = postgresql.ENUM(
    "PO", "Dev", "QA", "Admin", "AI_Agent", name="actor_role", create_type=False
)


def upgrade() -> None:
    """Upgrade schema."""
    actor_type_enum.create(op.get_bind(), checkfirst=True)
    actor_role_enum.create(op.get_bind(), checkfirst=True)

    op.create_table(
        "actor",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("type", actor_type_enum, nullable=False),
        sa.Column("name", sa.String(), nullable=False),
        sa.Column("email", sa.String(), nullable=True),
        sa.Column("role", actor_role_enum, nullable=False),
        sa.Column("active", sa.Boolean(), nullable=False),
        sa.Column("password_hash", sa.String(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("email"),
    )


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_table("actor")
    actor_role_enum.drop(op.get_bind(), checkfirst=True)
    actor_type_enum.drop(op.get_bind(), checkfirst=True)
