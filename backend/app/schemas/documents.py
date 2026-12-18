from uuid import UUID

from pydantic import Field

from app.models.enums import DocumentType, ProcessingStatus, SourceStatus
from app.schemas.common import ReadSchema, SourceLocation, UTCDateTime


class SourceDocumentRead(ReadSchema):
    id: UUID
    canonical_url: str
    original_url: str
    title: str | None
    document_type: DocumentType
    source_authority: str | None
    status: SourceStatus
    last_crawled_at: UTCDateTime | None
    last_successful_crawl_at: UTCDateTime | None
    created_at: UTCDateTime
    updated_at: UTCDateTime


class DocumentVersionRead(ReadSchema):
    id: UUID
    source_document_id: UUID
    version_number: int = Field(gt=0)
    content_hash: str | None
    raw_sha256: str | None
    raw_size: int | None
    final_url: str | None
    acquisition_method: str
    acquired_at: UTCDateTime
    acquisition_source_url: str | None
    processing_status: ProcessingStatus
    crawled_at: UTCDateTime | None
    published_at: UTCDateTime | None
    created_at: UTCDateTime


class DocumentChunkRead(SourceLocation):
    id: UUID
    document_version_id: UUID
    chunk_index: int = Field(ge=0)
    content: str = Field(min_length=1)
    token_count: int | None = Field(ge=0)
    content_hash: str
    created_at: UTCDateTime
