"""Typed conversation-graph state.

The state carries routing, evidence handles, and trace records. It does not
carry API keys, raw document bodies, client query plans, or relationship
approvals. Workspace identity stays on the runtime context, which is supplied
by the server and is not checkpointed.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict

from relay.assistant.schemas import (
    ConversationContext,
    OrchestrationResult,
    RoutingCatalog,
    RoutingDecision,
)
from relay.structured.query.continuity import StructuredMemory
from relay.structured.query.plan import DateOrder

ContinuityKind = Literal["fresh", "follow_up", "clarification"]
GraphBranch = Literal["documents", "structured", "cross_dataset", "hybrid", "clarify"]


@dataclass
class GraphContext:
    """Per-request services. Not part of graph state and not persisted."""

    session: Any
    workspace_id: UUID
    router: Any
    catalog: RoutingCatalog | None = None
    embedder: Any = None
    retrieve_documents: Any = None
    query_structured: Any = None
    planner: Any = None
    explainer: Any = None
    synthesizer: Any = None
    settings: Any = None
    date_order: DateOrder | None = None
    memory: StructuredMemory | None = None
    parallel: bool = True
    conversation: ConversationContext | None = None


class GraphState(BaseModel):
    """Fields a node may read. Nodes return partial updates, not a new copy of every field."""

    model_config = ConfigDict(arbitrary_types_allowed=True)

    user_question: str = ""
    normalized_question: str = ""
    latest_question: str = ""
    scope_note: str = ""
    scope_kind: str = "independent"
    continuity: ContinuityKind = "fresh"
    conversation: ConversationContext | None = None
    memory: StructuredMemory | None = None
    date_order: DateOrder | None = None
    routing: RoutingDecision | None = None
    branch: GraphBranch = "clarify"
    orchestration: OrchestrationResult | None = None
    evidence_notes: tuple[str, ...] = ()
    answer: Any = None
    validation_status: str = ""
    validation_notes: tuple[str, ...] = ()
    abstention_reason: str | None = None
    traces: tuple[dict[str, Any], ...] = ()
    retry_count: int = 0
    error_codes: tuple[str, ...] = ()
