"""Contracts for parsing and sheet discovery."""

from pydantic import BaseModel, ConfigDict, Field

from relay.schemas.mapping import SheetProfile


class FormulaBlank(BaseModel):
    """An Excel formula cell that was stored as blank instead of evaluated."""

    model_config = ConfigDict(frozen=True)

    row: int
    column: int


class RawTable(BaseModel):
    """One CSV file or one worksheet, with every cell reduced to text."""

    model_config = ConfigDict(frozen=True)

    name: str
    rows: tuple[tuple[str, ...], ...]
    formula_blanks: tuple[FormulaBlank, ...] = ()


class DiscoveredSheet(BaseModel):
    """A header row and the data rows beneath it."""

    model_config = ConfigDict(frozen=True)

    name: str
    header_row: int
    headers: tuple[str, ...]
    rows: tuple[tuple[str, ...], ...]


class SheetAssessment(BaseModel):
    """A profiled sheet plus the classification rank for that profile."""

    model_config = ConfigDict(frozen=True)

    profile: SheetProfile
    header_row: int
    classification_rank: float
    explanation: tuple[str, ...] = Field(default_factory=tuple)
