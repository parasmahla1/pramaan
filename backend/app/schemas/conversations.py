from uuid import UUID

from pydantic import Field

from app.models.enums import ConversationStatus, MessageRole
from app.schemas.common import ReadSchema, UTCDateTime


class ConversationRead(ReadSchema):
    id: UUID
    language: str = Field(min_length=1, max_length=35)
    status: ConversationStatus
    created_at: UTCDateTime
    updated_at: UTCDateTime
    expires_at: UTCDateTime | None


class MessageRead(ReadSchema):
    id: UUID
    conversation_id: UUID
    role: MessageRole
    content: str
    language: str = Field(min_length=1, max_length=35)
    created_at: UTCDateTime
