from uuid import UUID

from pydantic import Field

from app.models.enums import EvidenceRole
from app.schemas.common import SourceLocation, UTCDateTime


class FactEvidenceRead(SourceLocation):
    id: UUID
    fact_version_id: UUID
    document_version_id: UUID
    document_chunk_id: UUID | None
    supporting_passage: str = Field(min_length=1)
    evidence_hash: str
    evidence_role: EvidenceRole
    created_at: UTCDateTime
