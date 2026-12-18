"""Finalize append-only guards and preserve established supersession.

Revision ID: 0003_finalize_history_guards
Revises: 0002_domain_schema
"""
from alembic import op

revision = "0003_finalize_history_guards"
down_revision = "0002_domain_schema"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Refresh the function for databases upgraded to the first draft of 0002.
    op.execute("""
        CREATE OR REPLACE FUNCTION pramaan_guard_history() RETURNS trigger
        LANGUAGE plpgsql AS $$
        BEGIN
            IF (to_jsonb(OLD) - COALESCE(TG_ARGV, ARRAY[]::text[]))
                IS DISTINCT FROM (to_jsonb(NEW) - COALESCE(TG_ARGV, ARRAY[]::text[])) THEN
                RAISE EXCEPTION USING ERRCODE = '23514', CONSTRAINT = TG_NAME,
                    MESSAGE = 'Historical fields are immutable';
            END IF;
            RETURN NEW;
        END;
        $$;
    """)
    op.execute("""
        CREATE TRIGGER guard_superseded_fact_version AFTER UPDATE ON fact_versions
        FOR EACH ROW WHEN (OLD.superseded_at IS NOT NULL)
        EXECUTE FUNCTION pramaan_guard_history()
    """)


def downgrade() -> None:
    op.execute("DROP TRIGGER guard_superseded_fact_version ON fact_versions")
