"""Add durable mqtt_event_inbox table for reliable MQTT ingestion.

Revision ID: 0026_mqtt_event_inbox
Revises: 0025_sos
Create Date: 2026-11-30 10:00:00.000000
"""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision = "0026_mqtt_event_inbox"
down_revision = "0025_sos"
branch_labels = None
depends_on = None


def upgrade() -> None:
    json_type = sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), "postgresql")
    
    op.create_table(
        "mqtt_event_inbox",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("idempotency_key", sa.String(length=255), nullable=False),
        sa.Column("topic", sa.String(length=255), nullable=False),
        sa.Column("source_system", sa.String(length=64), server_default="frigate", nullable=False),
        sa.Column("source_event_id", sa.String(length=255), nullable=False),
        sa.Column("event_phase", sa.String(length=32), nullable=False),
        sa.Column("revision", sa.String(length=64), server_default="0", nullable=False),
        sa.Column("camera_name", sa.String(length=255), nullable=False),
        sa.Column("object_type", sa.String(length=100), nullable=False),
        sa.Column("confidence", sa.Float(), nullable=False),
        sa.Column("property_id", sa.Integer(), nullable=True),
        sa.Column("camera_id", sa.Integer(), nullable=True),
        sa.Column("security_event_id", sa.Integer(), nullable=True),
        sa.Column("status", sa.String(length=32), server_default="PENDING", nullable=False),
        sa.Column("retry_count", sa.Integer(), server_default="0", nullable=False),
        sa.Column("max_retries", sa.Integer(), server_default="5", nullable=False),
        sa.Column("next_retry_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.Column("error_reason", sa.String(length=255), nullable=True),
        sa.Column("payload", json_type, server_default="{}", nullable=False),
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("received_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("processed_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(["camera_id"], ["cameras.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["property_id"], ["properties.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["security_event_id"], ["security_events.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("idempotency_key", name="uq_mqtt_event_inbox_idempotency_key"),
    )
    op.create_index("ix_mqtt_event_inbox_status_next_retry", "mqtt_event_inbox", ["status", "next_retry_at"])
    op.create_index("ix_mqtt_event_inbox_source_event_id", "mqtt_event_inbox", ["source_event_id"])
    op.create_index("ix_mqtt_event_inbox_received_at", "mqtt_event_inbox", ["received_at"])
    op.create_index("ix_mqtt_event_inbox_camera_name", "mqtt_event_inbox", ["camera_name"])


def downgrade() -> None:
    op.drop_index("ix_mqtt_event_inbox_camera_name", table_name="mqtt_event_inbox")
    op.drop_index("ix_mqtt_event_inbox_received_at", table_name="mqtt_event_inbox")
    op.drop_index("ix_mqtt_event_inbox_source_event_id", table_name="mqtt_event_inbox")
    op.drop_index("ix_mqtt_event_inbox_status_next_retry", table_name="mqtt_event_inbox")
    op.drop_table("mqtt_event_inbox")
