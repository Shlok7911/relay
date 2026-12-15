"""Unified assistant routing, orchestration, and grounded hybrid synthesis."""

from relay.assistant.context import (
    conversation_context_from_answer,
    expand_question,
    resolve_conversation_context,
)
from relay.assistant.errors import AssistantError
from relay.assistant.orchestrator import orchestrate_question
from relay.assistant.plan import parse_routing_draft, validate_routing_decision
from relay.assistant.router import CapabilityRouter, OpenAICapabilityRouter, build_capability_router
from relay.assistant.schemas import (
    AssistantAnswer,
    ConversationContext,
    EvidencePack,
    OrchestrationResult,
    RoutingCatalog,
    RoutingDecision,
    RoutingDraft,
)
from relay.assistant.synthesis import (
    HybridSynthesizer,
    OpenAIHybridSynthesizer,
    answer_workspace_question,
    build_hybrid_synthesizer,
    compose_assistant_answer,
)

__all__ = [
    "AssistantAnswer",
    "AssistantError",
    "ConversationContext",
    "CapabilityRouter",
    "EvidencePack",
    "HybridSynthesizer",
    "OpenAICapabilityRouter",
    "OpenAIHybridSynthesizer",
    "OrchestrationResult",
    "RoutingCatalog",
    "RoutingDecision",
    "RoutingDraft",
    "answer_workspace_question",
    "build_capability_router",
    "build_hybrid_synthesizer",
    "compose_assistant_answer",
    "conversation_context_from_answer",
    "expand_question",
    "orchestrate_question",
    "resolve_conversation_context",
    "parse_routing_draft",
    "validate_routing_decision",
]
