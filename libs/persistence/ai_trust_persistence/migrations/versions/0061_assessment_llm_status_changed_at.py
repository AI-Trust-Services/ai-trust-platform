"""Add assessments.llm_status_changed_at

Revision ID: 0061
Revises: 0060
Create Date: 2026-12-17

Adds a nullable TIMESTAMPTZ column tracking the last llm_status write.
The prefill worker uses it to distinguish actively-running claims from
stale ones left by a crashed executor, avoiding resetting a concurrent
replica's live work during rolling updates.
"""

import sqlalchemy as sa
from alembic import op

revision = "0061"
down_revision = "0060"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "assessments",
        sa.Column(
            "llm_status_changed_at",
            sa.DateTime(timezone=True),
            nullable=True,
        ),
    )


def downgrade() -> None:
    op.drop_column("assessments", "llm_status_changed_at")
