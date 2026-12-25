"""Store confirmed answer value on question_states

Adds ``question_states.confirmed_answer`` — the answer text frozen at the
moment of confirmation. ``save_answer`` uses it to detect a revert back to the
confirmed state (new answer == confirmed_answer) and restore the confirmation
automatically, clearing the stale ``needs_fresh_comment`` gate instead of
requiring an unnecessary fresh comment.

Revision ID: 0060
Revises: 0059
Create Date: 2026-12-17
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy import inspect

revision = "0060"
down_revision = "0059"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    insp = inspect(bind)
    cols = {c["name"] for c in insp.get_columns("question_states")}
    if "confirmed_answer" not in cols:
        op.add_column(
            "question_states",
            sa.Column("confirmed_answer", sa.Text(), nullable=True),
        )


def downgrade() -> None:
    op.drop_column("question_states", "confirmed_answer")
