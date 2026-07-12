"""add task_actor table

Revision ID: af7c6305d5ba
Revises: cec6c0e4d88c
Create Date: 2026-07-12 20:24:18.062107

"""

from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision: str = "af7c6305d5ba"
down_revision: str | Sequence[str] | None = "cec6c0e4d88c"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table(
        "task_actor",
        sa.Column("task_id", sa.Uuid(), nullable=False),
        sa.Column("actor_id", sa.Uuid(), nullable=False),
        sa.Column(
            "added_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("task_id", "actor_id"),
        sa.ForeignKeyConstraint(["task_id"], ["task.id"]),
        sa.ForeignKeyConstraint(["actor_id"], ["actor.id"]),
    )


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_table("task_actor")
