"""Add CHECK constraint on alert_rules.severity

Revision ID: 0056
Revises: 0055
Create Date: 2026-11-30

Enforces that alert_rules.severity is one of the two active values
('error', 'warning'). The 'info' severity was never seeded, never emitted
by the policy-checker-worker, and was removed from the frontend types in
this branch. This constraint makes the retirement formal at the DB layer.
"""

from alembic import op

revision = "0056"
down_revision = "0055"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        "ALTER TABLE alert_rules "
        "ADD CONSTRAINT ck_alert_rules_severity "
        "CHECK (severity IN ('error', 'warning'))"
    )


def downgrade() -> None:
    op.execute(
        "ALTER TABLE alert_rules "
        "DROP CONSTRAINT ck_alert_rules_severity"
    )
