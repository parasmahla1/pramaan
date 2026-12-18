from uuid import UUID

from pydantic import Field

from app.models.enums import CrawlErrorCode, CrawlErrorMessage, CrawlJobType, CrawlStatus
from app.schemas.common import ReadSchema, UTCDateTime


class CrawlJobRead(ReadSchema):
    id: UUID
    source_document_id: UUID | None
    job_type: CrawlJobType
    status: CrawlStatus
    scheduled_at: UTCDateTime
    started_at: UTCDateTime | None
    completed_at: UTCDateTime | None
    attempt_count: int = Field(ge=0)
    http_status: int | None = Field(ge=100, le=599)
    error_code: CrawlErrorCode | None
    error_message: CrawlErrorMessage | None
    created_at: UTCDateTime
    updated_at: UTCDateTime
