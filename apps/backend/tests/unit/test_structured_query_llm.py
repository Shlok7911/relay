"""Unit tests for OpenRouter/OpenAI structured-query LLM planner and explainer wiring."""

import json
from types import SimpleNamespace
from uuid import uuid4

import pytest

from relay.core.config import Settings
from relay.structured.errors import StructuredError
from relay.structured.query.catalog import CatalogColumn, CatalogTable, WorkspaceCatalog
from relay.structured.query.llm import (
    OpenAIStructuredAnswerExplainer,
    OpenAIStructuredQueryPlanner,
    build_query_planner,
    deterministic_explanation,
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


def _tiny_catalog() -> tuple[WorkspaceCatalog, CatalogTable, CatalogColumn]:
    ds_id = uuid4()
    tid = uuid4()
    col = CatalogColumn(
        id=uuid4(),
        table_id=tid,
        ordinal=0,
        source_name="amount",
        inferred_type="decimal",
        semantic_role="amount",
        semantic_label="Amount",
        semantic_confidence=0.92,
        semantic_origin="system",
        validation_status="inferred",
        null_count=0,
        distinct_count=2,
        duplicate_count=0,
    )
    table = CatalogTable(
        id=tid,
        dataset_id=ds_id,
        dataset_name="Expenses",
        version_id=uuid4(),
        version_number=1,
        filename="expenses.csv",
        name="Expenses",
        position=0,
        row_count=2,
        column_count=1,
        blank_row_count=0,
        suggested_domain="expenses",
        domain_confidence=0.9,
        columns=(col,),
    )
    return WorkspaceCatalog(tables=(table,)), table, col


def test_openrouter_planner_uses_strict_json_schema_and_parses_plan():
    catalog, table, col = _tiny_catalog()
    wire_response = {
        "status": "plan",
        "interpreted_intent": "Sum expenses",
        "clarification_question": None,
        "clarification_options": [],
        "reason": None,
        "plan": {
            "interpreted_intent": "Sum expenses",
            "source": {"dataset_id": str(table.dataset_id), "table_id": str(table.id)},
            "joins": [],
            "select": [],
            "aggregations": [
                {
                    "function": "sum",
                    "table_id": str(table.id),
                    "column_id": str(col.id),
                    "distinct": False,
                    "alias": "total_amount",
                }
            ],
            "filters": None,
            "date_ranges": [],
            "group_by": [],
            "sort": [],
            "limit": 50,
            "date_order": None,
        },
    }
    client = _FakeClient([_completion(wire_response)])
    planner = build_query_planner(_settings(), client=client)

    decision = planner.plan("What is the total amount?", catalog)

    assert decision.status == "plan"
    assert decision.plan is not None
    assert decision.plan.source.table_id == table.id
    call = client.chat.completions.calls[0]
    assert call["model"] == "meta/muse-ember-1.1:free"
    assert call["response_format"]["type"] == "json_schema"
    assert call["response_format"]["json_schema"]["strict"] is True
    assert "store" not in call
    assert call["extra_body"]["provider"] == {"require_parameters": True}
    assert call["extra_body"]["reasoning"] == {"effort": "low"}


def test_malformed_json_and_invalid_schema_are_rejected():
    catalog, _table, _col = _tiny_catalog()

    bad_json = OpenAIStructuredQueryPlanner(_settings(), client=_FakeClient([_completion("{broken")]))
    with pytest.raises(StructuredError) as exc1:
        bad_json.plan("Total?", catalog)
    assert exc1.value.code == "invalid_model_output"

    # Valid JSON, invalid PlannerDecision (status='plan' with null plan)
    bad_plan = OpenAIStructuredQueryPlanner(
        _settings(),
        client=_FakeClient(
            [
                _completion(
                    {
                        "status": "plan",
                        "interpreted_intent": "x",
                        "plan": None,
                        "clarification_question": None,
                        "clarification_options": [],
                        "reason": None,
                    }
                )
            ]
        ),
    )
    with pytest.raises(StructuredError) as exc2:
        bad_plan.plan("Total?", catalog)
    assert exc2.value.code == "invalid_model_output"


def test_truncated_planner_reply_retries_once_and_refusal_does_not_retry():
    catalog, _table, _col = _tiny_catalog()
    clarify = {
        "status": "clarification",
        "interpreted_intent": "Ambiguous expenditure",
        "plan": None,
        "clarification_question": "Which dataset should I use?",
        "clarification_options": ["Expenses", "Invoices"],
        "reason": None,
    }
    retry_client = _FakeClient([_completion('{"status":', finish_reason="length"), _completion(clarify)])
    planner = OpenAIStructuredQueryPlanner(_settings(), client=retry_client)
    decision = planner.plan("Total expenditure?", catalog)
    assert decision.status == "clarification"
    assert len(retry_client.chat.completions.calls) == 2

    refusal_client = _FakeClient([_completion("", refusal="Cannot comply.")])
    refusal_planner = OpenAIStructuredQueryPlanner(_settings(), client=refusal_client)
    with pytest.raises(StructuredError) as exc:
        refusal_planner.plan("Total?", catalog)
    assert exc.value.code == "invalid_model_output"
    assert len(refusal_client.chat.completions.calls) == 1


def test_explainer_and_deterministic_fallback():
    client = _FakeClient([_completion({"answer": "Total expenditure was QAR 1,800 across 3 records."})])
    explainer = OpenAIStructuredAnswerExplainer(_settings(), client=client)
    text = explainer.explain("Total spend?", {"matched_record_count": 3})
    assert "QAR 1,800" in text

    fallback = deterministic_explanation(
        interpreted_intent="Total QAR expenses",
        rows=[{"total": 1800}],
        matched_record_count=3,
        total_row_count=1,
        aggregations=[{"label": "SUM(amount)", "value": 1800, "currency": "QAR"}],
        warnings=[],
        total_excluded=1,
    )
    assert "QAR 1,800" in fallback
    assert "1 cell value(s) were excluded" in fallback
