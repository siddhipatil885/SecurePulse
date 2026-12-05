"""Join the closure-report, MQTT inbox and emergency response migrations."""

revision = "0030_merge_response_heads"
down_revision = (
    "0024_closure_reports",
    "0027_mqtt_inbox_processing_lease",
    "0029_preferred_language",
)
branch_labels = None
depends_on = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
