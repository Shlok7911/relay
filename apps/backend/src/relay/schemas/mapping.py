"""Mapping inputs and suggestions.

``confidence`` orders suggestions and sets the review band. It is not a
calibrated probability and it never confirms a mapping.
"""

from enum import Enum
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

HIGH_BAND_MIN = 0.9
MEDIUM_BAND_MIN = 0.6


class ReviewBand(str, Enum):
    HIGH = "high"
    MEDIUM = "medium"
    LOW = "low"


class Disposition(str, Enum):
    MAP = "map"
    CUSTOM = "custom"
    IGNORE = "ignore"


def band_for(confidence: float) -> ReviewBand:
    if confidence >= HIGH_BAND_MIN:
        return ReviewBand.HIGH
    if confidence >= MEDIUM_BAND_MIN:
        return ReviewBand.MEDIUM
    return ReviewBand.LOW


class ColumnProfile(BaseModel):
    model_config = ConfigDict(frozen=True)

    source_name: str
    ordinal: int = 0
    inferred_type: str | None = None
    null_count: int | None = None
    null_ratio: float | None = None
    distinct_count: int | None = None
    distinct_ratio: float | None = None
    min_value: str | None = None
    max_value: str | None = None
    date_formats: dict[str, int] = Field(default_factory=dict)
    currencies: dict[str, int] = Field(default_factory=dict)
    sample_values: list[str] = Field(default_factory=list)
    pattern_tags: list[str] = Field(default_factory=list)


class RelationshipCandidate(BaseModel):
    """A profile hint. It does not create a foreign key or a parent row."""

    model_config = ConfigDict(frozen=True)

    left_column: str
    right_column: str
    right_sheet: str | None = None
    overlap_count: int
    left_coverage: float
    right_coverage: float
    kind: Literal["identifier_reference"] = "identifier_reference"


class SheetProfile(BaseModel):
    model_config = ConfigDict(frozen=True)

    sheet_name: str
    classified_entity: str | None = None
    row_count: int | None = None
    columns: tuple[ColumnProfile, ...] | list[ColumnProfile]
    relationship_candidates: tuple[RelationshipCandidate, ...] | list[RelationshipCandidate] = ()


class FieldSuggestion(BaseModel):
    model_config = ConfigDict(frozen=True)

    source_field: str
    canonical_entity: str | None
    canonical_field: str | None = None
    confidence: float = Field(
        ge=0,
        le=1,
        description=(
            "Rank used to order suggestions and flag review. "
            "Not a calibrated probability."
        ),
    )
    review_band: ReviewBand
    explanation: list[str] = Field(min_length=1)
    transform: str | None = None
    disposition: Disposition

    @model_validator(mode="after")
    def _consistent(self) -> "FieldSuggestion":
        if self.disposition == Disposition.MAP and not self.canonical_field:
            raise ValueError("map disposition requires a canonical field")
        if self.disposition != Disposition.MAP and self.canonical_field is not None:
            raise ValueError(f"{self.disposition.value} disposition cannot set a canonical field")
        if self.review_band != band_for(self.confidence):
            raise ValueError("review band does not match confidence rank")
        return self
