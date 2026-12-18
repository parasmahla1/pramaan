from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING
from uuid import UUID, uuid4

from sqlalchemy import CheckConstraint, DateTime, String, Uuid
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base
from app.models.enums import ConversationStatus
from app.models.mixins import UpdatedRecord, enum_column

if TYPE_CHECKING:
    from app.models.message import Message


class Conversation(UpdatedRecord, Base):
    __tablename__ = "conversations"
    __table_args__ = (CheckConstraint("expires_at >= created_at", name="expiry_time"),)

    session_id: Mapped[UUID] = mapped_column(Uuid, unique=True, default=uuid4)
    language: Mapped[str] = mapped_column(String(35))
    status: Mapped[ConversationStatus] = mapped_column(
        enum_column(ConversationStatus, "conversation_status"),
        server_default=ConversationStatus.ACTIVE,
    )
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), index=True)

    messages: Mapped[list[Message]] = relationship(
        back_populates="conversation", passive_deletes="all",
        order_by="(Message.created_at, Message.id)",
    )
