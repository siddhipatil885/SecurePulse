"""Enforce one active SOS per reporter and property under concurrent requests."""

from alembic import op
import sqlalchemy as sa


revision = "0027_active_sos_uniqueness"
down_revision = "0026_sos_device_location"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_index(
        "uq_reporter_active_sos",
        "reporter_incidents",
        ["property_id", "reporter_user_id"],
        unique=True,
        postgresql_where=sa.text("incident_type = 'SOS' AND status IN ('RECEIVED', 'OPEN', 'ACKNOWLEDGED')"),
        sqlite_where=sa.text("incident_type = 'SOS' AND status IN ('RECEIVED', 'OPEN', 'ACKNOWLEDGED')"),
    )


def downgrade() -> None:
    op.drop_index("uq_reporter_active_sos", table_name="reporter_incidents")
