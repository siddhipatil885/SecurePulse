"""Property-scoped shared marshal eligibility and capabilities."""

from alembic import op
import sqlalchemy as sa


revision = "0028_shared_marshal_fleet"
down_revision = "0027_active_sos_uniqueness"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("assignments", sa.Column("required_capabilities", sa.JSON(), nullable=False, server_default="[]"))
    op.create_table(
        "marshal_property_capabilities",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("marshal_profile_id", sa.Integer(), sa.ForeignKey("marshal_profiles.id", ondelete="CASCADE"), nullable=False),
        sa.Column("property_id", sa.Integer(), sa.ForeignKey("properties.id", ondelete="CASCADE"), nullable=False),
        sa.Column("capability", sa.String(length=64), nullable=False),
        sa.Column("assigned_by", sa.String(length=255), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("marshal_profile_id", "property_id", "capability", name="uq_marshal_property_capability"),
    )
    op.create_index("ix_marshal_property_capabilities_property", "marshal_property_capabilities", ["property_id", "capability"])


def downgrade() -> None:
    op.drop_index("ix_marshal_property_capabilities_property", table_name="marshal_property_capabilities")
    op.drop_table("marshal_property_capabilities")
    op.drop_column("assignments", "required_capabilities")
