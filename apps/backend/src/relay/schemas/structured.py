"""HTTP models for structured datasets. Workspace identity is not accepted here."""

from datetime import date, datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator


class DatasetSummaryView(BaseModel):
    id: UUID
    name: str
    status: str
    filename: str
    file_type: str
    file_size: int
    version_id: UUID
    version_number: int
    sheet_count: int
    row_count: int
    column_count: int
    error_count: int
    warning_count: int
    error_detail: str | None
    uploaded_at: datetime


class DatasetListView(BaseModel):
    datasets: list[DatasetSummaryView]


class VersionView(BaseModel):
    id: UUID
    version_number: int
    filename: str
    file_type: str
    content_type: str
    file_size: int
    checksum: str
    status: str
    is_current: bool
    sheet_count: int
    row_count: int
    column_count: int
    error_count: int
    warning_count: int
    error_detail: str | None
    uploaded_at: datetime


class DatasetDetailView(BaseModel):
    id: UUID
    name: str
    created_at: datetime
    updated_at: datetime
    versions: list[VersionView]


class RoleCandidateView(BaseModel):
    role: str
    label: str | None
    confidence: float


class RoleOptionView(BaseModel):
    name: str
    label: str


class ColumnView(BaseModel):
    id: UUID
    source_name: str
    ordinal: int
    inferred_type: str
    semantic_role: str | None
    semantic_label: str | None
    semantic_confidence: float | None
    semantic_origin: str
    validation_status: str
    null_count: int
    distinct_count: int
    duplicate_count: int
    sample_values: list[str]
    min_value: str | None
    max_value: str | None
    candidates: list[RoleCandidateView]


class TableView(BaseModel):
    id: UUID
    name: str
    position: int
    row_count: int
    column_count: int
    blank_row_count: int
    is_empty: bool
    suggested_domain: str | None
    suggested_domain_label: str | None
    domain_confidence: float | None


class TableListView(BaseModel):
    dataset_id: UUID
    version_id: UUID
    tables: list[TableView]


class TableSchemaView(TableView):
    columns: list[ColumnView]


class SchemaView(BaseModel):
    dataset_id: UUID
    version_id: UUID
    roles: list[RoleOptionView]
    tables: list[TableSchemaView]


class ProfileView(BaseModel):
    dataset_id: UUID
    version_id: UUID
    filename: str
    file_type: str
    status: str
    sheet_count: int
    row_count: int
    column_count: int
    tables: list[TableSchemaView]


class RecordView(BaseModel):
    row_index: int
    source_row: int
    values: list[str]


class RecordPageView(BaseModel):
    dataset_id: UUID
    version_id: UUID
    table_id: UUID
    table_name: str
    total: int
    limit: int
    offset: int
    columns: list[str]
    rows: list[RecordView]


class IssueItemView(BaseModel):
    id: UUID
    severity: str
    code: str
    message: str
    table_id: UUID | None
    table_name: str | None
    column_id: UUID | None
    column_name: str | None
    row_index: int | None
    source_row: int | None
    source_value: str | None


class IssueListView(BaseModel):
    dataset_id: UUID
    version_id: UUID
    issues: list[IssueItemView]


class ColumnCorrectionBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    semantic_role: str | None = Field(default=None, max_length=64)
    reason: str = Field(default="Column meaning corrected by a workspace user.", max_length=2000)

    @field_validator("semantic_role")
    @classmethod
    def _blank_is_unassigned(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        return cleaned or None


class ColumnCorrectionView(BaseModel):
    column: ColumnView
    status: str
    error_count: int
    warning_count: int


class HeadcountSourceView(BaseModel):
    status: str
    dataset_id: UUID | None = None
    dataset_name: str | None = None
    reason: str | None = None


class HeadcountSourceBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    dataset_id: UUID | None = None


class CurrencyMetadataView(BaseModel):
    status: str
    currency_code: str | None = None
    provenance_type: str | None = None
    source_reference: str | None = None
    supplied_by: str | None = None
    dataset_id: UUID
    version_id: UUID
    updated_at: datetime | None = None


class CurrencyMetadataBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    currency_code: str = Field(min_length=3, max_length=3)
    source_reference: str = Field(min_length=1, max_length=2000)
    supplied_by: str = Field(default="workspace_admin", max_length=128)


class ReportingCurrencyView(BaseModel):
    status: str
    currency_code: str | None = None


class ReportingCurrencyBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    currency_code: str | None = Field(default=None, min_length=3, max_length=3)


class FxProviderCoverageView(BaseModel):
    name: str
    rate_type: str
    rate_types: list[str] = Field(default_factory=list)
    latest_observation: date | None = None
    last_success_at: datetime | None = None
    last_finished_at: datetime | None = None
    last_status: str | None = None
    last_error: str | None = None
    currencies: list[str] = Field(default_factory=list)
    missing_pairs: list[str] = Field(default_factory=list)
    unsupported_currencies: list[str] = Field(default_factory=list)


class FxCoverageView(BaseModel):
    providers: list[FxProviderCoverageView]
    preferred_provider: str
    allow_fallback: bool
    policy_origin: str
    default_valuation_purpose: str = "management_reporting"
    allowed_rate_types: list[str] = Field(default_factory=list)
    allowed_valuation_purposes: list[str] = Field(default_factory=list)
    allow_triangulation: bool = False
    triangulation_status: str = "prohibited"
    triangulation_requirements: list[str] = Field(default_factory=list)
    allow_indicative: bool = True
    accounting_configured: bool = False
    settlement_configured: bool = False


class FxPolicyBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    preferred_provider: str = Field(min_length=2, max_length=64)
    allow_fallback: bool = False
    default_valuation_purpose: str | None = None
    allowed_rate_types: list[str] | None = None
    allow_triangulation: bool | None = None
    allow_indicative: bool | None = None
    accounting_configured: bool | None = None
    settlement_configured: bool | None = None
