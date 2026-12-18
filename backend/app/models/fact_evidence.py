from __future__ import annotations

from typing import TYPE_CHECKING
from uuid import UUID

from sqlalchemy import (
    CheckConstraint, ForeignKey, ForeignKeyConstraint, Index, Text, UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base
from app.models.enums import EvidenceRole
from app.models.mixins import CreatedRecord, OFFSET_CHECK, enum_column

if TYPE_CHECKING:
    from app.models.document_chunk import DocumentChunk
    from app.models.document_version import DocumentVersion
    from app.models.fact_version import FactVersion


class FactEvidence(CreatedRecord, Base):
    __tablename__ = "fact_evidence"
    __table_args__ = (
        UniqueConstraint("id", "fact_version_id"),
        ForeignKeyConstraint(
            ["document_chunk_id", "document_version_id"],
            ["document_chunks.id", "document_chunks.document_version_id"],
            ondelete="RESTRICT",
        ),
        CheckConstraint("length(supporting_passage) > 0", name="passage_nonempty"),
        CheckConstraint("page_number > 0", name="page_number_positive"),
        CheckConstraint(OFFSET_CHECK, name="offset_range"),
        Index("ix_fact_evidence_document_version", "document_version_id"),
        Index("ix_fact_evidence_document_chunk", "document_chunk_id"),
    )

    fact_version_id: Mapped[UUID] = mapped_column(
        ForeignKey("fact_versions.id", ondelete="RESTRICT"), index=True
    )
    document_version_id: Mapped[UUID] = mapped_column(
        ForeignKey("document_versions.id", ondelete="RESTRICT")
    )
    document_chunk_id: Mapped[UUID | None]
    supporting_passage: Mapped[str] = mapped_column(Text)
    start_offset: Mapped[int | None]
    end_offset: Mapped[int | None]
    page_number: Mapped[int | None]
    section_heading: Mapped[str | None] = mapped_column(Text)
    evidence_hash: Mapped[str] = mapped_column(Text)
    evidence_role: Mapped[EvidenceRole] = mapped_column(enum_column(EvidenceRole, "evidence_role"))
    extraction_method: Mapped[str] = mapped_column(Text)

    fact_version: Mapped[FactVersion] = relationship(back_populates="evidence")
    document_version: Mapped[DocumentVersion] = relationship(back_populates="evidence")
    document_chunk: Mapped[DocumentChunk | None] = relationship(viewonly=True)
