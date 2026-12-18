"""create stage 3 domain schema

Revision ID: 0002_domain_schema
Revises: 0001_enable_vector
Create Date: 2026-12-18 12:05:58.511255

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql
from pgvector.sqlalchemy import Vector


revision: str = '0002_domain_schema'
down_revision: Union[str, None] = '0001_enable_vector'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table('conversations',
        sa.Column('session_id', sa.Uuid(), nullable=False),
        sa.Column('language', sa.String(length=35), nullable=False),
        sa.Column('status', sa.Enum('active', 'closed', 'expired', name='conversation_status', native_enum=False, create_constraint=True), server_default='active', nullable=False),
        sa.Column('expires_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('id', sa.Uuid(), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.CheckConstraint('expires_at >= created_at', name=op.f('ck_conversations_expiry_time')),
        sa.PrimaryKeyConstraint('id', name=op.f('pk_conversations')),
        sa.UniqueConstraint('session_id', name=op.f('uq_conversations_session_id'))
    )
    op.create_index(op.f('ix_conversations_expires_at'), 'conversations', ['expires_at'], unique=False)
    op.create_table('facts',
        sa.Column('fact_type', sa.Enum('interest_rate', 'fee', 'minimum_balance', 'eligibility_requirement', 'required_document', 'transaction_limit', 'policy_condition', 'product_feature', 'other', name='fact_type', native_enum=False, create_constraint=True), nullable=False),
        sa.Column('entity_key', sa.Text(), nullable=False),
        sa.Column('entity_name', sa.Text(), nullable=False),
        sa.Column('attribute', sa.Text(), nullable=False),
        sa.Column('scope_key', sa.Text(), nullable=False),
        sa.Column('applicability', postgresql.JSONB(astext_type=sa.Text()), server_default='{}', nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('id', sa.Uuid(), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.CheckConstraint("jsonb_typeof(applicability) = 'object'", name=op.f('ck_facts_applicability_object')),
        sa.CheckConstraint('length(btrim(entity_key)) > 0 AND length(btrim(attribute)) > 0 AND length(btrim(scope_key)) > 0', name=op.f('ck_facts_identity_nonempty')),
        sa.PrimaryKeyConstraint('id', name=op.f('pk_facts')),
        sa.UniqueConstraint('fact_type', 'entity_key', 'attribute', 'scope_key', name='uq_fact_identity')
    )
    op.create_table('source_documents',
        sa.Column('canonical_url', sa.Text(), nullable=False),
        sa.Column('original_url', sa.Text(), nullable=False),
        sa.Column('title', sa.Text(), nullable=True),
        sa.Column('document_type', sa.Enum('html', 'pdf', 'other', name='document_type', native_enum=False, create_constraint=True), nullable=False),
        sa.Column('source_authority', sa.Text(), nullable=True),
        sa.Column('status', sa.Enum('discovered', 'available', 'unavailable', name='source_status', native_enum=False, create_constraint=True), server_default='discovered', nullable=False),
        sa.Column('last_crawled_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('last_successful_crawl_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('id', sa.Uuid(), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.CheckConstraint('last_successful_crawl_at IS NULL OR (last_crawled_at IS NOT NULL AND last_successful_crawl_at <= last_crawled_at)', name=op.f('ck_source_documents_crawl_times')),
        sa.PrimaryKeyConstraint('id', name=op.f('pk_source_documents')),
        sa.UniqueConstraint('canonical_url', name=op.f('uq_source_documents_canonical_url'))
    )
    op.create_table('crawl_jobs',
        sa.Column('source_document_id', sa.Uuid(), nullable=True),
        sa.Column('job_type', sa.Enum('initial', 'scheduled_refresh', 'manual_refresh', 'retry', name='crawl_job_type', native_enum=False, create_constraint=True), nullable=False),
        sa.Column('status', sa.Enum('queued', 'running', 'succeeded', 'failed', 'cancelled', name='crawl_status', native_enum=False, create_constraint=True), server_default='queued', nullable=False),
        sa.Column('scheduled_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('started_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('completed_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('attempt_count', sa.Integer(), server_default='0', nullable=False),
        sa.Column('http_status', sa.Integer(), nullable=True),
        sa.Column('error_code', sa.Enum('network', 'timeout', 'http', 'extraction', 'unknown', name='error_code', native_enum=False, create_constraint=True), nullable=True),
        sa.Column('error_message', sa.Enum('Connection failed', 'Request timed out', 'Unexpected HTTP response', 'Document extraction failed', 'Crawl failed', name='error_message', native_enum=False, create_constraint=True), nullable=True),
        sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('id', sa.Uuid(), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.CheckConstraint('attempt_count >= 0', name=op.f('ck_crawl_jobs_attempt_count_nonnegative')),
        sa.CheckConstraint('completed_at IS NULL OR (started_at IS NOT NULL AND completed_at >= started_at)', name=op.f('ck_crawl_jobs_job_times')),
        sa.CheckConstraint('http_status BETWEEN 100 AND 599', name=op.f('ck_crawl_jobs_http_status_range')),
        sa.ForeignKeyConstraint(['source_document_id'], ['source_documents.id'], name=op.f('fk_crawl_jobs_source_document_id_source_documents'), ondelete='SET NULL'),
        sa.PrimaryKeyConstraint('id', name=op.f('pk_crawl_jobs'))
    )
    op.create_index(op.f('ix_crawl_jobs_source_document_id'), 'crawl_jobs', ['source_document_id'], unique=False)
    op.create_index('ix_crawl_jobs_status_scheduled', 'crawl_jobs', ['status', 'scheduled_at'], unique=False)
    op.create_table('document_versions',
        sa.Column('source_document_id', sa.Uuid(), nullable=False),
        sa.Column('version_number', sa.Integer(), nullable=False),
        sa.Column('content_hash', sa.Text(), nullable=False),
        sa.Column('extracted_text', sa.Text(), nullable=False),
        sa.Column('storage_uri', sa.Text(), nullable=True),
        sa.Column('http_status', sa.Integer(), nullable=True),
        sa.Column('content_type', sa.Text(), nullable=True),
        sa.Column('extractor_version', sa.Text(), nullable=False),
        sa.Column('processing_status', sa.Enum('pending', 'ready', 'failed', name='processing_status', native_enum=False, create_constraint=True), server_default='pending', nullable=False),
        sa.Column('crawled_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('published_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('id', sa.Uuid(), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.CheckConstraint('http_status BETWEEN 100 AND 599', name=op.f('ck_document_versions_http_status_range')),
        sa.CheckConstraint('version_number > 0', name=op.f('ck_document_versions_positive_version_number')),
        sa.ForeignKeyConstraint(['source_document_id'], ['source_documents.id'], name=op.f('fk_document_versions_source_document_id_source_documents'), ondelete='RESTRICT'),
        sa.PrimaryKeyConstraint('id', name=op.f('pk_document_versions')),
        sa.UniqueConstraint('source_document_id', 'version_number', name=op.f('uq_document_versions_source_document_id'))
    )
    op.create_index('ix_document_versions_ready', 'document_versions', ['source_document_id', 'version_number'], unique=False, postgresql_where=sa.text("processing_status = 'ready'"))
    op.create_index('ix_document_versions_source_hash', 'document_versions', ['source_document_id', 'content_hash'], unique=False)
    op.create_table('fact_versions',
        sa.Column('fact_id', sa.Uuid(), nullable=False),
        sa.Column('version_number', sa.Integer(), nullable=False),
        sa.Column('value_type', sa.Enum('numeric', 'range', 'text', 'boolean', 'unknown', name='value_type', native_enum=False, create_constraint=True), nullable=False),
        sa.Column('numeric_value', sa.Numeric(), nullable=True),
        sa.Column('numeric_min', sa.Numeric(), nullable=True),
        sa.Column('numeric_max', sa.Numeric(), nullable=True),
        sa.Column('text_value', sa.Text(), nullable=True),
        sa.Column('boolean_value', sa.Boolean(), nullable=True),
        sa.Column('unit', sa.Text(), nullable=True),
        sa.Column('currency', sa.String(length=3), nullable=True),
        sa.Column('conditions', postgresql.JSONB(astext_type=sa.Text()), server_default='{}', nullable=False),
        sa.Column('effective_from', sa.Date(), nullable=True),
        sa.Column('effective_until', sa.Date(), nullable=True),
        sa.Column('verification_status', sa.Enum('unverified', 'verified', 'conflicting', 'superseded', 'rejected', name='fact_verification_status', native_enum=False, create_constraint=True), server_default='unverified', nullable=False),
        sa.Column('extraction_metadata', postgresql.JSONB(astext_type=sa.Text()), server_default='{}', nullable=False),
        sa.Column('verified_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('superseded_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('id', sa.Uuid(), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.CheckConstraint("(numeric_value IS NOT NULL) = (value_type = 'numeric') AND (numeric_min IS NOT NULL) = (value_type = 'range') AND (numeric_max IS NOT NULL) = (value_type = 'range') AND (text_value IS NOT NULL) = (value_type = 'text') AND (boolean_value IS NOT NULL) = (value_type = 'boolean')", name=op.f('ck_fact_versions_typed_value')),
        sa.CheckConstraint("(verification_status <> 'verified' OR verified_at IS NOT NULL) AND (verification_status = 'superseded') = (superseded_at IS NOT NULL)", name=op.f('ck_fact_versions_verification_times')),
        sa.CheckConstraint("CAST(numeric_value AS text) NOT IN ('NaN', 'Infinity', '-Infinity') AND CAST(numeric_min AS text) NOT IN ('NaN', 'Infinity', '-Infinity') AND CAST(numeric_max AS text) NOT IN ('NaN', 'Infinity', '-Infinity')", name=op.f('ck_fact_versions_finite_numeric_values')),
        sa.CheckConstraint("currency ~ '^[A-Z]{3}$'", name=op.f('ck_fact_versions_currency_code')),
        sa.CheckConstraint("jsonb_typeof(conditions) = 'object'", name=op.f('ck_fact_versions_conditions_object')),
        sa.CheckConstraint("jsonb_typeof(extraction_metadata) = 'object'", name=op.f('ck_fact_versions_extraction_metadata_object')),
        sa.CheckConstraint('effective_until >= effective_from', name=op.f('ck_fact_versions_effective_range')),
        sa.CheckConstraint('numeric_max >= numeric_min', name=op.f('ck_fact_versions_numeric_range')),
        sa.CheckConstraint('version_number > 0', name=op.f('ck_fact_versions_positive_version_number')),
        sa.ForeignKeyConstraint(['fact_id'], ['facts.id'], name=op.f('fk_fact_versions_fact_id_facts'), ondelete='RESTRICT'),
        sa.PrimaryKeyConstraint('id', name=op.f('pk_fact_versions')),
        sa.UniqueConstraint('fact_id', 'version_number', name=op.f('uq_fact_versions_fact_id')),
        sa.UniqueConstraint('id', 'fact_id', name=op.f('uq_fact_versions_id'))
    )
    op.create_index('ix_fact_versions_validity', 'fact_versions', ['fact_id', 'effective_from', 'effective_until'], unique=False)
    op.create_index('ix_fact_versions_verification_status', 'fact_versions', ['verification_status'], unique=False)
    op.create_table('messages',
        sa.Column('conversation_id', sa.Uuid(), nullable=False),
        sa.Column('role', sa.Enum('user', 'assistant', name='message_role', native_enum=False, create_constraint=True), nullable=False),
        sa.Column('content', sa.Text(), nullable=False),
        sa.Column('language', sa.String(length=35), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('clock_timestamp()'), nullable=False),
        sa.Column('id', sa.Uuid(), nullable=False),
        sa.ForeignKeyConstraint(['conversation_id'], ['conversations.id'], name=op.f('fk_messages_conversation_id_conversations'), ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id', name=op.f('pk_messages')),
        sa.UniqueConstraint('id', 'role', name=op.f('uq_messages_id'))
    )
    op.create_index('ix_messages_chronology', 'messages', ['conversation_id', 'created_at', 'id'], unique=False)
    op.create_table('answer_receipts',
        sa.Column('message_id', sa.Uuid(), nullable=False),
        sa.Column('message_role', sa.Enum('user', 'assistant', name='receipt_message_role', native_enum=False, create_constraint=True), server_default='assistant', nullable=False),
        sa.Column('overall_status', sa.Enum('verified', 'partially_verified', 'conflicting', 'insufficient_evidence', 'refused', name='receipt_status', native_enum=False, create_constraint=True), nullable=False),
        sa.Column('model_identifier', sa.Text(), nullable=False),
        sa.Column('verification_pipeline_version', sa.Text(), nullable=False),
        sa.Column('generated_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('checked_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('id', sa.Uuid(), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.CheckConstraint("message_role = 'assistant'", name=op.f('ck_answer_receipts_assistant_message')),
        sa.CheckConstraint('checked_at >= generated_at', name=op.f('ck_answer_receipts_verification_time')),
        sa.ForeignKeyConstraint(['message_id', 'message_role'], ['messages.id', 'messages.role'], name=op.f('fk_answer_receipts_message_id_messages'), ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id', name=op.f('pk_answer_receipts')),
        sa.UniqueConstraint('message_id', name=op.f('uq_answer_receipts_message_id'))
    )
    op.create_table('conflicts',
        sa.Column('fact_id', sa.Uuid(), nullable=False),
        sa.Column('first_fact_version_id', sa.Uuid(), nullable=False),
        sa.Column('second_fact_version_id', sa.Uuid(), nullable=False),
        sa.Column('conflict_type', sa.Enum('value', 'applicability', 'effective_date', 'unit', 'other', name='conflict_type', native_enum=False, create_constraint=True), nullable=False),
        sa.Column('description', sa.Text(), nullable=False),
        sa.Column('status', sa.Enum('unresolved', 'resolved', 'dismissed', name='conflict_status', native_enum=False, create_constraint=True), server_default='unresolved', nullable=False),
        sa.Column('detected_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('resolved_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('resolution_reason', sa.Text(), nullable=True),
        sa.Column('resolved_by', sa.Text(), nullable=True),
        sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('id', sa.Uuid(), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.CheckConstraint("(status = 'unresolved' AND resolved_at IS NULL AND resolution_reason IS NULL  AND resolved_by IS NULL) OR (status <> 'unresolved' AND resolved_at IS NOT NULL AND resolved_at >= detected_at  AND resolution_reason IS NOT NULL AND resolved_by IS NOT NULL)", name=op.f('ck_conflicts_resolution_metadata')),
        sa.CheckConstraint('first_fact_version_id <> second_fact_version_id', name=op.f('ck_conflicts_distinct_versions')),
        sa.ForeignKeyConstraint(['fact_id'], ['facts.id'], name=op.f('fk_conflicts_fact_id_facts'), ondelete='RESTRICT'),
        sa.ForeignKeyConstraint(['first_fact_version_id', 'fact_id'], ['fact_versions.id', 'fact_versions.fact_id'], name=op.f('fk_conflicts_first_fact_version_id_fact_versions'), ondelete='RESTRICT'),
        sa.ForeignKeyConstraint(['second_fact_version_id', 'fact_id'], ['fact_versions.id', 'fact_versions.fact_id'], name=op.f('fk_conflicts_second_fact_version_id_fact_versions'), ondelete='RESTRICT'),
        sa.PrimaryKeyConstraint('id', name=op.f('pk_conflicts'))
    )
    op.create_index(op.f('ix_conflicts_fact_id'), 'conflicts', ['fact_id'], unique=False)
    op.create_index('ix_conflicts_first_version', 'conflicts', ['first_fact_version_id'], unique=False)
    op.create_index('ix_conflicts_second_version', 'conflicts', ['second_fact_version_id'], unique=False)
    op.create_index('ix_conflicts_unresolved', 'conflicts', ['detected_at'], unique=False, postgresql_where=sa.text("status = 'unresolved'"))
    op.create_index('uq_conflicts_unordered_pair', 'conflicts', [sa.literal_column('least(first_fact_version_id, second_fact_version_id)'), sa.literal_column('greatest(first_fact_version_id, second_fact_version_id)')], unique=True)
    op.create_table('document_chunks',
        sa.Column('document_version_id', sa.Uuid(), nullable=False),
        sa.Column('chunk_index', sa.Integer(), nullable=False),
        sa.Column('content', sa.Text(), nullable=False),
        sa.Column('section_heading', sa.Text(), nullable=True),
        sa.Column('page_number', sa.Integer(), nullable=True),
        sa.Column('start_offset', sa.Integer(), nullable=True),
        sa.Column('end_offset', sa.Integer(), nullable=True),
        sa.Column('token_count', sa.Integer(), nullable=True),
        sa.Column('content_hash', sa.Text(), nullable=False),
        sa.Column('embedding', Vector(), nullable=True),
        sa.Column('embedding_model', sa.Text(), nullable=True),
        sa.Column('embedding_version', sa.Text(), nullable=True),
        sa.Column('search_vector', postgresql.TSVECTOR(), sa.Computed("to_tsvector('simple'::regconfig, coalesce(section_heading, '') || ' ' || content)", persisted=True), nullable=False),
        sa.Column('id', sa.Uuid(), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.CheckConstraint('(embedding IS NULL AND embedding_model IS NULL AND embedding_version IS NULL) OR (embedding IS NOT NULL AND embedding_model IS NOT NULL AND embedding_version IS NOT NULL)', name=op.f('ck_document_chunks_embedding_identity')),
        sa.CheckConstraint('\n    (start_offset IS NULL AND end_offset IS NULL) OR\n    (start_offset IS NOT NULL AND end_offset IS NOT NULL\n     AND start_offset >= 0 AND end_offset > start_offset)\n', name=op.f('ck_document_chunks_offset_range')),
        sa.CheckConstraint('chunk_index >= 0', name=op.f('ck_document_chunks_chunk_index_nonnegative')),
        sa.CheckConstraint('length(content) > 0', name=op.f('ck_document_chunks_content_nonempty')),
        sa.CheckConstraint('page_number > 0', name=op.f('ck_document_chunks_page_number_positive')),
        sa.CheckConstraint('token_count >= 0', name=op.f('ck_document_chunks_token_count_nonnegative')),
        sa.ForeignKeyConstraint(['document_version_id'], ['document_versions.id'], name=op.f('fk_document_chunks_document_version_id_document_versions'), ondelete='RESTRICT'),
        sa.PrimaryKeyConstraint('id', name=op.f('pk_document_chunks')),
        sa.UniqueConstraint('document_version_id', 'chunk_index', name=op.f('uq_document_chunks_document_version_id')),
        sa.UniqueConstraint('id', 'document_version_id', name=op.f('uq_document_chunks_id'))
    )
    op.create_index('ix_document_chunks_search_vector', 'document_chunks', ['search_vector'], unique=False, postgresql_using='gin')
    op.create_table('fact_evidence',
        sa.Column('fact_version_id', sa.Uuid(), nullable=False),
        sa.Column('document_version_id', sa.Uuid(), nullable=False),
        sa.Column('document_chunk_id', sa.Uuid(), nullable=True),
        sa.Column('supporting_passage', sa.Text(), nullable=False),
        sa.Column('start_offset', sa.Integer(), nullable=True),
        sa.Column('end_offset', sa.Integer(), nullable=True),
        sa.Column('page_number', sa.Integer(), nullable=True),
        sa.Column('section_heading', sa.Text(), nullable=True),
        sa.Column('evidence_hash', sa.Text(), nullable=False),
        sa.Column('evidence_role', sa.Enum('supports', 'contradicts', name='evidence_role', native_enum=False, create_constraint=True), nullable=False),
        sa.Column('extraction_method', sa.Text(), nullable=False),
        sa.Column('id', sa.Uuid(), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.CheckConstraint('\n    (start_offset IS NULL AND end_offset IS NULL) OR\n    (start_offset IS NOT NULL AND end_offset IS NOT NULL\n     AND start_offset >= 0 AND end_offset > start_offset)\n', name=op.f('ck_fact_evidence_offset_range')),
        sa.CheckConstraint('length(supporting_passage) > 0', name=op.f('ck_fact_evidence_passage_nonempty')),
        sa.CheckConstraint('page_number > 0', name=op.f('ck_fact_evidence_page_number_positive')),
        sa.ForeignKeyConstraint(['document_chunk_id', 'document_version_id'], ['document_chunks.id', 'document_chunks.document_version_id'], name=op.f('fk_fact_evidence_document_chunk_id_document_chunks'), ondelete='RESTRICT'),
        sa.ForeignKeyConstraint(['document_version_id'], ['document_versions.id'], name=op.f('fk_fact_evidence_document_version_id_document_versions'), ondelete='RESTRICT'),
        sa.ForeignKeyConstraint(['fact_version_id'], ['fact_versions.id'], name=op.f('fk_fact_evidence_fact_version_id_fact_versions'), ondelete='RESTRICT'),
        sa.PrimaryKeyConstraint('id', name=op.f('pk_fact_evidence')),
        sa.UniqueConstraint('id', 'fact_version_id', name=op.f('uq_fact_evidence_id'))
    )
    op.create_index('ix_fact_evidence_document_chunk', 'fact_evidence', ['document_chunk_id'], unique=False)
    op.create_index('ix_fact_evidence_document_version', 'fact_evidence', ['document_version_id'], unique=False)
    op.create_index(op.f('ix_fact_evidence_fact_version_id'), 'fact_evidence', ['fact_version_id'], unique=False)
    op.create_table('receipt_claims',
        sa.Column('answer_receipt_id', sa.Uuid(), nullable=False),
        sa.Column('claim_index', sa.Integer(), nullable=False),
        sa.Column('claim_text', sa.Text(), nullable=False),
        sa.Column('claim_type', sa.Enum('interest_rate', 'fee', 'minimum_balance', 'eligibility_requirement', 'required_document', 'transaction_limit', 'policy_condition', 'product_feature', 'other', name='claim_type', native_enum=False, create_constraint=True), nullable=False),
        sa.Column('verification_status', sa.Enum('verified', 'conflicting', 'insufficient_evidence', 'rejected', name='claim_status', native_enum=False, create_constraint=True), nullable=False),
        sa.Column('fact_version_id', sa.Uuid(), nullable=True),
        sa.Column('verification_reason', sa.Text(), nullable=True),
        sa.Column('id', sa.Uuid(), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.CheckConstraint("verification_status <> 'verified' OR fact_version_id IS NOT NULL", name=op.f('ck_receipt_claims_verified_claim_fact')),
        sa.CheckConstraint('claim_index >= 0', name=op.f('ck_receipt_claims_claim_index_nonnegative')),
        sa.ForeignKeyConstraint(['answer_receipt_id'], ['answer_receipts.id'], name=op.f('fk_receipt_claims_answer_receipt_id_answer_receipts'), ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['fact_version_id'], ['fact_versions.id'], name=op.f('fk_receipt_claims_fact_version_id_fact_versions'), ondelete='RESTRICT'),
        sa.PrimaryKeyConstraint('id', name=op.f('pk_receipt_claims')),
        sa.UniqueConstraint('answer_receipt_id', 'claim_index', name=op.f('uq_receipt_claims_answer_receipt_id')),
        sa.UniqueConstraint('id', 'fact_version_id', name=op.f('uq_receipt_claims_id'))
    )
    op.create_index(op.f('ix_receipt_claims_fact_version_id'), 'receipt_claims', ['fact_version_id'], unique=False)
    op.create_table('receipt_claim_evidence',
        sa.Column('receipt_claim_id', sa.Uuid(), nullable=False),
        sa.Column('fact_evidence_id', sa.Uuid(), nullable=False),
        sa.Column('fact_version_id', sa.Uuid(), nullable=False),
        sa.ForeignKeyConstraint(['fact_evidence_id', 'fact_version_id'], ['fact_evidence.id', 'fact_evidence.fact_version_id'], name=op.f('fk_receipt_claim_evidence_fact_evidence_id_fact_evidence'), ondelete='RESTRICT'),
        sa.ForeignKeyConstraint(['receipt_claim_id', 'fact_version_id'], ['receipt_claims.id', 'receipt_claims.fact_version_id'], name=op.f('fk_receipt_claim_evidence_receipt_claim_id_receipt_claims'), ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('receipt_claim_id', 'fact_evidence_id', name=op.f('pk_receipt_claim_evidence'))
    )
    op.create_index('ix_receipt_claim_evidence_fact_evidence', 'receipt_claim_evidence', ['fact_evidence_id'], unique=False)
    _install_history_guards()


def downgrade() -> None:
    op.drop_table('receipt_claim_evidence')
    op.drop_table('receipt_claims')
    op.drop_table('fact_evidence')
    op.drop_table('document_chunks')
    op.drop_table('conflicts')
    op.drop_table('answer_receipts')
    op.drop_table('messages')
    op.drop_table('fact_versions')
    op.drop_table('document_versions')
    op.drop_table('crawl_jobs')
    op.drop_table('source_documents')
    op.drop_table('facts')
    op.drop_table('conversations')
    op.execute("DROP FUNCTION pramaan_check_source_excerpt()")
    op.execute("DROP FUNCTION pramaan_guard_history()")


def _install_history_guards() -> None:
    op.execute("""
        CREATE FUNCTION pramaan_guard_history() RETURNS trigger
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
    mutable_fields = {
        "document_versions": ("processing_status",),
        "document_chunks": ("embedding", "embedding_model", "embedding_version"),
        "facts": ("entity_name", "updated_at"),
        "fact_versions": ("verification_status", "verified_at", "superseded_at"),
        "conflicts": ("status", "resolved_at", "resolution_reason", "resolved_by", "updated_at"),
        "fact_evidence": (),
        "messages": (),
        "answer_receipts": (),
        "receipt_claims": (),
        "receipt_claim_evidence": (),
    }
    for table, fields in mutable_fields.items():
        arguments = ", ".join(repr(field) for field in fields)
        # Compare the JSON values after UPDATE so the generated search vector is present.
        op.execute(f"""
            CREATE TRIGGER guard_{table}_history AFTER UPDATE ON {table}
            FOR EACH ROW EXECUTE FUNCTION pramaan_guard_history({arguments})
        """)
    op.execute("""
        CREATE TRIGGER guard_ready_document_version AFTER UPDATE ON document_versions
        FOR EACH ROW WHEN (OLD.processing_status = 'ready' AND NEW.processing_status <> 'ready')
        EXECUTE FUNCTION pramaan_guard_history()
    """)
    op.execute("""
        CREATE FUNCTION pramaan_check_source_excerpt() RETURNS trigger
        LANGUAGE plpgsql AS $$
        DECLARE
            source_text text;
            excerpt text;
            linked_chunk document_chunks%ROWTYPE;
        BEGIN
            IF TG_TABLE_NAME = 'document_chunks' THEN
                excerpt := NEW.content;
            ELSE
                excerpt := NEW.supporting_passage;
            END IF;

            SELECT extracted_text INTO source_text
                FROM document_versions WHERE id = NEW.document_version_id;
            IF FOUND THEN
                IF NEW.start_offset IS NULL OR NEW.end_offset IS NULL THEN
                    IF strpos(source_text, excerpt) = 0 THEN
                        RAISE EXCEPTION USING ERRCODE = '23514', CONSTRAINT = TG_NAME,
                            MESSAGE = 'Excerpt is absent from the document version';
                    END IF;
                ELSIF NEW.end_offset > char_length(source_text)
                    OR substring(source_text FROM NEW.start_offset + 1
                                 FOR NEW.end_offset - NEW.start_offset) <> excerpt THEN
                    RAISE EXCEPTION USING ERRCODE = '23514', CONSTRAINT = TG_NAME,
                        MESSAGE = 'Excerpt does not match the document offsets';
                END IF;
            END IF;

            IF TG_TABLE_NAME = 'fact_evidence' THEN
                SELECT * INTO linked_chunk FROM document_chunks
                    WHERE id = NEW.document_chunk_id
                      AND document_version_id = NEW.document_version_id;
                IF FOUND AND (
                    strpos(linked_chunk.content, excerpt) = 0
                    OR NEW.start_offset < linked_chunk.start_offset
                    OR NEW.end_offset > linked_chunk.end_offset
                ) THEN
                    RAISE EXCEPTION USING ERRCODE = '23514', CONSTRAINT = TG_NAME,
                        MESSAGE = 'Evidence is outside the linked chunk';
                END IF;
            END IF;
            RETURN NEW;
        END;
        $$;
    """)
    for table in ("document_chunks", "fact_evidence"):
        op.execute(f"""
            CREATE TRIGGER check_{table}_excerpt AFTER INSERT ON {table}
            FOR EACH ROW EXECUTE FUNCTION pramaan_check_source_excerpt()
        """)
