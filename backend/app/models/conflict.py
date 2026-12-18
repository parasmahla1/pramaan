from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING
from uuid import UUID

from sqlalchemy import (
    CheckConstraint, DateTime, ForeignKey, ForeignKeyConstraint, Index, Text, func, text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base
from app.models.enums import ConflictStatus, ConflictType
from app.models.mixins import UpdatedRecord, enum_column

if TYPE_CHECKING:
    from app.models.fact import Fact
    from app.models.fact_version import FactVersion


class Conflict(UpdatedRecord, Base):
    __tablename__ = "conflicts"
    __table_args__ = (
        ForeignKeyConstraint(
            ["first_fact_version_id", "fact_id"], ["fact_versions.id", "fact_versions.fact_id"],
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["second_fact_version_id", "fact_id"], ["fact_versions.id", "fact_versions.fact_id"],
            ondelete="RESTRICT",
        ),
        CheckConstraint("first_fact_version_id <> second_fact_version_id", name="distinct_versions"),
        CheckConstraint(
            "(status = 'unresolved' AND resolved_at IS NULL AND resolution_reason IS NULL "
            " AND resolved_by IS NULL) OR "
            "(status <> 'unresolved' AND resolved_at IS NOT NULL AND resolved_at >= detected_at "
            " AND resolution_reason IS NOT NULL AND resolved_by IS NOT NULL)",
            name="resolution_metadata",
        ),
        Index(
            "uq_conflicts_unordered_pair",
            text("least(first_fact_version_id, second_fact_version_id)"),
            text("greatest(first_fact_version_id, second_fact_version_id)"),
            unique=True,
        ),
        Index("ix_conflicts_unresolved", "detected_at", postgresql_where=text("status = 'unresolved'")),
        Index("ix_conflicts_first_version", "first_fact_version_id"),
        Index("ix_conflicts_second_version", "second_fact_version_id"),
    )

    fact_id: Mapped[UUID] = mapped_column(ForeignKey("facts.id", ondelete="RESTRICT"), index=True)
    first_fact_version_id: Mapped[UUID] = mapped_column()
    second_fact_version_id: Mapped[UUID] = mapped_column()
    conflict_type: Mapped[ConflictType] = mapped_column(enum_column(ConflictType, "conflict_type"))
    description: Mapped[str] = mapped_column(Text)
    status: Mapped[ConflictStatus] = mapped_column(
        enum_column(ConflictStatus, "conflict_status"), server_default=ConflictStatus.UNRESOLVED
    )
    detected_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    resolution_reason: Mapped[str | None] = mapped_column(Text)
    resolved_by: Mapped[str | None] = mapped_column(Text)

    fact: Mapped[Fact] = relationship()
    first_fact_version: Mapped[FactVersion] = relationship(
        foreign_keys=[first_fact_version_id, fact_id], viewonly=True
    )
    second_fact_version: Mapped[FactVersion] = relationship(
        foreign_keys=[second_fact_version_id, fact_id], viewonly=True
    )
