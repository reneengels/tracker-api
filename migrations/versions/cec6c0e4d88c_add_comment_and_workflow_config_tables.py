"""add comment and workflow_config tables

Revision ID: cec6c0e4d88c
Revises: f3a71c9e2b48
Create Date: 2026-07-12 20:07:56.574423

"""

from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "cec6c0e4d88c"
down_revision: str | Sequence[str] | None = "f3a71c9e2b48"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

task_status_enum = postgresql.ENUM(
    "TRIAGEM",
    "BACKLOG",
    "FILA",
    "REWORK",
    "EM_PROGRESSO",
    "REVIEW_AGENTICO",
    "REVIEW_HUMANO",
    "QA",
    "PRONTO",
    "REJEITADO_CANCELADO",
    name="task_status",
    create_type=False,
)

ALL_STATUSES = (
    "TRIAGEM",
    "BACKLOG",
    "FILA",
    "REWORK",
    "EM_PROGRESSO",
    "REVIEW_AGENTICO",
    "REVIEW_HUMANO",
    "QA",
    "PRONTO",
    "REJEITADO_CANCELADO",
)


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table(
        "comment",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("task_id", sa.Uuid(), nullable=False),
        sa.Column("author_id", sa.Uuid(), nullable=False),
        sa.Column("body", sa.Text(), nullable=False),
        sa.Column("transition_id", sa.Uuid(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.ForeignKeyConstraint(["task_id"], ["task.id"]),
        sa.ForeignKeyConstraint(["author_id"], ["actor.id"]),
        sa.ForeignKeyConstraint(["transition_id"], ["status_transition.id"]),
    )
    op.create_index("ix_comment_task_id", "comment", ["task_id"])

    op.create_table(
        "workflow_config",
        sa.Column("status", task_status_enum, nullable=False),
        sa.Column("wip_limit", sa.Integer(), nullable=True),
        sa.PrimaryKeyConstraint("status"),
    )

    # Seed one row per status, all unconfigured (wip_limit=NULL — never
    # gates anything until an Admin sets a real value in ticket 12).
    workflow_config_table = sa.table(
        "workflow_config",
        sa.column("status", task_status_enum),
        sa.column("wip_limit", sa.Integer()),
    )
    op.bulk_insert(
        workflow_config_table,
        [{"status": status, "wip_limit": None} for status in ALL_STATUSES],
    )


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_table("workflow_config")
    op.drop_index("ix_comment_task_id", table_name="comment")
    op.drop_table("comment")
