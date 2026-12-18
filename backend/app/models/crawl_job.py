from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING
from uuid import UUID

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Index, func
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base
from app.models.enums import CrawlErrorCode, CrawlErrorMessage, CrawlJobType, CrawlStatus
from app.models.mixins import UpdatedRecord, enum_column

if TYPE_CHECKING:
    from app.models.source_document import SourceDocument


class CrawlJob(UpdatedRecord, Base):
    __tablename__ = "crawl_jobs"
    __table_args__ = (
        CheckConstraint("attempt_count >= 0", name="attempt_count_nonnegative"),
        CheckConstraint("http_status BETWEEN 100 AND 599", name="http_status_range"),
        CheckConstraint(
            "completed_at IS NULL OR (started_at IS NOT NULL AND completed_at >= started_at)",
            name="job_times",
        ),
        Index("ix_crawl_jobs_status_scheduled", "status", "scheduled_at"),
    )

    source_document_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("source_documents.id", ondelete="SET NULL"), index=True
    )
    job_type: Mapped[CrawlJobType] = mapped_column(enum_column(CrawlJobType, "crawl_job_type"))
    status: Mapped[CrawlStatus] = mapped_column(
        enum_column(CrawlStatus, "crawl_status"), server_default=CrawlStatus.QUEUED
    )
    scheduled_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    attempt_count: Mapped[int] = mapped_column(server_default="0")
    http_status: Mapped[int | None]
    error_code: Mapped[CrawlErrorCode | None] = mapped_column(enum_column(CrawlErrorCode, "error_code"))
    error_message: Mapped[CrawlErrorMessage | None] = mapped_column(
        enum_column(CrawlErrorMessage, "error_message")
    )

    source_document: Mapped[SourceDocument | None] = relationship(back_populates="crawl_jobs")
