"""In-memory relationship resolution results.

These models describe one confirmed import. They do not write rows and they
do not choose a parent when more than one identifier matches.
"""

from uuid import UUID

from pydantic import BaseModel, ConfigDict


class SourceSheet(BaseModel):
    """One re-parsed sheet, with file coordinates for each kept data row."""

    model_config = ConfigDict(frozen=True)

    name: str
    classified_entity: str | None = None
    headers: tuple[str, ...]
    rows: tuple[tuple[str, ...], ...]
    source_rows: tuple[int, ...]
    formula_cells: frozenset[tuple[int, int]] = frozenset()


class ConfirmedField(BaseModel):
    """One confirmed source column. ``disposition`` is ``map``, ``custom``, or ``ignore``."""

    model_config = ConfigDict(frozen=True)

    sheet_name: str
    source_field: str
    canonical_entity: str | None = None
    canonical_field: str | None = None
    disposition: str


class RelationshipSpec(BaseModel):
    """One foreign key to resolve. The row entity is ``fk_entity``, not the arrow source."""

    model_config = ConfigDict(frozen=True)

    fk_entity: str
    fk_field: str
    referenced_entity: str
    referenced_field: str
    cardinality: str
    dangling: str
    definition_id: UUID | None = None


class CandidateEvidence(BaseModel):
    """Overlap hint copied from profiling. It cannot satisfy a reference."""

    model_config = ConfigDict(frozen=True)

    left_sheet: str
    left_column: str
    right_sheet: str
    right_column: str
    overlap_count: int
    left_coverage: float
    right_coverage: float


class ResolvedLink(BaseModel):
    model_config = ConfigDict(frozen=True)

    sheet_name: str
    source_row: int
    source_field: str
    source_entity: str | None
    source_identifier: str | None
    canonical_field: str
    target_entity: str
    reference_value: str
    normalized_value: str | None
    status: str
    target_sheet: str | None = None
    target_source_row: int | None = None
    target_source_identifier: str | None = None
    evidence: dict[str, object] | None = None
    formula: bool = False


class ResolvedIssue(BaseModel):
    model_config = ConfigDict(frozen=True)

    severity: str
    code: str
    message: str
    sheet_name: str | None = None
    source_row: int | None = None
    field_name: str | None = None
    target_entity: str | None = None
    target_identifier: str | None = None


class ResolutionResult(BaseModel):
    model_config = ConfigDict(frozen=True)

    links: tuple[ResolvedLink, ...]
    issues: tuple[ResolvedIssue, ...]
    dependency_order: tuple[str, ...]
    self_references: tuple[str, ...]
    entity_cycles: tuple[tuple[str, ...], ...]
    blocked_entities: tuple[str, ...]
    resolved_count: int = 0
    missing_count: int = 0
    ambiguous_count: int = 0
    empty_count: int = 0
    target_absent_count: int = 0
    blocking_count: int = 0
    warning_count: int = 0
