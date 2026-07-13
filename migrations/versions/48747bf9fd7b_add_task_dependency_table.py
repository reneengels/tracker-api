"""add task_dependency table

Revision ID: 48747bf9fd7b
Revises: af7c6305d5ba
Create Date: 2026-07-12 21:10:00.000000

"""

from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision: str = "48747bf9fd7b"
down_revision: str | Sequence[str] | None = "af7c6305d5ba"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table(
        "task_dependency",
        sa.Column("task_id", sa.Uuid(), nullable=False),
        sa.Column("depends_on_task_id", sa.Uuid(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("task_id", "depends_on_task_id"),
        sa.ForeignKeyConstraint(["task_id"], ["task.id"]),
        sa.ForeignKeyConstraint(["depends_on_task_id"], ["task.id"]),
        sa.CheckConstraint(
            "task_id <> depends_on_task_id",
            name="ck_task_dependency_no_self_reference",
        ),
    )


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_table("task_dependency")
