from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import TYPE_CHECKING, Any
from uuid import UUID

from sqlalchemy import (
    CheckConstraint, DateTime, ForeignKey, Index, Numeric, String, Text, UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base
from app.models.enums import FactVerificationStatus, ValueType
from app.models.mixins import CreatedRecord, enum_column

if TYPE_CHECKING:
    from app.models.fact import Fact
    from app.models.fact_evidence import FactEvidence


class FactVersion(CreatedRecord, Base):
    __tablename__ = "fact_versions"
    __table_args__ = (
        UniqueConstraint("fact_id", "version_number"),
        UniqueConstraint("id", "fact_id"),
        CheckConstraint("version_number > 0", name="positive_version_number"),
        CheckConstraint("effective_until >= effective_from", name="effective_range"),
        CheckConstraint("numeric_max >= numeric_min", name="numeric_range"),
        CheckConstraint(
            "CAST(numeric_value AS text) NOT IN ('NaN', 'Infinity', '-Infinity') AND "
            "CAST(numeric_min AS text) NOT IN ('NaN', 'Infinity', '-Infinity') AND "
            "CAST(numeric_max AS text) NOT IN ('NaN', 'Infinity', '-Infinity')",
            name="finite_numeric_values",
        ),
        CheckConstraint(
            "(numeric_value IS NOT NULL) = (value_type = 'numeric') AND "
            "(numeric_min IS NOT NULL) = (value_type = 'range') AND "
            "(numeric_max IS NOT NULL) = (value_type = 'range') AND "
            "(text_value IS NOT NULL) = (value_type = 'text') AND "
            "(boolean_value IS NOT NULL) = (value_type = 'boolean')",
            name="typed_value",
        ),
        CheckConstraint("currency ~ '^[A-Z]{3}$'", name="currency_code"),
        CheckConstraint("jsonb_typeof(conditions) = 'object'", name="conditions_object"),
        CheckConstraint(
            "jsonb_typeof(extraction_metadata) = 'object'", name="extraction_metadata_object"
        ),
        CheckConstraint(
            "(verification_status <> 'verified' OR verified_at IS NOT NULL) AND "
            "(verification_status = 'superseded') = (superseded_at IS NOT NULL)",
            name="verification_times",
        ),
        Index("ix_fact_versions_verification_status", "verification_status"),
        Index("ix_fact_versions_validity", "fact_id", "effective_from", "effective_until"),
    )

    fact_id: Mapped[UUID] = mapped_column(ForeignKey("facts.id", ondelete="RESTRICT"))
    version_number: Mapped[int]
    value_type: Mapped[ValueType] = mapped_column(enum_column(ValueType, "value_type"))
    numeric_value: Mapped[Decimal | None] = mapped_column(Numeric)
    numeric_min: Mapped[Decimal | None] = mapped_column(Numeric)
    numeric_max: Mapped[Decimal | None] = mapped_column(Numeric)
    text_value: Mapped[str | None] = mapped_column(Text)
    boolean_value: Mapped[bool | None]
    unit: Mapped[str | None] = mapped_column(Text)
    currency: Mapped[str | None] = mapped_column(String(3))
    conditions: Mapped[dict[str, Any]] = mapped_column(JSONB, server_default="{}")
    effective_from: Mapped[date | None]
    effective_until: Mapped[date | None]
    verification_status: Mapped[FactVerificationStatus] = mapped_column(
        enum_column(FactVerificationStatus, "fact_verification_status"),
        server_default=FactVerificationStatus.UNVERIFIED,
    )
    extraction_metadata: Mapped[dict[str, Any]] = mapped_column(JSONB, server_default="{}")
    verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    superseded_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    fact: Mapped[Fact] = relationship(back_populates="versions")
    evidence: Mapped[list[FactEvidence]] = relationship(
        back_populates="fact_version", passive_deletes="all"
    )
