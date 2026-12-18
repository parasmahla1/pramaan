from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING
from uuid import UUID

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Index, Text, Uuid, func, text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base
from app.ingestion.contracts import Failure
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
        Index(
            "uq_crawl_jobs_active_source", "source_document_id", unique=True,
            postgresql_where=text("status IN ('queued', 'running') AND source_document_id IS NOT NULL"),
        ),
        Index(
            "ix_crawl_jobs_lease", "lease_expires_at",
            postgresql_where=text("status = 'running'"),
        ),
        CheckConstraint("priority BETWEEN 1 AND 100 AND discovery_depth >= 0", name="frontier_rank"),
        CheckConstraint("retry_count >= 0", name="retry_count_nonnegative"),
        CheckConstraint(
            "(lease_expires_at IS NULL) = (worker_id IS NULL) AND "
            "(worker_id IS NULL OR status = 'running')",
            name="worker_lease",
        ),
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

    priority: Mapped[int] = mapped_column(server_default="50")
    discovery_depth: Mapped[int] = mapped_column(server_default="0")
    retry_count: Mapped[int] = mapped_column(server_default="0")
    lease_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    worker_id: Mapped[UUID | None] = mapped_column(Uuid)
    failure_category: Mapped[Failure | None] = mapped_column(enum_column(Failure, "failure_category"))
    failure_message: Mapped[str | None] = mapped_column(Text)

    source_document: Mapped[SourceDocument | None] = relationship(back_populates="crawl_jobs")
