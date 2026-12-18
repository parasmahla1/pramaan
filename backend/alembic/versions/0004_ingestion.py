"""add persistent raw ingestion

Revision ID: 0004_ingestion
Revises: 0003_finalize_history_guards
Create Date: 2026-12-18 14:21:42.710097

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa



revision: str = '0004_ingestion'
down_revision: Union[str, None] = '0003_finalize_history_guards'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table('discovery_fetches',
        sa.Column('method', sa.Enum('seed', 'llms_txt', 'sitemap', 'link', 'robots', name='method', native_enum=False, create_constraint=True), nullable=False),
        sa.Column('requested_url', sa.Text(), nullable=False),
        sa.Column('final_url', sa.Text(), nullable=False),
        sa.Column('parent_url', sa.Text(), nullable=True),
        sa.Column('http_status', sa.Integer(), nullable=True),
        sa.Column('content_type', sa.Text(), nullable=True),
        sa.Column('failure', sa.Enum('request_budget', 'blocked_url', 'robots_denied', 'robots_unavailable', 'nonpublic_destination', 'invalid_redirect', 'timeout', 'network', 'tls', 'transient_http', 'access_denied', 'not_found', 'unexpected_http', 'response_too_large', 'unsupported_content', 'invalid_discovery', 'archive_error', 'unexpected_not_modified', 'interrupted', name='failure', native_enum=False, create_constraint=True), nullable=True),
        sa.Column('sha256', sa.Text(), nullable=True),
        sa.Column('storage_uri', sa.Text(), nullable=True),
        sa.Column('size', sa.BigInteger(), nullable=True),
        sa.Column('duration_ms', sa.Integer(), nullable=False),
        sa.Column('fetched_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('retry_after', sa.DateTime(timezone=True), nullable=True),
        sa.Column('added', sa.Integer(), server_default='0', nullable=False),
        sa.Column('removed', sa.Integer(), server_default='0', nullable=False),
        sa.Column('modified', sa.Integer(), server_default='0', nullable=False),
        sa.Column('complete', sa.Boolean(), server_default='false', nullable=False),
        sa.Column('id', sa.Uuid(), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.PrimaryKeyConstraint('id', name=op.f('pk_discovery_fetches'))
    )
    op.create_index('ix_discovery_fetches_resource', 'discovery_fetches', ['requested_url', 'created_at'], unique=False)
    op.create_table('url_discovery_records',
        sa.Column('source_document_id', sa.Uuid(), nullable=False),
        sa.Column('method', sa.Enum('seed', 'llms_txt', 'sitemap', 'link', 'robots', name='method', native_enum=False, create_constraint=True), nullable=False),
        sa.Column('discovery_source_url', sa.Text(), nullable=False),
        sa.Column('parent_url', sa.Text(), nullable=True),
        sa.Column('depth', sa.Integer(), nullable=False),
        sa.Column('category', sa.Text(), nullable=False),
        sa.Column('priority', sa.Integer(), nullable=False),
        sa.Column('anchor', sa.Text(), nullable=True),
        sa.Column('description', sa.Text(), nullable=True),
        sa.Column('preferred', sa.Boolean(), nullable=False),
        sa.Column('source_last_modified_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('first_discovered_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('last_discovered_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('removed_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('id', sa.Uuid(), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.ForeignKeyConstraint(['source_document_id'], ['source_documents.id'], name=op.f('fk_url_discovery_records_source_document_id_source_documents'), ondelete='RESTRICT'),
        sa.PrimaryKeyConstraint('id', name=op.f('pk_url_discovery_records')),
        sa.UniqueConstraint('source_document_id', 'method', 'discovery_source_url', name=op.f('uq_url_discovery_records_source_document_id'))
    )
    op.create_index('ix_url_discovery_provider', 'url_discovery_records', ['method', 'discovery_source_url'], unique=False)
    op.create_table('crawl_attempts',
        sa.Column('crawl_job_id', sa.Uuid(), nullable=False),
        sa.Column('number', sa.Integer(), nullable=False),
        sa.Column('started_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('completed_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('duration_ms', sa.Integer(), nullable=True),
        sa.Column('http_status', sa.Integer(), nullable=True),
        sa.Column('failure', sa.Enum('request_budget', 'blocked_url', 'robots_denied', 'robots_unavailable', 'nonpublic_destination', 'invalid_redirect', 'timeout', 'network', 'tls', 'transient_http', 'access_denied', 'not_found', 'unexpected_http', 'response_too_large', 'unsupported_content', 'invalid_discovery', 'archive_error', 'unexpected_not_modified', 'interrupted', name='failure', native_enum=False, create_constraint=True), nullable=True),
        sa.Column('final_url', sa.Text(), nullable=True),
        sa.Column('retry_after', sa.DateTime(timezone=True), nullable=True),
        sa.Column('change', sa.Enum('new', 'changed', 'unchanged', 'temporarily_unavailable', 'review_required', name='change', native_enum=False, create_constraint=True), nullable=True),
        sa.Column('archive_ref', sa.Text(), nullable=True),
        sa.Column('archive_size', sa.BigInteger(), nullable=True),
        sa.Column('archive_reused', sa.Boolean(), nullable=True),
        sa.Column('version_id', sa.Uuid(), nullable=True),
        sa.Column('id', sa.Uuid(), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.ForeignKeyConstraint(['crawl_job_id'], ['crawl_jobs.id'], name=op.f('fk_crawl_attempts_crawl_job_id_crawl_jobs'), ondelete='RESTRICT'),
        sa.ForeignKeyConstraint(['version_id'], ['document_versions.id'], name=op.f('fk_crawl_attempts_version_id_document_versions'), ondelete='RESTRICT'),
        sa.PrimaryKeyConstraint('id', name=op.f('pk_crawl_attempts')),
        sa.UniqueConstraint('crawl_job_id', 'number', name=op.f('uq_crawl_attempts_crawl_job_id'))
    )
    op.create_index(op.f('ix_crawl_attempts_version_id'), 'crawl_attempts', ['version_id'], unique=False)
    op.add_column('crawl_jobs', sa.Column('priority', sa.Integer(), server_default='50', nullable=False))
    op.add_column('crawl_jobs', sa.Column('discovery_depth', sa.Integer(), server_default='0', nullable=False))
    op.add_column('crawl_jobs', sa.Column('retry_count', sa.Integer(), server_default='0', nullable=False))
    op.add_column('crawl_jobs', sa.Column('lease_expires_at', sa.DateTime(timezone=True), nullable=True))
    op.add_column('crawl_jobs', sa.Column('worker_id', sa.Uuid(), nullable=True))
    op.add_column('crawl_jobs', sa.Column('failure_category', sa.Enum('request_budget', 'blocked_url', 'robots_denied', 'robots_unavailable', 'nonpublic_destination', 'invalid_redirect', 'timeout', 'network', 'tls', 'transient_http', 'access_denied', 'not_found', 'unexpected_http', 'response_too_large', 'unsupported_content', 'invalid_discovery', 'archive_error', 'unexpected_not_modified', 'interrupted', name='failure_category', native_enum=False, create_constraint=True), nullable=True))
    op.create_index('ix_crawl_jobs_lease', 'crawl_jobs', ['lease_expires_at'], unique=False, postgresql_where=sa.text("status = 'running'"))
    op.execute("""
        WITH ranked AS (
            SELECT id, row_number() OVER (
                PARTITION BY source_document_id ORDER BY (status = 'running') DESC, scheduled_at, id
            ) AS position
            FROM crawl_jobs
            WHERE status IN ('queued', 'running') AND source_document_id IS NOT NULL
        )
        UPDATE crawl_jobs SET status = 'cancelled', updated_at = now()
        FROM ranked WHERE crawl_jobs.id = ranked.id AND ranked.position > 1
    """)
    _crawl_status(include_skipped=True)
    op.create_check_constraint(
        op.f("ck_crawl_jobs_frontier_rank"), "crawl_jobs", "priority BETWEEN 1 AND 100 AND discovery_depth >= 0"
    )
    op.create_check_constraint(op.f("ck_crawl_jobs_retry_count_nonnegative"), "crawl_jobs", "retry_count >= 0")
    op.create_check_constraint(
        op.f("ck_crawl_jobs_worker_lease"), "crawl_jobs",
        "(lease_expires_at IS NULL) = (worker_id IS NULL) AND (worker_id IS NULL OR status = 'running')",
    )
    op.create_index('uq_crawl_jobs_active_source', 'crawl_jobs', ['source_document_id'], unique=True, postgresql_where=sa.text("status IN ('queued', 'running') AND source_document_id IS NOT NULL"))
    op.add_column('document_versions', sa.Column('raw_sha256', sa.Text(), nullable=True))
    op.add_column('document_versions', sa.Column('raw_size', sa.BigInteger(), nullable=True))
    op.add_column('document_versions', sa.Column('final_url', sa.Text(), nullable=True))
    op.add_column('document_versions', sa.Column('canonical_hint', sa.Text(), nullable=True))
    op.alter_column('document_versions', 'content_hash',
               existing_type=sa.TEXT(),
               nullable=True)
    op.alter_column('document_versions', 'extracted_text',
               existing_type=sa.TEXT(),
               nullable=True)
    op.alter_column('document_versions', 'extractor_version',
               existing_type=sa.TEXT(),
               nullable=True)
    op.add_column('source_documents', sa.Column('etag', sa.Text(), nullable=True))
    op.add_column('source_documents', sa.Column('last_modified', sa.Text(), nullable=True))
    op.add_column('source_documents', sa.Column('validator_url', sa.Text(), nullable=True))
    op.create_index('ix_source_documents_refresh', 'source_documents', [sa.literal_column('coalesce(last_crawled_at, created_at)')], unique=False)

    op.create_check_constraint(
        op.f("ck_document_versions_extraction_state"), "document_versions",
        "((content_hash IS NULL AND extracted_text IS NULL AND extractor_version IS NULL) OR "
        "(content_hash IS NOT NULL AND extracted_text IS NOT NULL AND extractor_version IS NOT NULL)) "
        "AND (processing_status <> 'ready' OR extracted_text IS NOT NULL) "
        "AND (extracted_text IS NOT NULL OR raw_sha256 IS NOT NULL)",
    )
    op.create_check_constraint(
        op.f("ck_document_versions_raw_archive"), "document_versions",
        "(raw_sha256 IS NULL AND raw_size IS NULL AND final_url IS NULL) OR "
        "(raw_sha256 IS NOT NULL AND raw_sha256 ~ '^[0-9a-f]{64}$' AND raw_size > 0 "
        "AND raw_size IS NOT NULL AND final_url IS NOT NULL AND storage_uri IS NOT NULL)",
    )
    _document_guard(allow_initial_extraction=True)
    op.execute("""
        CREATE TRIGGER guard_completed_extraction AFTER UPDATE ON document_versions
        FOR EACH ROW WHEN (
            OLD.extracted_text IS NOT NULL AND
            (OLD.content_hash, OLD.extracted_text, OLD.extractor_version)
            IS DISTINCT FROM (NEW.content_hash, NEW.extracted_text, NEW.extractor_version)
        ) EXECUTE FUNCTION pramaan_guard_history()
    """)
    op.execute("""
        CREATE FUNCTION pramaan_require_extracted_snapshot() RETURNS trigger
        LANGUAGE plpgsql AS $$
        BEGIN
            IF EXISTS (
                SELECT 1 FROM document_versions
                WHERE id = NEW.document_version_id AND extracted_text IS NULL
            ) THEN
                RAISE EXCEPTION USING ERRCODE = '23514', CONSTRAINT = TG_NAME,
                    MESSAGE = 'Source version must be extracted before citing or chunking it';
            END IF;
            RETURN NEW;
        END;
        $$;
    """)
    for table in ("document_chunks", "fact_evidence"):
        op.execute(f"""
            CREATE TRIGGER require_extracted_{table} BEFORE INSERT ON {table}
            FOR EACH ROW EXECUTE FUNCTION pramaan_require_extracted_snapshot()
        """)


def downgrade() -> None:
    op.execute("""
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM document_versions WHERE raw_sha256 IS NOT NULL) THEN
                RAISE EXCEPTION 'Downgrade requires a database without raw document versions';
            END IF;
        END;
        $$;
    """)
    for table in ("document_chunks", "fact_evidence"):
        op.execute(f"DROP TRIGGER require_extracted_{table} ON {table}")
    op.execute("DROP FUNCTION pramaan_require_extracted_snapshot()")
    op.execute("DROP TRIGGER guard_completed_extraction ON document_versions")
    _document_guard(allow_initial_extraction=False)
    for name in ("raw_archive", "extraction_state"):
        op.drop_constraint(op.f(f"ck_document_versions_{name}"), "document_versions", type_="check")
    for name in ("worker_lease", "retry_count_nonnegative", "frontier_rank"):
        op.drop_constraint(op.f(f"ck_crawl_jobs_{name}"), "crawl_jobs", type_="check")
    op.execute("UPDATE crawl_jobs SET status = 'cancelled' WHERE status = 'skipped'")
    _crawl_status(include_skipped=False)
    op.drop_index('ix_source_documents_refresh', table_name='source_documents')
    op.drop_column('source_documents', 'validator_url')
    op.drop_column('source_documents', 'last_modified')
    op.drop_column('source_documents', 'etag')
    op.alter_column('document_versions', 'extractor_version',
               existing_type=sa.TEXT(),
               nullable=False)
    op.alter_column('document_versions', 'extracted_text',
               existing_type=sa.TEXT(),
               nullable=False)
    op.alter_column('document_versions', 'content_hash',
               existing_type=sa.TEXT(),
               nullable=False)
    op.drop_column('document_versions', 'canonical_hint')
    op.drop_column('document_versions', 'final_url')
    op.drop_column('document_versions', 'raw_size')
    op.drop_column('document_versions', 'raw_sha256')
    op.drop_index('uq_crawl_jobs_active_source', table_name='crawl_jobs', postgresql_where=sa.text("status IN ('queued', 'running') AND source_document_id IS NOT NULL"))
    op.drop_index('ix_crawl_jobs_lease', table_name='crawl_jobs', postgresql_where=sa.text("status = 'running'"))
    op.drop_column('crawl_jobs', 'failure_category')
    op.drop_column('crawl_jobs', 'worker_id')
    op.drop_column('crawl_jobs', 'lease_expires_at')
    op.drop_column('crawl_jobs', 'retry_count')
    op.drop_column('crawl_jobs', 'discovery_depth')
    op.drop_column('crawl_jobs', 'priority')
    op.drop_index(op.f('ix_crawl_attempts_version_id'), table_name='crawl_attempts')
    op.drop_table('crawl_attempts')
    op.drop_index('ix_url_discovery_provider', table_name='url_discovery_records')
    op.drop_table('url_discovery_records')
    op.drop_index('ix_discovery_fetches_resource', table_name='discovery_fetches')
    op.drop_table('discovery_fetches')


def _crawl_status(*, include_skipped: bool) -> None:
    name = op.f("ck_crawl_jobs_crawl_status")
    values = "'queued', 'running', 'succeeded', 'failed', 'cancelled'"
    if include_skipped:
        values += ", 'skipped'"
    op.drop_constraint(name, "crawl_jobs", type_="check")
    op.create_check_constraint(name, "crawl_jobs", f"status IN ({values})")


def _document_guard(*, allow_initial_extraction: bool) -> None:
    fields = "'processing_status'"
    if allow_initial_extraction:
        fields += ", 'content_hash', 'extracted_text', 'extractor_version'"
    op.execute("DROP TRIGGER guard_document_versions_history ON document_versions")
    op.execute(f"""
        CREATE TRIGGER guard_document_versions_history AFTER UPDATE ON document_versions
        FOR EACH ROW EXECUTE FUNCTION pramaan_guard_history({fields})
    """)
