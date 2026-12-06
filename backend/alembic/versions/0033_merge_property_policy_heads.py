"""Join the perimeter and property operations policy revisions."""

revision = "0033_merge_property_policy_heads"
down_revision = ("0032_perimeter_zone_policy", "0032_property_operations_policy")
branch_labels = None
depends_on = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
