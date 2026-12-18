from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING
from uuid import UUID

from sqlalchemy import DateTime, ForeignKey, Index, String, Text, UniqueConstraint, func
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base
from app.models.enums import MessageRole
from app.models.mixins import CreatedRecord, enum_column

if TYPE_CHECKING:
    from app.models.answer_receipt import AnswerReceipt
    from app.models.conversation import Conversation


class Message(CreatedRecord, Base):
    __tablename__ = "messages"
    __table_args__ = (
        UniqueConstraint("id", "role"),
        Index("ix_messages_chronology", "conversation_id", "created_at", "id"),
    )

    conversation_id: Mapped[UUID] = mapped_column(
        ForeignKey("conversations.id", ondelete="CASCADE")
    )
    role: Mapped[MessageRole] = mapped_column(enum_column(MessageRole, "message_role"))
    content: Mapped[str] = mapped_column(Text)
    language: Mapped[str] = mapped_column(String(35))
    # Capture insertion time independently for messages inserted in one transaction.
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.clock_timestamp())

    conversation: Mapped[Conversation] = relationship(back_populates="messages")
    answer_receipt: Mapped[AnswerReceipt | None] = relationship(
        back_populates="message", passive_deletes="all"
    )
