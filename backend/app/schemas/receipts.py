from uuid import UUID

from pydantic import Field

from app.models.enums import ClaimStatus, FactType, ReceiptStatus
from app.schemas.common import ReadSchema, UTCDateTime


class AnswerReceiptRead(ReadSchema):
    id: UUID
    message_id: UUID
    overall_status: ReceiptStatus
    model_identifier: str
    verification_pipeline_version: str
    generated_at: UTCDateTime
    checked_at: UTCDateTime
    created_at: UTCDateTime


class ReceiptClaimRead(ReadSchema):
    id: UUID
    answer_receipt_id: UUID
    claim_index: int = Field(ge=0)
    claim_text: str
    claim_type: FactType
    verification_status: ClaimStatus
    fact_version_id: UUID | None
    verification_reason: str | None
    created_at: UTCDateTime


class ReceiptClaimEvidenceRead(ReadSchema):
    receipt_claim_id: UUID
    fact_evidence_id: UUID
    fact_version_id: UUID
