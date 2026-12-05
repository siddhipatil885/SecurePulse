"""Store perimeter policy controls alongside camera zones."""

from alembic import op
import sqlalchemy as sa


revision = "0032_perimeter_zone_policy"
down_revision = "0031_marshal_note_idempotency"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("zones", sa.Column("policy", sa.JSON(), nullable=False,
                                      server_default=sa.text("'{}'::json")))


def downgrade() -> None:
    op.drop_column("zones", "policy")
