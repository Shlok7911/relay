"""Strict model-response schema for mapping assistance.

The model proposes a canonical field. It does not name an entity, a transform,
a relationship, or a confirmation. Entity identity comes from the sheet
classification already stored in the assist context. Extra keys are rejected,
including approval and confirmation flags.
"""

import re
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

_CANONICAL_FIELD = re.compile(r"^[a-z][a-z0-9_]{0,63}$")
_MAX_EXPLANATION = 240
_MAX_EVIDENCE_ITEM = 240


class LlmAlternative(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    canonical_field: str = Field(min_length=1, max_length=64)
    reason: str = Field(min_length=1, max_length=_MAX_EXPLANATION)

    @field_validator("canonical_field")
    @classmethod
    def _field_name(cls, value: str) -> str:
        if _CANONICAL_FIELD.fullmatch(value) is None:
            raise ValueError("canonical field is not a registry identifier")
        return value

    @field_validator("reason")
    @classmethod
    def _reason_text(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("reason is required")
        return value


class LlmColumnSuggestion(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    sheet_name: str = Field(min_length=1, max_length=255)
    source_field: str = Field(min_length=1, max_length=255)
    canonical_field: str | None = None
    suggestion_type: Literal["map", "review", "none"]
    model_confidence: float = Field(ge=0, le=1)
    explanation: str = Field(min_length=1, max_length=_MAX_EXPLANATION)
    evidence: list[str] = Field(default_factory=list, max_length=4)
    alternatives: list[LlmAlternative] = Field(default_factory=list, max_length=3)
    review_required: bool = True

    @field_validator("canonical_field")
    @classmethod
    def _field_name(cls, value: str | None) -> str | None:
        if value is None:
            return None
        if _CANONICAL_FIELD.fullmatch(value) is None:
            raise ValueError("canonical field is not a registry identifier")
        return value

    @field_validator("explanation")
    @classmethod
    def _explanation_text(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("explanation is required")
        return value

    @field_validator("evidence")
    @classmethod
    def _evidence_text(cls, value: list[str]) -> list[str]:
        for item in value:
            if not isinstance(item, str) or not item.strip() or len(item) > _MAX_EVIDENCE_ITEM:
                raise ValueError("evidence entries must be short text")
        return value

    @model_validator(mode="after")
    def _proposal_shape(self) -> "LlmColumnSuggestion":
        if self.review_required is not True:
            raise ValueError("a model suggestion cannot waive review")
        if self.suggestion_type == "none":
            if self.canonical_field is not None or self.alternatives:
                raise ValueError("none cannot name a canonical field")
            return self
        if not self.canonical_field:
            raise ValueError("map and review require a canonical field")
        names = [item.canonical_field for item in self.alternatives]
        if len(names) != len(set(names)):
            raise ValueError("alternatives must be distinct")
        if self.canonical_field in names:
            raise ValueError("an alternative repeats the primary field")
        return self


class LlmMappingResponse(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    suggestions: list[LlmColumnSuggestion] = Field(max_length=32)
