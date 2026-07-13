"""add task and status_transition tables

Revision ID: f3a71c9e2b48
Revises: d0186a19f527
Create Date: 2026-07-12 22:00:00.000000

"""

from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "f3a71c9e2b48"
down_revision: str | Sequence[str] | None = "d0186a19f527"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TASK_KEY_SEQUENCE = "task_key_seq"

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
task_priority_enum = postgresql.ENUM(
    "URGENT", "HIGH", "NORMAL", "LOW", name="task_priority", create_type=False
)
task_type_enum = postgresql.ENUM(
    "FEATURE",
    "AJUSTE",
    "SUGESTAO",
    "REWORK",
    name="task_type",
    create_type=False,
)
task_estimate_unit_enum = postgresql.ENUM(
    "POINTS", name="task_estimate_unit", create_type=False
)
task_demand_source_enum = postgresql.ENUM(
    "PO",
    "BOT",
    "CANAL",
    "AGENTE_PO",
    name="task_demand_source",
    create_type=False,
)
task_rework_origin_stage_enum = postgresql.ENUM(
    "REVIEW_HUMANO",
    "QA",
    name="task_rework_origin_stage",
    create_type=False,
)


def upgrade() -> None:
    """Upgrade schema."""
    bind = op.get_bind()
    task_status_enum.create(bind, checkfirst=True)
    task_priority_enum.create(bind, checkfirst=True)
    task_type_enum.create(bind, checkfirst=True)
    task_estimate_unit_enum.create(bind, checkfirst=True)
    task_demand_source_enum.create(bind, checkfirst=True)
    task_rework_origin_stage_enum.create(bind, checkfirst=True)

    op.execute(f"CREATE SEQUENCE {TASK_KEY_SEQUENCE}")

    op.create_table(
        "task",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("task_key", sa.String(), nullable=False),
        sa.Column("title", sa.String(), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("status", task_status_enum, nullable=False),
        sa.Column("priority", task_priority_enum, nullable=False),
        sa.Column("due_date", sa.Date(), nullable=True),
        sa.Column("estimate_value", sa.Numeric(), nullable=True),
        sa.Column("estimate_unit", task_estimate_unit_enum, nullable=True),
        sa.Column("type", task_type_enum, nullable=False),
        sa.Column(
            "rework_origin_stage", task_rework_origin_stage_enum, nullable=True
        ),
        sa.Column("last_return_reason", sa.Text(), nullable=True),
        sa.Column("return_count", sa.Integer(), nullable=False),
        sa.Column("tags", sa.JSON(), nullable=True),
        sa.Column("demand_source", task_demand_source_enum, nullable=False),
        sa.Column("parent_task_id", sa.Uuid(), nullable=True),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("task_key"),
        sa.ForeignKeyConstraint(["parent_task_id"], ["task.id"]),
    )
    op.create_index("ix_task_task_key", "task", ["task_key"])

    op.create_table(
        "status_transition",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("task_id", sa.Uuid(), nullable=False),
        sa.Column("from_status", task_status_enum, nullable=False),
        sa.Column("to_status", task_status_enum, nullable=False),
        sa.Column("actor_id", sa.Uuid(), nullable=False),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.ForeignKeyConstraint(["task_id"], ["task.id"]),
        sa.ForeignKeyConstraint(["actor_id"], ["actor.id"]),
    )
    op.create_index(
        "ix_status_transition_task_id", "status_transition", ["task_id"]
    )

    # Defense-in-depth for the "append-only" contract: no application code
    # path performs UPDATE/DELETE against this table (that's the primary
    # enforcement), but a trigger that raises closes the gap for anyone
    # bypassing the app (a manual psql session, a careless future
    # migration) and gives a clear, assertable failure rather than a
    # silent no-op.
    op.execute(
        """
        CREATE FUNCTION status_transition_append_only()
        RETURNS TRIGGER AS $$
        BEGIN
            RAISE EXCEPTION
                'status_transition is append-only: %% not allowed', TG_OP;
        END;
        $$ LANGUAGE plpgsql
        """
    )
    op.execute(
        """
        CREATE TRIGGER status_transition_no_update_delete
        BEFORE UPDATE OR DELETE ON status_transition
        FOR EACH ROW EXECUTE FUNCTION status_transition_append_only()
        """
    )


def downgrade() -> None:
    """Downgrade schema."""
    op.execute(
        "DROP TRIGGER IF EXISTS status_transition_no_update_delete "
        "ON status_transition"
    )
    op.execute("DROP FUNCTION IF EXISTS status_transition_append_only()")
    op.drop_index(
        "ix_status_transition_task_id", table_name="status_transition"
    )
    op.drop_table("status_transition")
    op.drop_index("ix_task_task_key", table_name="task")
    op.drop_table("task")
    op.execute(f"DROP SEQUENCE {TASK_KEY_SEQUENCE}")

    task_rework_origin_stage_enum.drop(op.get_bind(), checkfirst=True)
    task_demand_source_enum.drop(op.get_bind(), checkfirst=True)
    task_estimate_unit_enum.drop(op.get_bind(), checkfirst=True)
    task_type_enum.drop(op.get_bind(), checkfirst=True)
    task_priority_enum.drop(op.get_bind(), checkfirst=True)
    task_status_enum.drop(op.get_bind(), checkfirst=True)
