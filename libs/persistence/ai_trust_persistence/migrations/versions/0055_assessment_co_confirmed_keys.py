"""CO confirmed-question keys on assessments (#498)

Backs ``Assessment.co_confirmed_keys`` — the question_keys the compliance officer
has explicitly confirmed while reviewing a locked cycle. The CO must confirm every
non-gated question before issuing (the issue gate mirrors the owner's submit gate);
persisted so the CO's confirm progress survives leaving/returning the review (like
``co_draft_answers``).

Revision ID: 0055
Revises: 0054
Create Date: 2026-11-30
"""

from alembic import op
import sqlalchemy as sa
from sqlalchemy import inspect
from sqlalchemy.dialects.postgresql import JSONB

revision = "0055"
down_revision = "0054"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    existing = {col["name"] for col in inspect(bind).get_columns("assessments")}
    if "co_confirmed_keys" not in existing:
        op.add_column(
            "assessments", sa.Column("co_confirmed_keys", JSONB(), nullable=True)
        )


def downgrade() -> None:
    op.drop_column("assessments", "co_confirmed_keys")
