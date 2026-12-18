"""persist crawler response diagnostics and host access pauses

Revision ID: 0005_crawler_access_diagnostics
Revises: 0004_ingestion
Create Date: 2026-12-18

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision: str = "0005_crawler_access_diagnostics"
down_revision: Union[str, None] = "0004_ingestion"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "crawler_host_controls",
        sa.Column("host", sa.String(length=253), nullable=False),
        sa.Column("denial_count", sa.Integer(), server_default="0", nullable=False),
        sa.Column("paused_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("resumed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_denied_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("failure_message", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.PrimaryKeyConstraint("host", name=op.f("pk_crawler_host_controls")),
        sa.CheckConstraint("denial_count >= 0", name=op.f("ck_crawler_host_controls_denial_count")),
    )

    for table in ("crawl_attempts", "discovery_fetches"):
        op.add_column(table, sa.Column("normalized_url", sa.Text(), nullable=True))
        op.add_column(
            table,
            sa.Column("request_method", sa.String(length=8), server_default="GET", nullable=False),
        )
        op.add_column(
            table,
            sa.Column("redirected", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        )
        op.add_column(
            table,
            sa.Column(
                "response_headers",
                postgresql.JSONB(astext_type=sa.Text()),
                server_default=sa.text("'{}'::jsonb"),
                nullable=False,
            ),
        )
        op.add_column(table, sa.Column("response_message", sa.Text(), nullable=True))

    op.add_column("crawl_attempts", sa.Column("requested_url", sa.Text(), nullable=True))
    op.add_column("crawl_attempts", sa.Column("content_type", sa.Text(), nullable=True))
    op.add_column("crawl_attempts", sa.Column("failure_message", sa.Text(), nullable=True))
    op.add_column("crawl_jobs", sa.Column("failure_message", sa.Text(), nullable=True))

    op.add_column(
        "document_versions",
        sa.Column("acquisition_method", sa.String(length=32), server_default="live_crawl", nullable=False),
    )
    op.add_column("document_versions", sa.Column("acquired_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("document_versions", sa.Column("acquisition_source_url", sa.Text(), nullable=True))
    # Match the data migration to the immutable-version constraint installed by 0004.
    # The transaction holds the table lock until the trigger is active again.
    op.execute("ALTER TABLE document_versions DISABLE TRIGGER guard_document_versions_history")
    op.execute(
        """
        UPDATE document_versions AS version
        SET acquired_at = COALESCE(version.crawled_at, version.created_at),
            acquisition_source_url = COALESCE(version.final_url, source.canonical_url)
        FROM source_documents AS source
        WHERE source.id = version.source_document_id
        """
    )
    op.execute("ALTER TABLE document_versions ENABLE TRIGGER guard_document_versions_history")
    op.alter_column("document_versions", "acquired_at", nullable=False, server_default=sa.text("now()"))
    op.alter_column("document_versions", "crawled_at", nullable=True)
    op.create_check_constraint(
        op.f("ck_document_versions_acquisition_method"),
        "document_versions",
        "acquisition_method IN ('live_crawl', 'authorized_file_import')",
    )

    op.execute(
        """
        INSERT INTO crawler_host_controls (
            host, denial_count, paused_at, last_denied_at, failure_message
        )
        SELECT lower(substring(COALESCE(attempt.final_url, source.canonical_url), '(?i)^https?://([^/:?#]+)')),
               count(*),
               max(COALESCE(attempt.completed_at, attempt.started_at)),
               max(COALESCE(attempt.completed_at, attempt.started_at)),
               'Previously recorded HTTP access denials; administrator confirmation required.'
        FROM crawl_attempts AS attempt
        JOIN crawl_jobs AS job ON job.id = attempt.crawl_job_id
        JOIN source_documents AS source ON source.id = job.source_document_id
        WHERE attempt.failure = 'access_denied'
          AND attempt.http_status IN (401, 403)
        GROUP BY lower(substring(COALESCE(attempt.final_url, source.canonical_url), '(?i)^https?://([^/:?#]+)'))
        """
    )


def downgrade() -> None:
    op.execute(
        """
        DO $$
        BEGIN
            IF EXISTS (
                SELECT 1 FROM document_versions
                WHERE acquisition_method = 'authorized_file_import'
            ) THEN
                RAISE EXCEPTION 'Downgrade requires no authorized file import versions';
            END IF;
            IF EXISTS (
                SELECT 1 FROM crawler_host_controls
                WHERE paused_at IS NOT NULL AND (resumed_at IS NULL OR resumed_at < paused_at)
            ) THEN
                RAISE EXCEPTION 'Downgrade requires all crawler hosts to be explicitly resumed';
            END IF;
        END;
        $$;
        """
    )
    op.drop_constraint(op.f("ck_document_versions_acquisition_method"), "document_versions", type_="check")
    op.drop_column("document_versions", "acquisition_source_url")
    op.drop_column("document_versions", "acquired_at")
    op.drop_column("document_versions", "acquisition_method")
    op.alter_column("document_versions", "crawled_at", nullable=False)
    op.drop_column("crawl_jobs", "failure_message")
    for table in ("crawl_attempts", "discovery_fetches"):
        op.drop_column(table, "response_message")
        op.drop_column(table, "response_headers")
        op.drop_column(table, "redirected")
        op.drop_column(table, "request_method")
        op.drop_column(table, "normalized_url")
    op.drop_column("crawl_attempts", "failure_message")
    op.drop_column("crawl_attempts", "content_type")
    op.drop_column("crawl_attempts", "requested_url")
    op.drop_table("crawler_host_controls")
