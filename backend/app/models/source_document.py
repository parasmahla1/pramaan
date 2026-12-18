from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy import CheckConstraint, DateTime, Index, Text, text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base
from app.models.enums import DocumentType, SourceStatus
from app.models.mixins import UpdatedRecord, enum_column

if TYPE_CHECKING:
    from app.models.crawl_job import CrawlJob
    from app.models.document_version import DocumentVersion


class SourceDocument(UpdatedRecord, Base):
    __tablename__ = "source_documents"
    __table_args__ = (
        Index("ix_source_documents_refresh", text("coalesce(last_crawled_at, created_at)")),
        CheckConstraint(
            "last_successful_crawl_at IS NULL OR "
            "(last_crawled_at IS NOT NULL AND last_successful_crawl_at <= last_crawled_at)",
            name="crawl_times",
        ),
    )

    canonical_url: Mapped[str] = mapped_column(Text, unique=True)
    original_url: Mapped[str] = mapped_column(Text)
    title: Mapped[str | None] = mapped_column(Text)
    document_type: Mapped[DocumentType] = mapped_column(
        enum_column(DocumentType, "document_type")
    )
    source_authority: Mapped[str | None] = mapped_column(Text)
    status: Mapped[SourceStatus] = mapped_column(
        enum_column(SourceStatus, "source_status"), server_default=SourceStatus.DISCOVERED
    )
    last_crawled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_successful_crawl_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    etag: Mapped[str | None] = mapped_column(Text)
    last_modified: Mapped[str | None] = mapped_column(Text)
    validator_url: Mapped[str | None] = mapped_column(Text)

    versions: Mapped[list[DocumentVersion]] = relationship(
        back_populates="source_document", passive_deletes="all",
        order_by="DocumentVersion.version_number",
    )
    crawl_jobs: Mapped[list[CrawlJob]] = relationship(
        back_populates="source_document", passive_deletes="all"
    )
