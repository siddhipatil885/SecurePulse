"""Add onboarding connection metadata and encrypted credential storage to cameras."""

from alembic import op
import sqlalchemy as sa


revision = "0024_camera_onboarding"
down_revision = "0023_marshal_field_tools"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("cameras", sa.Column("connection_host", sa.String(255), nullable=True))
    op.add_column("cameras", sa.Column("rtsp_port", sa.Integer(), nullable=True))
    op.add_column("cameras", sa.Column("stream_profile", sa.String(128), nullable=True))
    op.add_column("cameras", sa.Column("stream_reference", sa.String(512), nullable=True))
    op.add_column("cameras", sa.Column("discovery_protocol", sa.String(32), nullable=True))
    op.add_column("cameras", sa.Column("encrypted_credentials", sa.Text(), nullable=True))


def downgrade() -> None:
    op.drop_column("cameras", "encrypted_credentials")
    op.drop_column("cameras", "discovery_protocol")
    op.drop_column("cameras", "stream_reference")
    op.drop_column("cameras", "stream_profile")
    op.drop_column("cameras", "rtsp_port")
    op.drop_column("cameras", "connection_host")
