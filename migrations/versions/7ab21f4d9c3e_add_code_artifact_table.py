"""add code_artifact table

Revision ID: 7ab21f4d9c3e
Revises: 48747bf9fd7b
Create Date: 2026-07-13 00:40:00.000000

"""

from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision: str = "7ab21f4d9c3e"
down_revision: str | Sequence[str] | None = "48747bf9fd7b"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table(
        "code_artifact",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("task_id", sa.Uuid(), nullable=False),
        sa.Column(
            "kind",
            sa.Enum("PR", "BRANCH", "COMMIT", name="code_artifact_kind"),
            nullable=False,
        ),
        sa.Column("url", sa.String(), nullable=False),
        sa.Column("label", sa.String(), nullable=False),
        sa.Column("created_by_id", sa.Uuid(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.ForeignKeyConstraint(["task_id"], ["task.id"]),
        sa.ForeignKeyConstraint(["created_by_id"], ["actor.id"]),
    )
    op.create_index(
        op.f("ix_code_artifact_task_id"),
        "code_artifact",
        ["task_id"],
        unique=False,
    )


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_index(op.f("ix_code_artifact_task_id"), table_name="code_artifact")
    op.drop_table("code_artifact")
    sa.Enum(name="code_artifact_kind").drop(op.get_bind(), checkfirst=False)
