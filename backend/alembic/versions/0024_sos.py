"""Saved shop coordinates and revocable panic buttons."""
from alembic import op
import sqlalchemy as sa
revision = "0024_sos"
down_revision = "0023_marshal_field_tools"
branch_labels = None
depends_on = None

def upgrade():
    op.add_column("properties", sa.Column("latitude", sa.Float(), nullable=True))
    op.add_column("properties", sa.Column("longitude", sa.Float(), nullable=True))
    op.create_table("panic_buttons",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("property_id", sa.Integer(), sa.ForeignKey("properties.id", ondelete="CASCADE"), nullable=False),
        sa.Column("owner_user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("name", sa.String(100), nullable=False),
        sa.Column("token_hash", sa.String(64), nullable=False),
        sa.Column("active", sa.Boolean(), nullable=False, server_default=sa.true()))

def downgrade():
    op.drop_table("panic_buttons")
    op.drop_column("properties", "longitude")
    op.drop_column("properties", "latitude")
