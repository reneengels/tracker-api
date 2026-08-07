"""baseline

Revision ID: 16f04cdca985
Revises:
Create Date: 2026-07-12 17:42:48.723208

"""

from collections.abc import Sequence

# revision identifiers, used by Alembic.
revision: str = "16f04cdca985"
down_revision: str | Sequence[str] | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    pass


def downgrade() -> None:
    """Downgrade schema."""
    pass
