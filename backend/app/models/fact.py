from __future__ import annotations

from typing import TYPE_CHECKING, Any

from sqlalchemy import CheckConstraint, Text, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base
from app.models.enums import FactType
from app.models.mixins import UpdatedRecord, enum_column

if TYPE_CHECKING:
    from app.models.fact_version import FactVersion


class Fact(UpdatedRecord, Base):
    __tablename__ = "facts"
    __table_args__ = (
        UniqueConstraint("fact_type", "entity_key", "attribute", "scope_key", name="uq_fact_identity"),
        CheckConstraint(
            "length(btrim(entity_key)) > 0 AND length(btrim(attribute)) > 0 "
            "AND length(btrim(scope_key)) > 0",
            name="identity_nonempty",
        ),
        CheckConstraint("jsonb_typeof(applicability) = 'object'", name="applicability_object"),
    )

    fact_type: Mapped[FactType] = mapped_column(enum_column(FactType, "fact_type"))
    entity_key: Mapped[str] = mapped_column(Text)
    entity_name: Mapped[str] = mapped_column(Text)
    attribute: Mapped[str] = mapped_column(Text)
    scope_key: Mapped[str] = mapped_column(Text)
    applicability: Mapped[dict[str, Any]] = mapped_column(JSONB, server_default="{}")

    versions: Mapped[list[FactVersion]] = relationship(
        back_populates="fact", passive_deletes="all", order_by="FactVersion.version_number"
    )
