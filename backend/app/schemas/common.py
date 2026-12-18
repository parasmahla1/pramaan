from datetime import timezone
from typing import Annotated

from pydantic import AfterValidator, AwareDatetime, BaseModel, ConfigDict, Field, model_validator

UTCDateTime = Annotated[AwareDatetime, AfterValidator(lambda value: value.astimezone(timezone.utc))]


class ReadSchema(BaseModel):
    model_config = ConfigDict(from_attributes=True)


class SourceLocation(ReadSchema):
    start_offset: int | None = Field(default=None, ge=0)
    end_offset: int | None = Field(default=None, gt=0)
    page_number: int | None = Field(default=None, gt=0)
    section_heading: str | None = None

    @model_validator(mode="after")
    def validate_offsets(self) -> "SourceLocation":
        if (self.start_offset is None) != (self.end_offset is None):
            raise ValueError("source offsets must both be set or both be absent")
        if (
            self.start_offset is not None and self.end_offset is not None
            and self.end_offset <= self.start_offset
        ):
            raise ValueError("end_offset must be greater than start_offset")
        return self
