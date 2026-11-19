"""Store an incident snapshot each time a property case closes."""
from alembic import op
import sqlalchemy as sa


revision = "0024_closure_reports"
down_revision = "0023_marshal_field_tools"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "closure_reports",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("property_id", sa.Integer(), sa.ForeignKey("properties.id", ondelete="CASCADE"), nullable=False),
        sa.Column("security_event_id", sa.Integer(), sa.ForeignKey("security_events.id", ondelete="CASCADE")),
        sa.Column("reporter_incident_id", sa.Integer(), sa.ForeignKey("reporter_incidents.id", ondelete="CASCADE")),
        sa.Column("snapshot", sa.JSON(), nullable=False),
        sa.CheckConstraint("(security_event_id IS NULL) <> (reporter_incident_id IS NULL)", name="ck_closure_reports_source"),
    )
    op.create_index("ix_closure_reports_camera", "closure_reports", ["property_id", "security_event_id", "id"])
    op.create_index("ix_closure_reports_reporter", "closure_reports", ["property_id", "reporter_incident_id", "id"])


def downgrade():
    raise NotImplementedError("Preserve closure reports during downgrade.")
