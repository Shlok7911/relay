"""Mapping-assist foundations.

This package does not call a model, open a database session, or confirm a mapping.
"""

from relay.ingestion.assist.context import AssistContext, SourceColumn, build_assist_context
from relay.ingestion.assist.fingerprint import (
    CONTEXT_VERSION,
    build_column_context,
    build_run_context,
    canonical_json,
    column_context_from_run,
    column_context_matches,
    column_context_sha256,
    run_context_sha256,
)
from relay.ingestion.assist.policy import (
    ASSIST_REVIEW_REQUIRED,
    CONFIRMED_MAPPING,
    HIGH_DETERMINISTIC,
    RELAY_RANK_CAP,
    SAVED_MAPPING,
    SEVERE_EXACT,
    SINGLE_DETERMINISTIC_MAP,
    UNCLASSIFIED_SHEET,
    ColumnEligibility,
    DeterministicCandidate,
    DeterministicSnapshot,
    MappingDecision,
    cap_relay_rank,
    classify_column,
    summarize_deterministic,
)
from relay.ingestion.assist.schema import LlmColumnSuggestion, LlmMappingResponse
from relay.ingestion.assist.validate import (
    ValidationResult,
    evidence_rank,
    validate_suggestions,
)

__all__ = [
    "ASSIST_REVIEW_REQUIRED",
    "CONFIRMED_MAPPING",
    "CONTEXT_VERSION",
    "HIGH_DETERMINISTIC",
    "RELAY_RANK_CAP",
    "SAVED_MAPPING",
    "SEVERE_EXACT",
    "SINGLE_DETERMINISTIC_MAP",
    "UNCLASSIFIED_SHEET",
    "ColumnEligibility",
    "DeterministicCandidate",
    "DeterministicSnapshot",
    "AssistContext",
    "LlmColumnSuggestion",
    "LlmMappingResponse",
    "MappingDecision",
    "SourceColumn",
    "ValidationResult",
    "build_assist_context",
    "build_column_context",
    "build_run_context",
    "canonical_json",
    "cap_relay_rank",
    "classify_column",
    "evidence_rank",
    "column_context_from_run",
    "column_context_matches",
    "column_context_sha256",
    "run_context_sha256",
    "summarize_deterministic",
    "validate_suggestions",
]
