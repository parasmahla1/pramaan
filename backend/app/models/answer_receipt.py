from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING
from uuid import UUID

from sqlalchemy import CheckConstraint, DateTime, ForeignKeyConstraint, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base
from app.models.enums import MessageRole, ReceiptStatus
from app.models.mixins import CreatedRecord, enum_column

if TYPE_CHECKING:
    from app.models.message import Message
    from app.models.receipt_claim import ReceiptClaim


class AnswerReceipt(CreatedRecord, Base):
    __tablename__ = "answer_receipts"
    __table_args__ = (
        ForeignKeyConstraint(
            ["message_id", "message_role"], ["messages.id", "messages.role"], ondelete="CASCADE"
        ),
        CheckConstraint("message_role = 'assistant'", name="assistant_message"),
        CheckConstraint("checked_at >= generated_at", name="verification_time"),
    )

    message_id: Mapped[UUID] = mapped_column(unique=True)
    message_role: Mapped[MessageRole] = mapped_column(
        enum_column(MessageRole, "receipt_message_role"), server_default=MessageRole.ASSISTANT
    )
    overall_status: Mapped[ReceiptStatus] = mapped_column(enum_column(ReceiptStatus, "receipt_status"))
    model_identifier: Mapped[str] = mapped_column(Text)
    verification_pipeline_version: Mapped[str] = mapped_column(Text)
    generated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    checked_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))

    message: Mapped[Message] = relationship(back_populates="answer_receipt")
    claims: Mapped[list[ReceiptClaim]] = relationship(
        back_populates="answer_receipt", passive_deletes="all", order_by="ReceiptClaim.claim_index"
    )
