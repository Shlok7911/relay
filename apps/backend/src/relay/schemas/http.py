"""HTTP request and response models for the upload API."""

from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator


class WorkspaceCreate(BaseModel):
    name: str = Field(min_length=1, max_length=200)

    @field_validator("name")
    @classmethod
    def _trimmed(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("name is required")
        return cleaned


class WorkspaceUpdate(BaseModel):
    name: str = Field(min_length=1, max_length=200)

    @field_validator("name")
    @classmethod
    def _trimmed(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("name is required")
        return cleaned


class WorkspaceView(BaseModel):
    id: UUID
    name: str
    slug: str


class ColumnProfileView(BaseModel):
    source_name: str
    ordinal: int
    inferred_type: str | None
    null_count: int
    null_ratio: float
    distinct_count: int
    distinct_ratio: float
    min_value: str | None
    max_value: str | None
    date_formats: dict[str, int]
    currencies: dict[str, int]
    sample_values: list[str]
    pattern_tags: list[str]


class CandidateView(BaseModel):
    left_column: str
    right_column: str
    right_sheet: str
    overlap_count: int
    left_coverage: float
    right_coverage: float
    kind: str


class SheetView(BaseModel):
    name: str
    header_row: int
    row_count: int
    column_count: int
    classified_entity: str | None
    classification_rank: float
    columns: list[ColumnProfileView]
    relationship_candidates: list[CandidateView]


class DiscoveredSheetView(SheetView):
    explanation: list[str]


class SuggestionView(BaseModel):
    source_field: str
    canonical_entity: str | None
    canonical_field: str | None
    confidence: float
    review_band: str
    explanation: list[str]
    transform: str | None
    disposition: str


class SheetSuggestionsView(BaseModel):
    sheet_name: str
    suggestions: list[SuggestionView]


class SavedMappingView(BaseModel):
    sheet_name: str
    source_field: str
    canonical_entity: str | None
    canonical_field: str | None
    disposition: str
    transform: str | None
    rank_score: float
    explanation: list[str]
    origin: str


class DriftItemView(BaseModel):
    kind: str
    sheet_name: str | None = None
    source_field: str | None = None
    other_field: str | None = None
    previous_value: str | None = None
    current_value: str | None = None


class ImportCreated(BaseModel):
    job_id: UUID
    status: str
    filename: str
    sha256: str
    size: int
    media_type: str
    structural_fingerprint: str
    mapping_profile_id: UUID | None
    fingerprint_matches: bool | None
    sheets: list[DiscoveredSheetView]
    suggestions: list[SheetSuggestionsView]
    saved_mappings: list[SavedMappingView]
    drift: list[DriftItemView] = Field(default_factory=list)


class ImportJobView(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    status: str
    filename: str
    sha256: str
    mapping_revision: int
    mapping_profile_id: UUID | None
    allow_partial: bool
    sheet_count: int
    row_count: int
    column_count: int
    candidate_count: int
    created_at: datetime


class SheetListView(BaseModel):
    job_id: UUID
    sheets: list[SheetView]


class SuggestionListView(BaseModel):
    job_id: UUID
    suggestions: list[SheetSuggestionsView]


class MappingDecisionBody(BaseModel):
    sheet_name: str
    source_field: str
    disposition: str
    canonical_field: str | None = None


class ApplyMappingProfileBody(BaseModel):
    profile_id: UUID


class MappingConfirmationBody(BaseModel):
    allow_partial: bool = False
    decisions: list[MappingDecisionBody]


class MappingConfirmedView(BaseModel):
    job_id: UUID
    status: str
    mapping_revision: int
    mapping_profile_id: UUID
    allow_partial: bool
    mappings: list[SavedMappingView]


class ProfileSummaryView(BaseModel):
    id: UUID
    name: str
    version: int
    status: str
    structural_fingerprint: str
    schema_version: str
    current: bool
    created_at: datetime


class ProfileListView(BaseModel):
    profiles: list[ProfileSummaryView]


class ProfileSavedView(ProfileSummaryView):
    mappings: list[SavedMappingView]


class RelationshipSummaryView(BaseModel):
    job_id: UUID
    mapping_revision: int
    mapping_profile_id: UUID
    schema_version: str
    scope: str
    resolved_count: int
    missing_count: int
    ambiguous_count: int
    empty_count: int
    target_absent_count: int
    blocking_issue_count: int
    warning_count: int
    ready_for_import: bool
    dependency_order: list[str]
    self_references: list[str]
    entity_cycles: list[list[str]]
    blocked_entities: list[str]


class RelationshipLinkView(BaseModel):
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
    target_sheet: str | None
    target_source_row: int | None
    target_source_identifier: str | None
    evidence: dict | None = None


class RelationshipLinkListView(BaseModel):
    job_id: UUID
    mapping_revision: int
    total: int
    limit: int
    offset: int
    links: list[RelationshipLinkView]


class IssueView(BaseModel):
    severity: str
    sheet_name: str | None
    source_row: int | None
    field_name: str | None
    code: str
    target_entity: str | None
    target_identifier: str | None
    message: str
    blocks_commit: bool
    origin: str


class IssueListView(BaseModel):
    job_id: UUID
    mapping_revision: int | None
    issues: list[IssueView]


class EntityCount(BaseModel):
    entity_type: str
    count: int


class PreviewFieldView(BaseModel):
    kind: str
    name: str
    source_field: str
    raw: str
    value: object | None


class PreviewRowView(BaseModel):
    sheet_name: str
    source_row: int
    entity_type: str | None
    source_identifier: str | None
    proposed_action: str
    row_outcome: str
    fields: list[PreviewFieldView]


class PreviewSummaryView(BaseModel):
    job_id: UUID
    mapping_revision: int
    resolution_id: UUID
    schema_version: str
    source_sha256: str
    content_hash: str
    insert_count: int
    reject_count: int
    update_count: int
    unchanged_count: int
    blocking_count: int
    warning_count: int
    ready_to_commit: bool
    skipped_sheets: list[str]
    entities: list[EntityCount]


class PreviewPageView(PreviewSummaryView):
    total: int
    limit: int
    offset: int
    rows: list[PreviewRowView]


class CommitSummaryView(BaseModel):
    job_id: UUID
    status: str
    mapping_revision: int
    schema_version: str
    inserted_count: int
    entities: list[EntityCount]
    warning_count: int
    skipped_sheets: list[str]
    imported_at: datetime | None


class ProfileCreateBody(BaseModel):
    job_id: UUID
    name: str = Field(min_length=1, max_length=200)

    @field_validator("name")
    @classmethod
    def _trimmed(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("name is required")
        return cleaned


class MappingAssistRequest(BaseModel):
    sheet_name: str | None = Field(default=None, max_length=255)
    refresh: bool = False

    @field_validator("sheet_name")
    @classmethod
    def _sheet_name(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        return cleaned or None


class MappingAssistAlternativeView(BaseModel):
    canonical_field: str
    reason: str


class MappingAssistLatestAttemptView(BaseModel):
    attempt_number: int
    status: str
    failure_code: str | None


class RelationshipRevisionBody(BaseModel):
    """Optional revision guard for detect, validate, and delete."""

    mapping_revision: int | None = None


class RelationshipDefinitionCreateBody(BaseModel):
    mapping_revision: int | None = None
    source_entity: str
    source_field: str
    target_entity: str
    target_field: str
    cardinality: str
    junction_entity: str | None = None


class RelationshipDefinitionPatchBody(BaseModel):
    mapping_revision: int | None = None
    source_entity: str | None = None
    source_field: str | None = None
    target_entity: str | None = None
    target_field: str | None = None
    cardinality: str | None = None
    status: str | None = None
    junction_entity: str | None = None


class RelationshipDefinitionView(BaseModel):
    id: UUID
    role: str
    source_entity: str
    source_field: str
    target_entity: str
    target_field: str
    cardinality: str
    fk_entity: str | None
    fk_field: str | None
    referenced_entity: str | None
    referenced_field: str | None
    dangling: str
    status: str
    origin: str
    review_required: bool
    user_modified: bool
    confirmed_by: str | None
    junction_entity: str | None
    parent_definition_id: UUID | None
    leg_definition_ids: list[UUID]
    evidence: dict
    validation: dict


class RelationshipDefinitionListView(BaseModel):
    job_id: UUID
    mapping_revision: int
    schema_version: str
    entity_order: list[str]
    detected: bool
    definitions: list[RelationshipDefinitionView]


class MappingAssistSuggestionView(BaseModel):
    sheet_name: str
    source_field: str
    canonical_entity: str
    canonical_field: str
    suggestion_kind: str
    disposition: str
    confidence: float
    model_confidence: float
    review_required: bool
    current: bool
    alternatives: list[MappingAssistAlternativeView]
    origin: str | None = None


class MappingAssistView(BaseModel):
    job_id: UUID
    run_id: UUID
    attempt_number: int
    status: str
    current: bool
    failure_code: str | None
    context_sha256: str
    schema_version: str
    structural_fingerprint: str
    saved_profile_id: UUID | None
    saved_profile_version: int | None
    provider: str
    model: str
    prompt_version: str
    reused: bool
    latest_attempt: MappingAssistLatestAttemptView | None
    suggestions: list[MappingAssistSuggestionView]
