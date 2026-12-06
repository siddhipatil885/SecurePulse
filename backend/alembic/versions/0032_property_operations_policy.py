"""Add property-scoped alert routing, camera dispatch and SLA policy."""

from alembic import op
import sqlalchemy as sa


revision = "0032_property_operations_policy"
down_revision = "0031_marshal_note_idempotency"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "property_operations_policies",
        sa.Column("property_id", sa.Integer(), sa.ForeignKey("properties.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("severity_routes", sa.JSON(), nullable=False, server_default=sa.text("'{}'")),
        sa.Column("breach_recipients", sa.JSON(), nullable=False, server_default=sa.text("'[]'")),
        sa.Column("camera_auto_dispatch_enabled", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("camera_auto_dispatch_min_severity", sa.String(16), nullable=False, server_default="HIGH"),
        sa.Column("camera_auto_dispatch_required_capabilities", sa.JSON(), nullable=False, server_default=sa.text("'[]'")),
        sa.Column("response_deadline_seconds", sa.Integer(), nullable=False, server_default="300"),
        sa.CheckConstraint("response_deadline_seconds BETWEEN 30 AND 86400", name="ck_property_ops_response_deadline"),
        sa.CheckConstraint("camera_auto_dispatch_min_severity IN ('LOW','MEDIUM','HIGH','CRITICAL')", name="ck_property_ops_dispatch_severity"),
    )


def downgrade() -> None:
    op.drop_table("property_operations_policies")
