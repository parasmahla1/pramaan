from __future__ import annotations

from typing import TYPE_CHECKING
from uuid import UUID

from pgvector.sqlalchemy import Vector
from sqlalchemy import CheckConstraint, Computed, ForeignKey, Index, Text, UniqueConstraint
from sqlalchemy.dialects.postgresql import TSVECTOR
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base
from app.models.mixins import CreatedRecord, OFFSET_CHECK

if TYPE_CHECKING:
    from app.models.document_version import DocumentVersion


class DocumentChunk(CreatedRecord, Base):
    __tablename__ = "document_chunks"
    __table_args__ = (
        UniqueConstraint("document_version_id", "chunk_index"),
        UniqueConstraint("id", "document_version_id"),
        CheckConstraint("chunk_index >= 0", name="chunk_index_nonnegative"),
        CheckConstraint("page_number > 0", name="page_number_positive"),
        CheckConstraint(OFFSET_CHECK, name="offset_range"),
        CheckConstraint("token_count >= 0", name="token_count_nonnegative"),
        CheckConstraint("length(content) > 0", name="content_nonempty"),
        CheckConstraint(
            "(embedding IS NULL AND embedding_model IS NULL AND embedding_version IS NULL) OR "
            "(embedding IS NOT NULL AND embedding_model IS NOT NULL AND embedding_version IS NOT NULL)",
            name="embedding_identity",
        ),
        Index("ix_document_chunks_search_vector", "search_vector", postgresql_using="gin"),
    )

    document_version_id: Mapped[UUID] = mapped_column(
        ForeignKey("document_versions.id", ondelete="RESTRICT")
    )
    chunk_index: Mapped[int]
    content: Mapped[str] = mapped_column(Text)
    section_heading: Mapped[str | None] = mapped_column(Text)
    page_number: Mapped[int | None]
    start_offset: Mapped[int | None]
    end_offset: Mapped[int | None]
    token_count: Mapped[int | None]
    content_hash: Mapped[str] = mapped_column(Text)
    embedding: Mapped[list[float] | None] = mapped_column(Vector())
    embedding_model: Mapped[str | None] = mapped_column(Text)
    embedding_version: Mapped[str | None] = mapped_column(Text)
    search_vector: Mapped[str] = mapped_column(
        TSVECTOR,
        Computed(
            "to_tsvector('simple'::regconfig, coalesce(section_heading, '') || ' ' || content)",
            persisted=True,
        ),
    )

    document_version: Mapped[DocumentVersion] = relationship(back_populates="chunks")
