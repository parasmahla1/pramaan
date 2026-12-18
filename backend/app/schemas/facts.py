from datetime import date
from decimal import Decimal
from typing import Any
from uuid import UUID

from pydantic import Field, model_validator

from app.models.enums import FactType, FactVerificationStatus, ValueType
from app.schemas.common import ReadSchema, UTCDateTime


class FactRead(ReadSchema):
    id: UUID
    fact_type: FactType
    entity_key: str
    entity_name: str
    attribute: str
    scope_key: str
    applicability: dict[str, Any]
    created_at: UTCDateTime
    updated_at: UTCDateTime


class FactValue(ReadSchema):
    value_type: ValueType
    numeric_value: Decimal | None = Field(default=None, allow_inf_nan=False)
    numeric_min: Decimal | None = Field(default=None, allow_inf_nan=False)
    numeric_max: Decimal | None = Field(default=None, allow_inf_nan=False)
    text_value: str | None = None
    boolean_value: bool | None = None
    unit: str | None = None
    currency: str | None = Field(default=None, pattern=r"^[A-Z]{3}$")
    conditions: dict[str, Any] = Field(default_factory=dict)
    effective_from: date | None = None
    effective_until: date | None = None

    @model_validator(mode="after")
    def validate_value(self) -> "FactValue":
        supplied = {
            field for field in ("numeric_value", "numeric_min", "numeric_max", "text_value", "boolean_value")
            if getattr(self, field) is not None
        }
        expected = {
            ValueType.NUMERIC: {"numeric_value"},
            ValueType.RANGE: {"numeric_min", "numeric_max"},
            ValueType.TEXT: {"text_value"},
            ValueType.BOOLEAN: {"boolean_value"},
            ValueType.UNKNOWN: set(),
        }
        if supplied != expected[self.value_type]:
            raise ValueError("value fields must match value_type")
        if (
            self.numeric_min is not None and self.numeric_max is not None
            and self.numeric_max < self.numeric_min
        ):
            raise ValueError("numeric_max must be at least numeric_min")
        if (
            self.effective_from is not None and self.effective_until is not None
            and self.effective_until < self.effective_from
        ):
            raise ValueError("effective_until must be on or after effective_from")
        return self


class FactVersionRead(FactValue):
    id: UUID
    fact_id: UUID
    version_number: int = Field(gt=0)
    verification_status: FactVerificationStatus
    created_at: UTCDateTime
    verified_at: UTCDateTime | None
    superseded_at: UTCDateTime | None


class FactVersionCreate(FactValue):
    """Internal data from an extraction writer before verification."""

    fact_id: UUID
    version_number: int = Field(gt=0)
    extraction_metadata: dict[str, Any] = Field(default_factory=dict)
