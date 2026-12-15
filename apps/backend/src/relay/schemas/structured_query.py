"""HTTP request and response models for the R3.2 structured query engine.

Workspace ids are never accepted in request bodies or returned in responses.
"""

from datetime import date
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator

from relay.structured.query.catalog import DatasetAvailability
from relay.structured.query.continuity import StructuredMemory
from relay.structured.query.plan import DateOrder, StructuredQueryPlan


class StructuredQueryRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    question: str = Field(min_length=1, max_length=4000)
    dataset_ids: list[UUID] | None = Field(default=None, max_length=20)
    date_order: DateOrder | None = None

    @field_validator("question")
    @classmethod
    def _trimmed(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("question is required")
        return cleaned


class DatasetStatusView(BaseModel):
    dataset_id: UUID
    dataset_name: str
    availability: DatasetAvailability
    version_id: UUID | None
    version_number: int | None
    previous_version_id: UUID | None
    filename: str | None
    status: str
    error_detail: str | None
    error_count: int
    warning_count: int
    reason: str


class DatasetSourceRefView(BaseModel):
    dataset_id: UUID
    dataset_name: str
    version_id: UUID
    version_number: int
    table_id: UUID
    table_name: str
    filename: str


class ColumnRefView(BaseModel):
    table_id: UUID
    table_name: str
    column_id: UUID
    source_name: str
    semantic_role: str | None
    inferred_type: str
    validation_status: str


class ResultColumnView(BaseModel):
    key: str
    label: str
    data_type: str
    semantic_role: str | None = None
    is_aggregation: bool = False


class AggregationDetailView(BaseModel):
    alias: str
    label: str
    function: str
    table_id: UUID
    table_name: str
    column_id: UUID | None
    column_name: str | None
    value: Any = None
    currency: str | None = None
    excluded_count: int = 0


class ExclusionSummaryView(BaseModel):
    invalid_numeric: int = 0
    invalid_date: int = 0
    invalid_boolean: int = 0
    formula_cells: int = 0
    null_or_empty: int = 0
    missing_currency: int = 0
    ambiguous_currency: int = 0
    invalid_currency: int = 0
    conflicting_currency: int = 0
    missing_fx_rate: int = 0
    total_excluded: int = 0


class OriginalCurrencyBreakdownView(BaseModel):
    currency: str
    original_amount: str
    converted_amount: str | None = None
    excluded: bool = False
    limitation: str | None = None
    provider: str | None = None
    source_rows: int = 0


class ConversionProvenanceView(BaseModel):
    mode: Literal["historical", "current"]
    target_currency: str
    provider: str
    rate_type: str
    rounding_policy: str
    date_basis: str | None = None
    observation_start: date | None = None
    observation_end: date | None = None
    used_workspace_default: bool = False
    original_breakdown: list[OriginalCurrencyBreakdownView] = Field(default_factory=list)
    missing_rate_currencies: list[str] = Field(default_factory=list)
    lookback_days: int = 7
    source_row_count: int = 0
    converted_row_count: int = 0
    excluded_row_count: int = 0
    providers: list[str] = Field(default_factory=list)
    complete: bool = False
    fallback_used: bool = False
    selection_policy: str = "frankfurter_default"
    valuation_purpose: str = "management_reporting"
    suitability: str = "approved_with_disclosure"
    indicative: bool = False
    derived: bool = False
    direct: bool = True
    suitable_for_purpose: bool = True


class ValuationOutcomeView(BaseModel):
    """Deterministic FX suitability. Independent of answer wording."""

    outcome: str
    purpose: str
    indicative: bool = False
    derived: bool = False
    direct: bool = True
    suitable: bool = False
    rate_types: list[str] = Field(default_factory=list)
    providers: list[str] = Field(default_factory=list)
    missing: str = ""


class FinancialComparisonView(BaseModel):
    """Whether two structured series may be read as one financial comparison."""

    mode: Literal["aligned", "side_by_side", "unavailable"]
    comparable: bool = False
    variance_calculated: bool = False
    reason: str
    sign_convention: str | None = None
    period_start: date | None = None
    period_end: date | None = None
    left_metric: str
    right_metric: str
    left_dataset: str
    right_dataset: str
    left_date_dimension: str
    right_date_dimension: str
    left_currency: str | None = None
    right_currency: str | None = None
    missing_periods: list[str] = Field(default_factory=list)
    unmatched_groups: list[str] = Field(default_factory=list)


class ExecutionMetadataView(BaseModel):
    duration_ms: float
    read_only: bool = True
    statement_timeout_ms: int
    row_limit: int
    truncated: bool = False
    dataset_counts: dict[str, int] = Field(default_factory=dict)
    recovery_attempted: bool = False
    recovery_applied: bool = False
    relationship_ids: list[str] = Field(default_factory=list)
    join_path: list[str] = Field(default_factory=list)
    aggregation_grain: str | None = None


class StructuredQueryResponse(BaseModel):
    status: Literal["answered", "clarification_needed", "unsupported", "no_data"]
    question: str
    interpreted_intent: str | None = None
    answer: str
    clarification_question: str | None = None
    clarification_options: list[str] = Field(default_factory=list)
    query_plan: StructuredQueryPlan | None = None
    datasets_used: list[DatasetSourceRefView] = Field(default_factory=list)
    columns_used: list[ColumnRefView] = Field(default_factory=list)
    applied_filters: list[str] = Field(default_factory=list)
    aggregations: list[AggregationDetailView] = Field(default_factory=list)
    columns: list[ResultColumnView] = Field(default_factory=list)
    rows: list[dict[str, Any]] = Field(default_factory=list)
    row_count: int = 0
    matched_record_count: int = 0
    total_row_count: int | None = None
    warnings: list[str] = Field(default_factory=list)
    exclusions: ExclusionSummaryView = Field(default_factory=ExclusionSummaryView)
    dataset_statuses: list[DatasetStatusView] = Field(default_factory=list)
    execution: ExecutionMetadataView
    deterministic_extreme: bool = False
    grounded_answer: bool = False
    comparison: FinancialComparisonView | None = None
    conversion: ConversionProvenanceView | None = None
    continuity: StructuredMemory | None = None
    valuation: ValuationOutcomeView | None = None
    query_scope: Literal["single_dataset", "cross_dataset", "clarification", "unsupported"] | None = None


class CatalogRelationshipView(BaseModel):
    id: str
    left_table_id: UUID
    left_table_name: str
    left_column_id: UUID
    left_column_name: str
    right_dataset_id: UUID
    right_table_id: UUID
    right_table_name: str
    right_column_id: UUID
    right_column_name: str
    semantic_role: str
    cardinality: Literal["one_to_one", "many_to_one"]
    safe_for_aggregation: bool


class WorkspaceCatalogView(BaseModel):
    dataset_counts: dict[str, int]
    dataset_statuses: list[DatasetStatusView]
    queryable_table_count: int
    relationships: list[CatalogRelationshipView]
