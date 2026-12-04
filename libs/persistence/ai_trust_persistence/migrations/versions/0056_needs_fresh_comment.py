"""mandatory-comment-on-change gate state (rule C)

Adds two nullable columns so the change-comment gate can require a FRESH comment after
an answer is changed *again following a confirmation* (a comment made before the change
still counts until that first confirmation):

- ``question_states.needs_fresh_comment`` (owner/contributor flow) — a sticky flag set
  when an already-confirmed answer is re-edited; combined with the existing
  ``answer_changed_at`` cutoff, the gate then requires a comment recorded at/after the
  change.
- ``assessments.co_answer_changed_at`` (compliance-officer review flow) — a
  ``{question_key: iso8601}`` map stamped SERVER-SIDE when the CO changes a
  previously-confirmed answer (derived from the persisted draft + confirmations, not
  trusted from the client); ``/issue`` requires a CO comment recorded at/after it.

Revision ID: 0056
Revises: 0055
Create Date: 2026-12-03
"""

import sqlalchemy as sa
from alembic import op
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
    if "co_answer_changed_at" not in ass_cols:
        op.add_column(
            "assessments", sa.Column("co_answer_changed_at", JSONB(), nullable=True)
        )


def downgrade() -> None:
    op.drop_column("assessments", "co_answer_changed_at")
    op.drop_column("question_states", "needs_fresh_comment")
