"""CO draft answer overrides + issued note columns on assessments (#481)

Backs ``Assessment.co_draft_answers`` — the compliance officer's in-review answer
adjustments for a cycle, persisted server-side so they survive leaving/returning
the review (non-destructive: the owner's submitted answers stay in
``question_states.answer``) — and ``Assessment.co_issued_note``, the CO's covering
comment recorded at /issue, snapshotted per cycle so a read-only issued view can
show it.

Revision ID: 0054
Revises: 0053
Create Date: 2026-11-30
"""

from alembic import op
import sqlalchemy as sa
from sqlalchemy import inspect
from sqlalchemy.dialects.postgresql import JSONB

revision = "0054"
down_revision = "0053"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    existing = {col["name"] for col in inspect(bind).get_columns("assessments")}
    if "co_draft_answers" not in existing:
        op.add_column(
            "assessments", sa.Column("co_draft_answers", JSONB(), nullable=True)
        )
    if "co_issued_note" not in existing:
        op.add_column(
            "assessments", sa.Column("co_issued_note", sa.Text(), nullable=True)
        )


def downgrade() -> None:
    op.drop_column("assessments", "co_issued_note")
    op.drop_column("assessments", "co_draft_answers")
