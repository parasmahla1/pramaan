from uuid import UUID

from app.models.enums import ConflictStatus, ConflictType
from app.schemas.common import ReadSchema, UTCDateTime


class ConflictRead(ReadSchema):
    id: UUID
    fact_id: UUID
    first_fact_version_id: UUID
    second_fact_version_id: UUID
    conflict_type: ConflictType
    description: str
    status: ConflictStatus
    detected_at: UTCDateTime
    resolved_at: UTCDateTime | None
    resolution_reason: str | None
    created_at: UTCDateTime
    updated_at: UTCDateTime
