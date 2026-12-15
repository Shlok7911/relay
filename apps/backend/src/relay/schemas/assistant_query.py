"""HTTP models for the unified assistant query endpoint.

Workspace ids are never accepted in the body. Conversation context is a hint
and is re-validated against the active workspace catalog.
"""

from typing import Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator

from relay.assistant.schemas import (
    AnswerCitation,
    AnswerStatus,
    CapabilityFailure,
    ConversationContext,
    DocumentEvidenceBundle,
    ExecutionReport,
    EvidenceConflict,
    RouteKind,
    RoutingDecision,
    StructuredEvidenceBundle,
    StructuredSourceRef,
)
from relay.schemas.structured_query import AggregationDetailView


class AssistantQueryRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    question: str = Field(min_length=1, max_length=4000)
    conversation_context: ConversationContext | None = None
    previous_turn_id: str | None = Field(default=None, max_length=64)

    @field_validator("question")
    @classmethod
    def _trimmed(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("question is required")
        return cleaned

    @field_validator("previous_turn_id")
    @classmethod
    def _turn_id(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        return cleaned or None


class AssistantQueryResponse(BaseModel):
    """Stage 3 answer plus the conversation context needed for the next turn."""

    status: AnswerStatus
    question: str
    interpreted_intent: str | None = None
    answer: str
    route: RouteKind
    routing: RoutingDecision | None = None
    citations: list[AnswerCitation] = Field(default_factory=list)
    structured_sources: list[StructuredSourceRef] = Field(default_factory=list)
    document_evidence: DocumentEvidenceBundle | None = None
    structured_evidence: StructuredEvidenceBundle | None = None
    conflicts: list[EvidenceConflict] = Field(default_factory=list)
    inferences: list[str] = Field(default_factory=list)
    limitations: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    missing_evidence: list[str] = Field(default_factory=list)
    document_error: CapabilityFailure | None = None
    structured_error: CapabilityFailure | None = None
    clarification_question: str | None = None
    clarification_options: list[str] = Field(default_factory=list)
    applied_filters: list[str] = Field(default_factory=list)
    aggregations: list[AggregationDetailView] = Field(default_factory=list)
    matched_record_count: int = 0
    excluded_record_count: int = 0
    used_fallback: bool = False
    dropped_claims: bool = False
    suggested_questions: list[str] = Field(default_factory=list)
    conversation_context: ConversationContext
    sources_used: list[str] = Field(default_factory=list)
    provenance: dict[str, Any] = Field(default_factory=dict)
    execution: ExecutionReport | None = None
