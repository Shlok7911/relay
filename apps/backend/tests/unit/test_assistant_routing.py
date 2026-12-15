"""Deterministic routing validation and OpenRouter JSON-schema wiring."""

import json
from types import SimpleNamespace
from uuid import uuid4

import pytest

from relay.assistant.errors import AssistantError
from relay.assistant.plan import parse_routing_draft, validate_routing_decision
from relay.assistant.router import OpenAICapabilityRouter, build_capability_router, decide_route
from relay.assistant.schemas import (
    DocumentKnowledgeRef,
    RoutingCatalog,
    RoutingColumnRef,
    RoutingDraft,
    RoutingTableRef,
    StructuredDatasetRef,
    dump_routing_catalog,
)
from relay.core.config import Settings


def _catalog(*, documents=True, datasets=True) -> tuple[RoutingCatalog, object, object]:
    doc_id = uuid4()
    dataset_id = uuid4()
    docs = ()
    if documents:
        docs = (
            DocumentKnowledgeRef(
                document_id=doc_id,
                filename="leave-policy.md",
                status="ready",
                content_type="text/markdown",
                chunk_count=4,
            ),
        )
    data = ()
    if datasets:
        data = (
            StructuredDatasetRef(
                dataset_id=dataset_id,
                dataset_name="Expenses",
                availability="queryable",
                version_id=uuid4(),
                version_number=1,
                filename="expenses.csv",
                suggested_domains=("expenses",),
                tables=(
                    RoutingTableRef(
                        table_id=uuid4(),
                        table_name="Expenses",
                        columns=(
                            RoutingColumnRef(
                                source_name="amount",
                                inferred_type="decimal",
                                semantic_role="amount",
                            ),
                        ),
                    ),
                ),
                reason="Dataset 'Expenses' (version 1) is ready and queryable.",
            ),
        )
    return RoutingCatalog(documents=docs, datasets=data), doc_id, dataset_id


def _draft(**overrides) -> RoutingDraft:
    payload = {
        "route": "documents",
        "interpreted_intent": "Find the annual leave policy",
        "candidate_document_ids": [],
        "candidate_dataset_ids": [],
        "clarification_question": None,
        "clarification_options": [],
        "reasoning_summary": "Policy language.",
    }
    payload.update(overrides)
    return RoutingDraft.model_validate(payload)


def test_all_five_routing_outcomes():
    catalog, doc_id, dataset_id = _catalog()

    documents = validate_routing_decision(_draft(route="documents", candidate_document_ids=[str(doc_id)]), catalog)
    assert documents.route == "documents"
    assert documents.required_capabilities == ("documents",)
    assert documents.candidate_document_ids == (doc_id,)

    structured = validate_routing_decision(
        _draft(route="structured_data", candidate_dataset_ids=[str(dataset_id)]),
        catalog,
    )
    assert structured.route == "structured_data"
    assert structured.required_capabilities == ("structured_data",)
    assert structured.candidate_dataset_ids == (dataset_id,)

    hybrid = validate_routing_decision(_draft(route="hybrid"), catalog)
    assert hybrid.route == "hybrid"
    assert hybrid.required_capabilities == ("documents", "structured_data")

    clarify = validate_routing_decision(
        _draft(
            route="clarification",
            clarification_question="Which currency should I use?",
            clarification_options=["QAR", "USD"],
        ),
        catalog,
    )
    assert clarify.route == "clarification"
    assert clarify.required_capabilities == ()
    assert clarify.clarification_question == "Which currency should I use?"
    assert clarify.clarification_options == ("QAR", "USD")

    unsupported = validate_routing_decision(_draft(route="unsupported", reasoning_summary="Weather is out of scope."), catalog)
    assert unsupported.route == "unsupported"
    assert unsupported.required_capabilities == ()


def test_invented_ids_are_dropped():
    catalog, doc_id, dataset_id = _catalog()
    invented_doc = str(uuid4())
    invented_dataset = str(uuid4())
    decision = validate_routing_decision(
        _draft(
            route="hybrid",
            candidate_document_ids=[str(doc_id), invented_doc, "not-a-uuid"],
            candidate_dataset_ids=[invented_dataset, str(dataset_id)],
        ),
        catalog,
    )
    assert decision.candidate_document_ids == (doc_id,)
    assert decision.candidate_dataset_ids == (dataset_id,)
    assert invented_doc in decision.dropped_document_ids
    assert "not-a-uuid" in decision.dropped_document_ids
    assert invented_dataset in decision.dropped_dataset_ids
    assert decision.route == "hybrid"


def test_failed_document_ids_are_not_trusted():
    catalog, _doc_id, _dataset_id = _catalog()
    failed = DocumentKnowledgeRef(
        document_id=uuid4(),
        filename="broken.pdf",
        status="failed",
        content_type="application/pdf",
        chunk_count=0,
    )
    catalog = RoutingCatalog(documents=catalog.documents + (failed,), datasets=catalog.datasets)
    decision = validate_routing_decision(
        _draft(route="documents", candidate_document_ids=[str(failed.document_id)]),
        catalog,
    )
    assert decision.candidate_document_ids == ()
    assert str(failed.document_id) in decision.dropped_document_ids


def test_empty_catalogs_force_unsupported():
    empty = RoutingCatalog()
    documents = validate_routing_decision(_draft(route="documents"), empty)
    assert documents.route == "unsupported"
    hybrid = validate_routing_decision(_draft(route="hybrid"), empty)
    assert hybrid.route == "unsupported"
    structured = validate_routing_decision(_draft(route="structured_data"), empty)
    assert structured.route == "structured_data"
    assert structured.required_capabilities == ("structured_data",)


def test_hybrid_degrades_when_only_one_source_exists():
    docs_only, _, _ = _catalog(datasets=False)
    reduced = validate_routing_decision(_draft(route="hybrid"), docs_only)
    assert reduced.route == "documents"
    assert reduced.required_capabilities == ("documents",)

    data_only, _, _ = _catalog(documents=False)
    reduced_data = validate_routing_decision(_draft(route="hybrid"), data_only)
    assert reduced_data.route == "structured_data"
    assert reduced_data.required_capabilities == ("structured_data",)


def test_clarification_without_question_is_unsupported():
    catalog, _, _ = _catalog()
    decision = validate_routing_decision(_draft(route="clarification", clarification_question="  "), catalog)
    assert decision.route == "unsupported"


def test_invalid_routing_payload_is_rejected():
    with pytest.raises(AssistantError) as exc:
        parse_routing_draft({"route": "agents", "interpreted_intent": None})
    assert exc.value.code == "invalid_model_output"

    with pytest.raises(AssistantError) as extra:
        parse_routing_draft(
            {
                "route": "documents",
                "interpreted_intent": None,
                "candidate_document_ids": [],
                "candidate_dataset_ids": [],
                "clarification_question": None,
                "clarification_options": [],
                "reasoning_summary": "",
                "workspace_id": str(uuid4()),
            }
        )
    assert extra.value.code == "invalid_model_output"


def test_router_catalog_omits_document_text_and_rows():
    catalog, _, _ = _catalog()
    payload = dump_routing_catalog(catalog)
    encoded = json.dumps(payload)
    assert "excerpt" not in encoded
    assert "sample_values" not in encoded
    assert "rows" not in encoded
    assert payload["documents"][0]["filename"] == "leave-policy.md"
    assert payload["datasets"][0]["tables"][0]["columns"][0]["source_name"] == "amount"


def _settings(**overrides) -> Settings:
    base = {
        "_env_file": None,
        "openai_api_key": "sk-openai-test",
        "openrouter_api_key": "sk-or-test",
        "rag_llm_provider": "openrouter",
        "rag_llm_model": "meta/muse-ember-1.1:free",
        "rag_llm_base_url": "https://openrouter.ai/api/v1",
        "llm_max_retries": 0,
        "llm_timeout_seconds": 15,
    }
    base.update(overrides)
    return Settings(**base)


def _completion(payload: dict | str, *, finish_reason: str = "stop", refusal: str | None = None):
    content = payload if isinstance(payload, str) else json.dumps(payload)
    return SimpleNamespace(
        choices=[
            SimpleNamespace(
                finish_reason=finish_reason,
                message=SimpleNamespace(content=content, refusal=refusal),
            )
        ]
    )


class _FakeCompletions:
    def __init__(self, outcomes: list) -> None:
        self.calls: list[dict] = []
        self._outcomes = list(outcomes)

    def create(self, **kwargs):
        self.calls.append(kwargs)
        outcome = self._outcomes.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome


class _FakeClient:
    def __init__(self, outcomes: list) -> None:
        self.chat = SimpleNamespace(completions=_FakeCompletions(outcomes))


def test_openrouter_router_uses_strict_json_schema_and_validates_ids():
    catalog, doc_id, dataset_id = _catalog()
    invented = str(uuid4())
    client = _FakeClient(
        [
            _completion(
                {
                    "route": "hybrid",
                    "interpreted_intent": "Policy and spend",
                    "candidate_document_ids": [str(doc_id), invented],
                    "candidate_dataset_ids": [str(dataset_id)],
                    "clarification_question": None,
                    "clarification_options": [],
                    "reasoning_summary": "Needs both sources.",
                }
            )
        ]
    )
    router = OpenAICapabilityRouter(_settings(), client=client)
    decision = decide_route("Reimbursement limits and claims?", catalog, router=router)
    assert decision.route == "hybrid"
    assert decision.candidate_document_ids == (doc_id,)
    assert invented in decision.dropped_document_ids
    request = client.chat.completions.calls[0]
    schema = request["response_format"]["json_schema"]
    assert schema["name"] == "relay_assistant_route"
    assert schema["strict"] is True
    user = json.loads(request["messages"][1]["content"])
    assert user["question"] == "Reimbursement limits and claims?"
    assert "sample_values" not in json.dumps(user["catalog"])
    assert request["extra_body"]["provider"]["require_parameters"] is True


def test_router_rejects_unusable_model_output():
    catalog, _, _ = _catalog()
    client = _FakeClient([_completion("not-json")])
    router = OpenAICapabilityRouter(_settings(), client=client)
    with pytest.raises(AssistantError) as exc:
        decide_route("What is leave policy?", catalog, router=router)
    assert exc.value.code == "invalid_model_output"


def test_blank_question_is_rejected():
    catalog, _, _ = _catalog()

    class _Unused:
        def route(self, question, catalog):
            raise AssertionError("router should not run")

    with pytest.raises(AssistantError) as exc:
        decide_route("   ", catalog, router=_Unused())
    assert exc.value.code == "question_required"


def test_build_router_requires_configuration():
    with pytest.raises(AssistantError) as exc:
        build_capability_router(_settings(openrouter_api_key=None, openai_api_key=None))
    assert exc.value.code == "assistant_not_configured"
