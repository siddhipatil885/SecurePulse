"""Add processing_started_at lease column to mqtt_event_inbox.

Revision ID: 0027_mqtt_inbox_processing_lease
Revises: 0026_mqtt_event_inbox
Create Date: 2026-11-30 10:40:00.000000
"""

from alembic import op
import sqlalchemy as sa


revision = "0027_mqtt_inbox_processing_lease"
down_revision = "0026_mqtt_event_inbox"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "mqtt_event_inbox",
        sa.Column("processing_started_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index(
        "ix_mqtt_event_inbox_processing_lease",
        "mqtt_event_inbox",
        ["status", "processing_started_at"],
    )


def downgrade() -> None:
    op.drop_index("ix_mqtt_event_inbox_processing_lease", table_name="mqtt_event_inbox")
    op.drop_column("mqtt_event_inbox", "processing_started_at")
