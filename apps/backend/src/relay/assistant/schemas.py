"""Typed routing, catalog, evidence, and orchestration models.

Workspace ids never appear on these models. Candidate ids are always
re-checked against workspace catalogs before use.
"""

from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from relay.knowledge.retrieve import RetrievedChunk
from relay.schemas.structured_query import (
    AggregationDetailView,
    ColumnRefView,
    DatasetStatusView,
    ExclusionSummaryView,
    FinancialComparisonView,
    ResultColumnView,
    StructuredQueryResponse,
)
from relay.structured.query.continuity import StructuredMemory
from relay.structured.query.catalog import DatasetAvailability
from relay.structured.query.plan import DateOrder

RouteKind = Literal["documents", "structured_data", "hybrid", "clarification", "unsupported"]
CapabilityKind = Literal["documents", "structured_data"]
AnswerStatus = Literal[
    "answered",
    "partial",
    "clarification_needed",
    "insufficient_evidence",
    "unsupported",
    "provider_error",
]
ConflictKind = Literal[
    "verified_agreement",
    "apparent_discrepancy",
    "genuine_contradiction",
    "missing_evidence",
    "unresolved_ambiguity",
]


class RoutingColumnRef(BaseModel):
    model_config = ConfigDict(frozen=True)

    source_name: str
    inferred_type: str
    semantic_role: str | None = None


class RoutingTableRef(BaseModel):
    model_config = ConfigDict(frozen=True)

    table_id: UUID
    table_name: str
    columns: tuple[RoutingColumnRef, ...] = ()


class DocumentKnowledgeRef(BaseModel):
    """Filename and status only. Document text is never sent to the router."""

    model_config = ConfigDict(frozen=True)

    document_id: UUID
    filename: str
    status: str
    content_type: str
    chunk_count: int


class StructuredDatasetRef(BaseModel):
    """Schema metadata only. Rows are never sent to the router."""

    model_config = ConfigDict(frozen=True)

    dataset_id: UUID
    dataset_name: str
    availability: DatasetAvailability
    version_id: UUID | None = None
    version_number: int | None = None
    filename: str | None = None
    suggested_domains: tuple[str, ...] = ()
    tables: tuple[RoutingTableRef, ...] = ()
    reason: str = ""


class ApprovedRelationshipRef(BaseModel):
    """Approved join metadata only. No row values."""

    model_config = ConfigDict(frozen=True)

    id: str
    left_table_name: str
    left_column_name: str
    right_table_name: str
    right_column_name: str
    cardinality: str


class RoutingCatalog(BaseModel):
    model_config = ConfigDict(frozen=True)

    documents: tuple[DocumentKnowledgeRef, ...] = ()
    datasets: tuple[StructuredDatasetRef, ...] = ()
    approved_relationships: tuple[ApprovedRelationshipRef, ...] = ()

    def ready_document_ids(self) -> set[UUID]:
        return {
            item.document_id
            for item in self.documents
            if item.status == "ready" and item.chunk_count > 0
        }

    def known_dataset_ids(self) -> set[UUID]:
        return {item.dataset_id for item in self.datasets}

    def queryable_dataset_ids(self) -> set[UUID]:
        return {item.dataset_id for item in self.datasets if item.availability == "queryable"}

    def has_ready_documents(self) -> bool:
        return bool(self.ready_document_ids())

    def has_queryable_datasets(self) -> bool:
        return bool(self.queryable_dataset_ids())


class RoutingDraft(BaseModel):
    """Raw model output. IDs stay strings until deterministic validation."""

    model_config = ConfigDict(extra="forbid")

    route: RouteKind
    interpreted_intent: str | None = None
    candidate_document_ids: list[str] = Field(default_factory=list)
    candidate_dataset_ids: list[str] = Field(default_factory=list)
    clarification_question: str | None = None
    clarification_options: list[str] = Field(default_factory=list)
    reasoning_summary: str = ""


class RoutingDecision(BaseModel):
    model_config = ConfigDict(frozen=True)

    route: RouteKind
    interpreted_intent: str | None = None
    required_capabilities: tuple[CapabilityKind, ...] = ()
    candidate_document_ids: tuple[UUID, ...] = ()
    candidate_dataset_ids: tuple[UUID, ...] = ()
    clarification_question: str | None = None
    clarification_options: tuple[str, ...] = ()
    reasoning_summary: str = ""
    dropped_document_ids: tuple[str, ...] = ()
    dropped_dataset_ids: tuple[str, ...] = ()
    warnings: tuple[str, ...] = ()


class DocumentEvidenceItem(BaseModel):
    model_config = ConfigDict(frozen=True)

    marker: int
    document_id: UUID
    chunk_id: UUID
    filename: str
    page: int | None = None
    section: str | None = None
    chunk_index: int
    excerpt: str
    similarity: float
    lexical_score: float = 0.0
    version: str | None = None
    effective_date: str | None = None
    method: str = "vector"
    rank_before: int = 0
    rank_after: int = 0
    kept: bool = True


class DocumentEvidenceBundle(BaseModel):
    """Normalized retrieval evidence. No generated answer."""

    model_config = ConfigDict(frozen=True)

    question: str
    items: tuple[DocumentEvidenceItem, ...] = ()
    hits: tuple[DocumentEvidenceItem, ...] = ()
    sources_retrieved: int = 0
    retrieval_ms: float = 0.0
    retrieval_method: str | None = None
    reranked: bool = False
    threshold: float = 0.0
    coverage_gaps: tuple[str, ...] = ()
    truncated_markers: tuple[int, ...] = ()


class CapabilityFailure(BaseModel):
    model_config = ConfigDict(frozen=True)

    capability: CapabilityKind
    code: str
    message: str


class OrchestrationResult(BaseModel):
    """Stage 2 result: routing plus independent capability outputs. No synthesis."""

    model_config = ConfigDict(frozen=True, arbitrary_types_allowed=True)

    question: str
    routing: RoutingDecision
    document_evidence: DocumentEvidenceBundle | None = None
    structured_result: StructuredQueryResponse | None = None
    document_error: CapabilityFailure | None = None
    structured_error: CapabilityFailure | None = None
    executed_in_parallel: bool = False
    duration_ms: float = 0.0
    scope_note: str = ""

    @property
    def executed_capabilities(self) -> tuple[CapabilityKind, ...]:
        return self.routing.required_capabilities


class StructuredSourceRef(BaseModel):
    """Dataset/version/table identity for a structured result. Never a bare fact."""

    model_config = ConfigDict(frozen=True)

    dataset_id: UUID
    dataset_name: str
    version_id: UUID | None = None
    version_number: int | None = None
    table_id: UUID | None = None
    table_name: str | None = None
    filename: str | None = None

    @property
    def provenance_label(self) -> str:
        version = f" v{self.version_number}" if self.version_number is not None else ""
        table = f", table {self.table_name}" if self.table_name else ""
        return f"{self.dataset_name}{version}{table}"


class StructuredEvidenceBundle(BaseModel):
    """Normalized structured results with source identifiers intact."""

    model_config = ConfigDict(frozen=True)

    status: str
    interpreted_intent: str | None = None
    sources: tuple[StructuredSourceRef, ...] = ()
    column_ids: tuple[UUID, ...] = ()
    columns_used: tuple[ColumnRefView, ...] = ()
    applied_filters: tuple[str, ...] = ()
    aggregations: tuple[AggregationDetailView, ...] = ()
    result_columns: tuple[ResultColumnView, ...] = ()
    rows: tuple[dict[str, Any], ...] = ()
    row_count: int = 0
    matched_record_count: int = 0
    total_row_count: int | None = None
    excluded_record_count: int = 0
    warnings: tuple[str, ...] = ()
    exclusions: ExclusionSummaryView = Field(default_factory=ExclusionSummaryView)
    dataset_statuses: tuple[DatasetStatusView, ...] = ()
    clarification_question: str | None = None
    clarification_options: tuple[str, ...] = ()
    prepared_answer: str | None = None
    comparison: FinancialComparisonView | None = None
    continuity: StructuredMemory | None = None
    query_scope: str | None = None

    def has_records(self) -> bool:
        if self.status not in {"answered"}:
            return False
        if self.rows:
            return True
        return any(item.value is not None for item in self.aggregations)


class EvidencePack(BaseModel):
    """Document and structured evidence ready for conflict checks and synthesis."""

    model_config = ConfigDict(frozen=True)

    question: str
    interpreted_intent: str | None = None
    route: RouteKind
    required_capabilities: tuple[CapabilityKind, ...] = ()
    documents: DocumentEvidenceBundle | None = None
    structured: StructuredEvidenceBundle | None = None
    document_error: CapabilityFailure | None = None
    structured_error: CapabilityFailure | None = None
    routing_warnings: tuple[str, ...] = ()
    executed_in_parallel: bool = False
    missing_notes: tuple[str, ...] = ()
    scope_note: str = ""


class EvidenceConflict(BaseModel):
    model_config = ConfigDict(frozen=True)

    classification: ConflictKind
    summary: str
    document_markers: tuple[int, ...] = ()
    structured_labels: tuple[str, ...] = ()
    left_value: str | None = None
    right_value: str | None = None
    left_currency: str | None = None
    right_currency: str | None = None
    left_period: str | None = None
    right_period: str | None = None
    left_kind: str | None = None
    right_kind: str | None = None


class AnswerCitation(BaseModel):
    model_config = ConfigDict(frozen=True)

    marker: int
    document_id: UUID
    chunk_id: UUID
    filename: str
    page: int | None = None
    section: str | None = None
    chunk_index: int
    excerpt: str
    similarity: float
    version: str | None = None
    effective_date: str | None = None


class SynthesisDraft(BaseModel):
    """Raw synthesis model output. Identifiers are not taken from this object."""

    model_config = ConfigDict(extra="forbid")

    status: Literal["answered", "partial", "insufficient_evidence"] = "answered"
    answer: str
    used_document_markers: list[int] = Field(default_factory=list)
    inferences: list[str] = Field(default_factory=list)
    limitations: list[str] = Field(default_factory=list)
    notes: str = ""


class AnalyticalIntent(BaseModel):
    """Metric facts that a clarification must not replace."""

    model_config = ConfigDict(extra="forbid")

    clarification_dimension: str | None = None
    attribute: str | None = None
    aggregation: str | None = None
    metric_id: str | None = None
    dataset_name: str | None = None
    group_by: list[str] = Field(default_factory=list)


class ConversationContext(BaseModel):
    """Client-carried follow-up hints. IDs are re-checked against the workspace catalog."""

    model_config = ConfigDict(extra="forbid")

    original_question: str | None = None
    interpreted_intent: str | None = None
    last_route: RouteKind | None = None
    last_status: AnswerStatus | None = None
    candidate_document_ids: list[UUID] = Field(default_factory=list)
    candidate_dataset_ids: list[UUID] = Field(default_factory=list)
    applied_filters: list[str] = Field(default_factory=list)
    date_order: DateOrder | None = None
    pending_clarification: str | None = None
    pending_options: list[str] = Field(default_factory=list)
    structured_memory: StructuredMemory | None = None
    subject_label: str | None = None
    subject_kind: str | None = None
    clarification_dimension: str | None = None
    analytical_intent: AnalyticalIntent | None = None


class NodeRecord(BaseModel):
    """One graph node. Detail is a short code, never a prompt, excerpt, or credential."""

    model_config = ConfigDict(frozen=True)

    node: str
    duration_ms: float
    status: Literal["ok", "error"] = "ok"
    retries: int = 0
    outcome: str = ""


class ExecutionReport(BaseModel):
    """Why this answer was produced. Safe to return to the workspace UI."""

    model_config = ConfigDict(frozen=True)

    branch: str
    nodes: tuple[str, ...] = ()
    records: tuple[NodeRecord, ...] = ()
    retry_count: int = 0
    duration_ms: float = 0.0
    validation_status: str = "passed"
    continuity: str = "fresh"
    abstention_reason: str | None = None
    error_codes: tuple[str, ...] = ()


class AssistantAnswer(BaseModel):
    """Stage 3 grounded hybrid answer. Provenance is rebuilt from retrieved evidence."""

    model_config = ConfigDict(frozen=True)

    status: AnswerStatus
    question: str
    interpreted_intent: str | None = None
    answer: str
    route: RouteKind
    routing: RoutingDecision | None = None
    citations: tuple[AnswerCitation, ...] = ()
    structured_sources: tuple[StructuredSourceRef, ...] = ()
    document_evidence: DocumentEvidenceBundle | None = None
    structured_evidence: StructuredEvidenceBundle | None = None
    conflicts: tuple[EvidenceConflict, ...] = ()
    inferences: tuple[str, ...] = ()
    limitations: tuple[str, ...] = ()
    warnings: tuple[str, ...] = ()
    missing_evidence: tuple[str, ...] = ()
    document_error: CapabilityFailure | None = None
    structured_error: CapabilityFailure | None = None
    used_fallback: bool = False
    synthesis_error: str | None = None
    dropped_claims: bool = False
    suggested_questions: tuple[str, ...] = ()
    execution: ExecutionReport | None = None


def citation_from_item(item: DocumentEvidenceItem) -> AnswerCitation:
    return AnswerCitation(
        marker=item.marker,
        document_id=item.document_id,
        chunk_id=item.chunk_id,
        filename=item.filename,
        page=item.page,
        section=item.section,
        chunk_index=item.chunk_index,
        excerpt=item.excerpt,
        similarity=item.similarity,
        version=item.version,
        effective_date=item.effective_date,
    )


def evidence_item_from_hit(hit: RetrievedChunk, *, kept: bool) -> DocumentEvidenceItem:
    return DocumentEvidenceItem(
        marker=hit.marker,
        document_id=hit.document_id,
        chunk_id=hit.chunk_id,
        filename=hit.filename,
        page=hit.page,
        section=hit.section,
        chunk_index=hit.chunk_index,
        excerpt=hit.content,
        similarity=hit.similarity,
        lexical_score=hit.lexical_score,
        version=hit.version,
        effective_date=hit.effective_date,
        method=hit.method,
        rank_before=hit.rank_before,
        rank_after=hit.rank_after,
        kept=kept,
    )


def dump_routing_catalog(catalog: RoutingCatalog) -> dict[str, Any]:
    """Compact metadata for the router. Never includes excerpts or rows."""

    return {
        "documents": [
            {
                "document_id": str(item.document_id),
                "filename": item.filename,
                "status": item.status,
                "content_type": item.content_type,
                "chunk_count": item.chunk_count,
            }
            for item in catalog.documents
        ],
        "datasets": [
            {
                "dataset_id": str(item.dataset_id),
                "dataset_name": item.dataset_name,
                "availability": item.availability,
                "version_number": item.version_number,
                "filename": item.filename,
                "suggested_domains": list(item.suggested_domains),
                "reason": item.reason,
                "tables": [
                    {
                        "table_id": str(table.table_id),
                        "table_name": table.table_name,
                        "columns": [
                            {
                                "source_name": column.source_name,
                                "inferred_type": column.inferred_type,
                                "semantic_role": column.semantic_role,
                            }
                            for column in table.columns
                        ],
                    }
                    for table in item.tables
                ],
            }
            for item in catalog.datasets
        ],
        "approved_relationships": [
            {
                "relationship_id": rel.id,
                "left_table_name": rel.left_table_name,
                "left_column_name": rel.left_column_name,
                "right_table_name": rel.right_table_name,
                "right_column_name": rel.right_column_name,
                "cardinality": rel.cardinality,
            }
            for rel in catalog.approved_relationships
        ],
    }
