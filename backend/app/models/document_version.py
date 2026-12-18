from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING
from uuid import UUID

from sqlalchemy import (
    CheckConstraint, DateTime, ForeignKey, Index, Select, String, Text, UniqueConstraint,
    BigInteger, func, select, text,
)
from sqlalchemy.orm import Mapped, Session, mapped_column, relationship

from app.db.base import Base
from app.models.enums import ProcessingStatus
from app.models.mixins import CreatedRecord, enum_column
from app.models.source_document import SourceDocument

if TYPE_CHECKING:
    from app.models.document_chunk import DocumentChunk
    from app.models.fact_evidence import FactEvidence


class DocumentVersion(CreatedRecord, Base):
    __tablename__ = "document_versions"
    __table_args__ = (
        UniqueConstraint("source_document_id", "version_number"),
        CheckConstraint("version_number > 0", name="positive_version_number"),
        CheckConstraint(
            "acquisition_method IN ('live_crawl', 'authorized_file_import')",
            name="acquisition_method",
        ),
        CheckConstraint("http_status BETWEEN 100 AND 599", name="http_status_range"),
        CheckConstraint(
            "((content_hash IS NULL AND extracted_text IS NULL AND extractor_version IS NULL) "
            "OR (content_hash IS NOT NULL AND extracted_text IS NOT NULL AND extractor_version IS NOT NULL)) "
            "AND (processing_status <> 'ready' OR extracted_text IS NOT NULL) "
            "AND (extracted_text IS NOT NULL OR raw_sha256 IS NOT NULL)",
            name="extraction_state",
        ),
        CheckConstraint(
            "(raw_sha256 IS NULL AND raw_size IS NULL AND final_url IS NULL) OR "
            "(raw_sha256 IS NOT NULL AND raw_sha256 ~ '^[0-9a-f]{64}$' AND raw_size > 0 "
            "AND raw_size IS NOT NULL AND final_url IS NOT NULL AND storage_uri IS NOT NULL)",
            name="raw_archive",
        ),
        Index("ix_document_versions_source_hash", "source_document_id", "content_hash"),
        Index(
            "ix_document_versions_ready", "source_document_id", "version_number",
            postgresql_where=text("processing_status = 'ready'"),
        ),
    )

    source_document_id: Mapped[UUID] = mapped_column(
        ForeignKey("source_documents.id", ondelete="RESTRICT")
    )
    version_number: Mapped[int]
    content_hash: Mapped[str | None] = mapped_column(Text)
    extracted_text: Mapped[str | None] = mapped_column(Text)
    storage_uri: Mapped[str | None] = mapped_column(Text)
    http_status: Mapped[int | None]
    content_type: Mapped[str | None] = mapped_column(Text)
    extractor_version: Mapped[str | None] = mapped_column(Text)
    processing_status: Mapped[ProcessingStatus] = mapped_column(
        enum_column(ProcessingStatus, "processing_status"),
        server_default=ProcessingStatus.PENDING,
    )
    crawled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    acquisition_method: Mapped[str] = mapped_column(
        String(32), nullable=False, server_default="live_crawl"
    )
    acquired_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    acquisition_source_url: Mapped[str | None] = mapped_column(Text)
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    raw_sha256: Mapped[str | None] = mapped_column(Text)
    raw_size: Mapped[int | None] = mapped_column(BigInteger)
    final_url: Mapped[str | None] = mapped_column(Text)
    canonical_hint: Mapped[str | None] = mapped_column(Text)

    source_document: Mapped[SourceDocument] = relationship(back_populates="versions")
    chunks: Mapped[list[DocumentChunk]] = relationship(
        back_populates="document_version", passive_deletes="all",
        order_by="DocumentChunk.chunk_index",
    )
    evidence: Mapped[list[FactEvidence]] = relationship(
        back_populates="document_version", passive_deletes="all"
    )

    @classmethod
    def current(cls, source_document_id: UUID) -> Select[tuple[DocumentVersion]]:
        return (
            select(cls)
            .where(
                cls.source_document_id == source_document_id,
                cls.processing_status == ProcessingStatus.READY,
            )
            .order_by(cls.version_number.desc())
            .limit(1)
        )

    @classmethod
    def next_version_number(cls, session: Session, source_document_id: UUID) -> int:
        """Reserve allocation order until the caller's transaction ends."""
        session.execute(
            select(SourceDocument.id)
            .where(SourceDocument.id == source_document_id)
            .with_for_update()
        ).scalar_one()
        session.flush()
        latest = session.scalar(
            select(func.max(cls.version_number)).where(
                cls.source_document_id == source_document_id
            )
        )
        return (latest or 0) + 1
