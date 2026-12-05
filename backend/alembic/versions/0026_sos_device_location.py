"""Store an optional SOS reporter GPS fix separately from the property destination."""

from alembic import op
import sqlalchemy as sa


revision = "0026_sos_device_location"
down_revision = "0025_sos"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("reporter_incidents", sa.Column("location_source", sa.String(16), nullable=False, server_default="property"))
    op.add_column("reporter_incidents", sa.Column("device_latitude", sa.Float(), nullable=True))
    op.add_column("reporter_incidents", sa.Column("device_longitude", sa.Float(), nullable=True))
    op.add_column("reporter_incidents", sa.Column("device_location_accuracy", sa.Float(), nullable=True))
    op.add_column("reporter_incidents", sa.Column("device_location_recorded_at", sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    op.drop_column("reporter_incidents", "device_location_recorded_at")
    op.drop_column("reporter_incidents", "device_location_accuracy")
    op.drop_column("reporter_incidents", "device_longitude")
    op.drop_column("reporter_incidents", "device_latitude")
    op.drop_column("reporter_incidents", "location_source")
