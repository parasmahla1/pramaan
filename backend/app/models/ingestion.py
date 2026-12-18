from datetime import datetime
from uuid import UUID

from sqlalchemy import BigInteger, Boolean, DateTime, ForeignKey, Index, String, Text, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.ingestion.contracts import Change, DiscoveryMethod, Failure
from app.models.mixins import CreatedRecord, enum_column


class URLDiscoveryRecord(CreatedRecord, Base):
    __tablename__ = "url_discovery_records"
    __table_args__ = (
        UniqueConstraint("source_document_id", "method", "discovery_source_url"),
        Index("ix_url_discovery_provider", "method", "discovery_source_url"),
    )

    source_document_id: Mapped[UUID] = mapped_column(ForeignKey("source_documents.id", ondelete="RESTRICT"))
    method: Mapped[DiscoveryMethod] = mapped_column(enum_column(DiscoveryMethod, "method"))
    discovery_source_url: Mapped[str] = mapped_column(Text)
    parent_url: Mapped[str | None] = mapped_column(Text)
    depth: Mapped[int]
    category: Mapped[str] = mapped_column(Text)
    priority: Mapped[int]
    anchor: Mapped[str | None] = mapped_column(Text)
    description: Mapped[str | None] = mapped_column(Text)
    preferred: Mapped[bool] = mapped_column(Boolean)
    source_last_modified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    first_discovered_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    last_discovered_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    removed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class DiscoveryFetch(CreatedRecord, Base):
    __tablename__ = "discovery_fetches"
    __table_args__ = (Index("ix_discovery_fetches_resource", "requested_url", "created_at"),)

    method: Mapped[DiscoveryMethod] = mapped_column(enum_column(DiscoveryMethod, "method"))
    requested_url: Mapped[str] = mapped_column(Text)
    final_url: Mapped[str] = mapped_column(Text)
    normalized_url: Mapped[str | None] = mapped_column(Text)
    request_method: Mapped[str] = mapped_column(String(8), default="GET", server_default="GET")
    redirected: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    response_headers: Mapped[dict[str, str]] = mapped_column(
        JSONB, default=dict, server_default="{}"
    )
    response_message: Mapped[str | None] = mapped_column(Text)
    parent_url: Mapped[str | None] = mapped_column(Text)
    http_status: Mapped[int | None]
    content_type: Mapped[str | None] = mapped_column(Text)
    failure: Mapped[Failure | None] = mapped_column(enum_column(Failure, "failure"))
    sha256: Mapped[str | None] = mapped_column(Text)
    storage_uri: Mapped[str | None] = mapped_column(Text)
    size: Mapped[int | None] = mapped_column(BigInteger)
    duration_ms: Mapped[int]
    fetched_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    retry_after: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    added: Mapped[int] = mapped_column(server_default="0")
    removed: Mapped[int] = mapped_column(server_default="0")
    modified: Mapped[int] = mapped_column(server_default="0")
    complete: Mapped[bool] = mapped_column(Boolean, server_default="false")


class CrawlAttempt(CreatedRecord, Base):
    __tablename__ = "crawl_attempts"
    __table_args__ = (UniqueConstraint("crawl_job_id", "number"),)

    crawl_job_id: Mapped[UUID] = mapped_column(ForeignKey("crawl_jobs.id", ondelete="RESTRICT"))
    number: Mapped[int]
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    requested_url: Mapped[str | None] = mapped_column(Text)
    normalized_url: Mapped[str | None] = mapped_column(Text)
    request_method: Mapped[str] = mapped_column(String(8), default="GET", server_default="GET")
    redirected: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    response_headers: Mapped[dict[str, str]] = mapped_column(
        JSONB, default=dict, server_default="{}"
    )
    content_type: Mapped[str | None] = mapped_column(Text)
    response_message: Mapped[str | None] = mapped_column(Text)
    failure_message: Mapped[str | None] = mapped_column(Text)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    duration_ms: Mapped[int | None]
    http_status: Mapped[int | None]
    failure: Mapped[Failure | None] = mapped_column(enum_column(Failure, "failure"))
    final_url: Mapped[str | None] = mapped_column(Text)
    retry_after: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    change: Mapped[Change | None] = mapped_column(enum_column(Change, "change"))
    archive_ref: Mapped[str | None] = mapped_column(Text)
    archive_size: Mapped[int | None] = mapped_column(BigInteger)
    archive_reused: Mapped[bool | None]
    version_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("document_versions.id", ondelete="RESTRICT"), index=True
    )
