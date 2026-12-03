"""needs-fresh-comment flags for the mandatory-comment-on-change gate (rule C)

Adds two nullable columns that let the change-comment gate require a FRESH comment
after an answer is changed *again following a confirmation* (a comment made before the
change still counts until that first confirmation):

- ``question_states.needs_fresh_comment`` (owner/contributor flow) — set when an
  already-confirmed answer is re-edited; cleared when a new comment is added.
- ``assessments.co_stale_keys`` (compliance-officer review flow) — the same signal for
  the CO's session, persisted so it survives a page refresh (the client reports it).

Revision ID: 0056
Revises: 0055
Create Date: 2026-12-03
"""

from alembic import op
import sqlalchemy as sa
from sqlalchemy import inspect
from sqlalchemy.dialects.postgresql import JSONB

revision = "0056"
down_revision = "0055"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    insp = inspect(bind)
    qs_cols = {c["name"] for c in insp.get_columns("question_states")}
    if "needs_fresh_comment" not in qs_cols:
        op.add_column(
            "question_states",
            sa.Column("needs_fresh_comment", sa.Boolean(), nullable=True),
        )
    ass_cols = {c["name"] for c in insp.get_columns("assessments")}
    if "co_stale_keys" not in ass_cols:
        op.add_column("assessments", sa.Column("co_stale_keys", JSONB(), nullable=True))


def downgrade() -> None:
    op.drop_column("assessments", "co_stale_keys")
    op.drop_column("question_states", "needs_fresh_comment")
