"""Stable per-system assessment cycle number (``assessments.seq``).

Cycle numbers were derived from a row count, so deleting an older cycle made the
next one reuse a number (two "#2"s). ``seq`` is assigned once at INSERT by a
trigger as ``MAX(seq) + 1`` per system and never changes, so a delete leaves a
gap instead of a collision. A per-system advisory lock serialises concurrent
inserts; ``UNIQUE(ai_system_id, seq)`` backs it up. The trigger reads the table
via ``TG_TABLE_SCHEMA`` so it stays correct under schema-per-tenant.

Revision ID: 0060
Revises: 0059
Create Date: 2026-12-21
"""

from alembic import op

revision = "0060"
down_revision = "0059"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE assessments ADD COLUMN seq INTEGER")
    op.execute(
        """
        UPDATE assessments a SET seq = s.rn
        FROM (
            SELECT id, row_number() OVER (
                PARTITION BY ai_system_id ORDER BY created_at, id
            ) AS rn
            FROM assessments
        ) s
        WHERE a.id = s.id
        """
    )
    op.execute("ALTER TABLE assessments ALTER COLUMN seq SET NOT NULL")
    op.execute(
        "ALTER TABLE assessments ADD CONSTRAINT uq_assessments_system_seq "
        "UNIQUE (ai_system_id, seq)"
    )
    op.execute(
        """
        CREATE OR REPLACE FUNCTION assessments_assign_seq()
        RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            IF NEW.seq IS NULL THEN
                PERFORM pg_advisory_xact_lock(
                    hashtext('assessments_seq:' || TG_TABLE_SCHEMA || ':' || NEW.ai_system_id)
                );
                EXECUTE format(
                    'SELECT COALESCE(MAX(seq), 0) + 1 FROM %I.%I WHERE ai_system_id = $1',
                    TG_TABLE_SCHEMA, TG_TABLE_NAME
                ) INTO NEW.seq USING NEW.ai_system_id;
            END IF;
            RETURN NEW;
        END;
        $$;
        """
    )
    op.execute(
        """
        CREATE TRIGGER trg_assessments_assign_seq
            BEFORE INSERT ON assessments
            FOR EACH ROW EXECUTE FUNCTION assessments_assign_seq();
        """
    )


def downgrade() -> None:
    op.execute("DROP TRIGGER IF EXISTS trg_assessments_assign_seq ON assessments")
    op.execute("DROP FUNCTION IF EXISTS assessments_assign_seq()")
    op.execute(
        "ALTER TABLE assessments DROP CONSTRAINT IF EXISTS uq_assessments_system_seq"
    )
    op.execute("ALTER TABLE assessments DROP COLUMN IF EXISTS seq")
