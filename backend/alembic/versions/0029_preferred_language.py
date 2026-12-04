"""Persist account language for UI sync and push copy."""

from alembic import op
import sqlalchemy as sa

revision = "0029_preferred_language"
down_revision = "0028_shared_marshal_fleet"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("users", sa.Column("preferred_language", sa.String(length=8), nullable=False, server_default="en"))


def downgrade() -> None:
    op.drop_column("users", "preferred_language")
