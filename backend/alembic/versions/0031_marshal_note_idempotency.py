"""Add client_request_id idempotency key to assignment_events for offline note retries.

Revision ID: 0031_marshal_note_idempotency
Revises: 0030_merge_response_heads
Create Date: 2026-12-05
"""

from alembic import op
import sqlalchemy as sa


revision = "0031_marshal_note_idempotency"
down_revision = "0030_merge_response_heads"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "assignment_events",
        sa.Column("client_request_id", sa.String(length=80), nullable=True),
    )
    op.create_unique_constraint(
        "uq_assignment_events_note_client_request",
        "assignment_events",
        ["assignment_id", "actor_subject", "client_request_id"],
    )


def downgrade() -> None:
    op.drop_constraint(
        "uq_assignment_events_note_client_request",
        "assignment_events",
        type_="unique",
    )
    op.drop_column("assignment_events", "client_request_id")
