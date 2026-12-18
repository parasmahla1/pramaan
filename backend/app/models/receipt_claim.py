from __future__ import annotations

from typing import TYPE_CHECKING
from uuid import UUID

from sqlalchemy import (
    CheckConstraint, ForeignKey, ForeignKeyConstraint, Index, Text, UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base
from app.models.enums import ClaimStatus, FactType
from app.models.mixins import CreatedRecord, enum_column

if TYPE_CHECKING:
    from app.models.answer_receipt import AnswerReceipt
    from app.models.fact_evidence import FactEvidence
    from app.models.fact_version import FactVersion


class ReceiptClaim(CreatedRecord, Base):
    __tablename__ = "receipt_claims"
    __table_args__ = (
        UniqueConstraint("answer_receipt_id", "claim_index"),
        UniqueConstraint("id", "fact_version_id"),
        CheckConstraint("claim_index >= 0", name="claim_index_nonnegative"),
        CheckConstraint(
            "verification_status <> 'verified' OR fact_version_id IS NOT NULL",
            name="verified_claim_fact",
        ),
    )

    answer_receipt_id: Mapped[UUID] = mapped_column(
        ForeignKey("answer_receipts.id", ondelete="CASCADE")
    )
    claim_index: Mapped[int]
    claim_text: Mapped[str] = mapped_column(Text)
    claim_type: Mapped[FactType] = mapped_column(enum_column(FactType, "claim_type"))
    verification_status: Mapped[ClaimStatus] = mapped_column(enum_column(ClaimStatus, "claim_status"))
    fact_version_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("fact_versions.id", ondelete="RESTRICT"), index=True
    )
    verification_reason: Mapped[str | None] = mapped_column(Text)

    answer_receipt: Mapped[AnswerReceipt] = relationship(back_populates="claims")
    fact_version: Mapped[FactVersion | None] = relationship()
    evidence_links: Mapped[list[ReceiptClaimEvidence]] = relationship(
        back_populates="receipt_claim", passive_deletes="all"
    )


class ReceiptClaimEvidence(Base):
    __tablename__ = "receipt_claim_evidence"
    __table_args__ = (
        ForeignKeyConstraint(
            ["receipt_claim_id", "fact_version_id"], ["receipt_claims.id", "receipt_claims.fact_version_id"],
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["fact_evidence_id", "fact_version_id"], ["fact_evidence.id", "fact_evidence.fact_version_id"],
            ondelete="RESTRICT",
        ),
        Index("ix_receipt_claim_evidence_fact_evidence", "fact_evidence_id"),
    )

    receipt_claim_id: Mapped[UUID] = mapped_column(primary_key=True)
    fact_evidence_id: Mapped[UUID] = mapped_column(primary_key=True)
    fact_version_id: Mapped[UUID]

    receipt_claim: Mapped[ReceiptClaim] = relationship(back_populates="evidence_links")
    fact_evidence: Mapped[FactEvidence] = relationship(viewonly=True)
