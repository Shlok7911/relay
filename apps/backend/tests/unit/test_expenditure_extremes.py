"""Multi-source expenditure extremes stay deterministic and currency-safe."""

from uuid import uuid4

from relay.assistant.orchestrator import orchestrate_question
from relay.assistant.plan import validate_routing_decision
from relay.assistant.schemas import RoutingCatalog, RoutingDraft
from relay.structured.query.catalog import CatalogColumn, CatalogTable, DatasetStatusEntry, WorkspaceCatalog
from relay.structured.query.executor import ExclusionCounts, ExecutionResult, QueryExecutionError
from relay.structured.query.expenditure import (
    can_calculate_expenditure_extreme,
    parse_expenditure_extreme,
    try_answer_expenditure_extremes,
)
from relay.structured.query.plan import MAX_LIMIT
from relay.structured.query.service import answer_structured_question

QUESTION = "Which quarter had the highest expenditure?"


def _column(table_id, name, inferred_type, role=None, ordinal=0):
    return CatalogColumn(
        id=uuid4(),
        table_id=table_id,
        ordinal=ordinal,
        source_name=name,
        inferred_type=inferred_type,
        semantic_role=role,
        semantic_label=None,
        semantic_confidence=0.92 if role else None,
        semantic_origin="system" if role else "unresolved",
        validation_status="inferred" if role else "unresolved",
        null_count=0,
        distinct_count=4,
        duplicate_count=1,
    )


def _table(name, specs, *, version=1, domain=None):
    table_id = uuid4()
    columns = tuple(
        _column(table_id, spec[0], spec[1], spec[2] if len(spec) > 2 else None, index)
        for index, spec in enumerate(specs)
    )
    return CatalogTable(
        id=table_id,
        dataset_id=uuid4(),
        dataset_name=name,
        version_id=uuid4(),
        version_number=version,
        filename=f"{name}.csv",
        name=name,
        position=0,
        row_count=12,
        column_count=len(columns),
        blank_row_count=0,
        suggested_domain=domain,
        domain_confidence=0.9 if domain else None,
        columns=columns,
    )


def _status(name, availability="failed"):
    return DatasetStatusEntry(
        dataset_id=uuid4(),
        dataset_name=name,
        availability=availability,
        version_id=uuid4(),
        version_number=1,
        previous_version_id=None,
        filename=f"{name}.csv",
        status=availability,
        error_detail="Validation found blocking errors." if availability == "failed" else None,
        error_count=1 if availability == "failed" else 0,
        warning_count=0,
        reason=f"{name} is {availability}.",
    )


def _catalog(*tables, statuses=()):
    return WorkspaceCatalog(tables=tuple(tables), dataset_statuses=tuple(statuses))


def _result(rows, *, truncated=False):
    return ExecutionResult(
        rows=tuple(rows),
        matched_record_count=len(rows),
        total_row_count=len(rows),
        truncated=truncated,
        duration_ms=1,
        statement_timeout_ms=5000,
        exclusions=ExclusionCounts(),
        warnings=(),
        currencies_observed=(),
    )


def _ledger_rows(validated):
    rows = [
        {"period": "2025-Q1", "currency_code": "QAR", "total_amount": "10.00"},
        {"period": "2025-Q2", "currency_code": "QAR", "total_amount": "10.00"},
        {"period": "2025-Q1", "currency_code": "USD", "total_amount": "99.00"},
        {"period": "2025-Q2", "currency_code": "USD", "total_amount": "4.00"},
    ]
    pinned = _pinned_currency(validated)
    if pinned:
        rows = [
            {key: value for key, value in row.items() if key != "currency_code"}
            for row in rows
            if row["currency_code"] == pinned
        ]
    return rows


def _pinned_currency(validated):
    filters = validated.plan.filters
    if filters is None:
        return None
    for condition in filters.conditions:
        if condition.operator == "eq":
            return str(condition.value)
    return None


def _execute_factory(answers, calls):
    def _execute(session, workspace_id, validated):
        calls.append(validated)
        assert validated.plan.limit == MAX_LIMIT
        assert validated.plan.limit != 1
        name = validated.source_table.dataset_name
        if name == "broken_ledger":
            raise QueryExecutionError("query_failed", "This source failed.")
        if name not in answers:
            raise AssertionError(f"unexpected query for {name}")
        payload = answers[name]
        if callable(payload):
            payload = payload(validated)
        return _result(payload)

    return _execute


def _ask(catalog, question=QUESTION, answers=None, truncated_names=()):
    calls = []
    prepared = answers or {}

    def _execute(session, workspace_id, validated):
        calls.append(validated)
        name = validated.source_table.dataset_name
        if name in truncated_names:
            return _result([], truncated=True)
        if name not in prepared:
            raise AssertionError(name)
        payload = prepared[name]
        rows = payload(validated) if callable(payload) else payload
        return _result(rows)

    response = try_answer_expenditure_extremes(
        object(),
        uuid4(),
        question,
        catalog,
        started=0,
        execute=_execute,
    )
    return response, calls


def _lines(response):
    return [line[2:] for line in response.answer.splitlines() if line.startswith("- ")]


def test_plain_question_is_calculated_and_a_filtered_question_is_not():
    catalog = _catalog(_table("expense_transactions", [("amount", "decimal", "amount")]))
    assert parse_expenditure_extreme(QUESTION) is not None
    assert can_calculate_expenditure_extreme(QUESTION, catalog) is True
    assert can_calculate_expenditure_extreme("Which quarter had the highest Engineering expenditure?", catalog) is False
    assert parse_expenditure_extreme("Which quarter had the highest expenditure according to the policy?") is None
    assert parse_expenditure_extreme("What was total expenditure?") is None


def test_sources_currencies_and_metrics_stay_separate():
    ledger = _table(
        "expense_transactions",
        [
            ("transaction_date", "date", "transaction_date"),
            ("amount", "decimal", "amount"),
            ("currency", "string", "currency"),
        ],
        version=3,
        domain="expenses",
    )
    budgets = _table(
        "department_budgets_quarterly",
        [
            ("fiscal_year", "integer"),
            ("fiscal_quarter", "string"),
            ("quarterly_allocation", "decimal"),
            ("actual_expenditure", "decimal"),
            ("forecast_expenditure", "decimal"),
        ],
        version=2,
    )
    summary = _table(
        "financial_quarterly_summary",
        [
            ("fiscal_year", "integer"),
            ("fiscal_quarter", "string"),
            ("revenue_usd", "decimal"),
            ("operating_expenses_usd", "decimal"),
            ("capex_usd", "decimal"),
        ],
        version=1,
    )
    invoices = _table(
        "invoices",
        [
            ("invoice_date", "date", "invoice_date"),
            ("amount", "decimal", "amount"),
            ("currency", "string", "currency"),
        ],
        domain="invoices",
    )
    catalog = _catalog(
        ledger,
        budgets,
        summary,
        invoices,
        statuses=(_status("employees"), _status("operations_upload")),
    )
    response, calls = _ask(
        catalog,
        answers={
            "expense_transactions": _ledger_rows,
            "department_budgets_quarterly": [
                {"period_year": 2024, "period_quarter": "Q1", "total_amount": "5.00"},
                {"period_year": 2024, "period_quarter": "Q2", "total_amount": "8.00"},
            ],
            "financial_quarterly_summary": [
                {"period_year": 2024, "period_quarter": "Q3", "total_amount": "20.00"},
                {"period_year": 2024, "period_quarter": "Q4", "total_amount": "50.00"},
            ],
        },
    )
    assert response is not None
    assert response.status == "answered"
    assert response.deterministic_extreme is True
    queried = {call.source_table.dataset_name for call in calls}
    assert queried == {
        "expense_transactions",
        "department_budgets_quarterly",
        "financial_quarterly_summary",
    }
    assert "invoices" not in queried
    text = response.answer
    assert "2025-Q1" in text and "2025-Q2" in text
    assert "tied" in text
    assert "QAR" in text and "USD" in text
    assert "99.00" in text
    assert "Not recorded" in text
    assert "8.00" in text
    assert "operating expenses" in text
    assert "50.00" in text
    assert "budget allocation" in text
    assert "forecast expenditure" in text
    assert "not actual expenditure" in text
    assert "capex_usd" in text
    assert "invoice" in text.lower()
    assert "employees" in text
    assert "version 3" in text and "version 2" in text and "version 1" in text
    qar = next(line for line in _lines(response) if "actual expenditure — QAR" in line)
    usd = next(line for line in _lines(response) if "actual expenditure — USD" in line)
    assert "99.00" not in qar
    assert "10.00" in qar and "2025-Q1" in qar and "2025-Q2" in qar
    assert "2025-Q1" in usd and "99.00" in usd and "2025-Q2" not in usd
    periods = {row["period"] for row in response.rows if row["currency"] == "QAR"}
    assert periods == {"2025-Q1", "2025-Q2"}
    assert {row["tie"] for row in response.rows if row["currency"] == "QAR"} == {"yes"}


def test_explicit_currency_does_not_include_other_currencies():
    ledger = _table(
        "expense_transactions",
        [
            ("transaction_date", "date", "transaction_date"),
            ("amount", "decimal", "amount"),
            ("currency", "string", "currency"),
        ],
        domain="expenses",
    )
    response, calls = _ask(
        _catalog(ledger),
        question="Which quarter had the highest QAR expenditure?",
        answers={"expense_transactions": _ledger_rows},
    )
    assert response.status == "answered"
    assert len(calls) == 1
    assert _pinned_currency(calls[0]) == "QAR"
    assert "USD" not in response.answer
    assert "99.00" not in response.answer
    assert "QAR" in response.answer


def test_explicit_source_limits_the_query():
    ledger = _table(
        "expense_transactions",
        [
            ("transaction_date", "date", "transaction_date"),
            ("amount", "decimal", "amount"),
            ("currency", "string", "currency"),
        ],
        domain="expenses",
    )
    summary = _table(
        "financial_quarterly_summary",
        [
            ("fiscal_year", "integer"),
            ("fiscal_quarter", "string"),
            ("operating_expenses_usd", "decimal"),
        ],
    )
    response, calls = _ask(
        _catalog(ledger, summary),
        question="Which quarter had the highest expenditure in expense transactions?",
        answers={"expense_transactions": _ledger_rows},
    )
    assert {call.source_table.dataset_name for call in calls} == {"expense_transactions"}
    assert "operating expenses" not in response.answer


def test_lowest_quarter_uses_the_minimum():
    ledger = _table(
        "expense_transactions",
        [
            ("transaction_date", "date", "transaction_date"),
            ("amount", "decimal", "amount"),
            ("currency", "string", "currency"),
        ],
        domain="expenses",
    )
    response, _calls = _ask(
        _catalog(ledger),
        question="Which quarter had the lowest expenditure?",
        answers={"expense_transactions": _ledger_rows},
    )
    usd = next(line for line in _lines(response) if "USD" in line)
    assert "lowest" in usd
    assert "2025-Q2" in usd
    assert "4.00" in usd
    assert "99.00" not in usd


def test_empty_and_null_results_do_not_invent_a_winner():
    empty = _table(
        "expense_transactions",
        [
            ("transaction_date", "date", "transaction_date"),
            ("amount", "decimal", "amount"),
            ("currency", "string", "currency"),
        ],
        domain="expenses",
    )
    response, _calls = _ask(_catalog(empty), answers={"expense_transactions": []})
    assert "cannot be identified" in response.answer
    assert response.rows == []

    response, _calls = _ask(
        _catalog(empty),
        answers={
            "expense_transactions": [
                {"period": "2025-Q1", "currency_code": "QAR", "total_amount": None},
                {"period": "2025-Q2", "currency_code": "QAR", "total_amount": None},
            ]
        },
    )
    assert "no numeric" in response.answer
    assert response.rows == []


def test_ambiguous_metrics_ask_for_clarification_without_querying():
    ambiguous = _table(
        "expense_transactions",
        [
            ("transaction_date", "date", "transaction_date"),
            ("amount", "decimal", "amount"),
            ("total_amount", "decimal", "amount"),
            ("currency", "string", "currency"),
        ],
        domain="expenses",
    )
    calls = []
    response = try_answer_expenditure_extremes(
        object(),
        uuid4(),
        QUESTION,
        _catalog(ambiguous),
        started=0,
        execute=_execute_factory({}, calls),
    )
    assert response.status == "clarification_needed"
    assert calls == []
    assert "amount" in response.answer


def test_one_failing_source_does_not_drop_another():
    good = _table(
        "expense_transactions",
        [
            ("transaction_date", "date", "transaction_date"),
            ("amount", "decimal", "amount"),
            ("currency", "string", "currency"),
        ],
        domain="expenses",
    )
    broken = _table(
        "broken_ledger",
        [
            ("transaction_date", "date", "transaction_date"),
            ("amount", "decimal", "amount"),
            ("currency", "string", "currency"),
        ],
        domain="expenses",
    )
    calls = []
    response = try_answer_expenditure_extremes(
        object(),
        uuid4(),
        QUESTION,
        _catalog(good, broken),
        started=0,
        execute=_execute_factory({"expense_transactions": _ledger_rows, "broken_ledger": []}, calls),
    )
    assert response.status == "answered"
    assert "99.00" in response.answer
    assert "could not be queried" in response.answer
    assert len(calls) == 2


def test_truncated_groups_do_not_declare_a_winner():
    ledger = _table(
        "expense_transactions",
        [
            ("transaction_date", "date", "transaction_date"),
            ("amount", "decimal", "amount"),
            ("currency", "string", "currency"),
        ],
        domain="expenses",
    )
    response, _calls = _ask(_catalog(ledger), truncated_names={"expense_transactions"})
    assert "truncated" in response.answer
    assert response.rows == []
    assert response.execution.truncated is True


def test_three_way_tie_names_every_period():
    ledger = _table(
        "expense_transactions",
        [
            ("transaction_date", "date", "transaction_date"),
            ("amount", "decimal", "amount"),
            ("currency", "string", "currency"),
        ],
        domain="expenses",
    )
    response, _calls = _ask(
        _catalog(ledger),
        answers={
            "expense_transactions": [
                {"period": "2025-Q1", "currency_code": "QAR", "total_amount": "5.00"},
                {"period": "2025-Q2", "currency_code": "QAR", "total_amount": "5.00"},
                {"period": "2025-Q3", "currency_code": "QAR", "total_amount": "5.00"},
            ]
        },
    )
    assert [row["period"] for row in response.rows] == ["2025-Q1", "2025-Q2", "2025-Q3"]
    assert "2025-Q1" in response.answer and "2025-Q2" in response.answer and "2025-Q3" in response.answer


def test_forecast_question_does_not_use_actuals():
    budgets = _table(
        "department_budgets_quarterly",
        [
            ("fiscal_year", "integer"),
            ("fiscal_quarter", "string"),
            ("actual_expenditure", "decimal"),
            ("forecast_expenditure", "decimal"),
        ],
    )
    response, calls = _ask(
        _catalog(budgets),
        question="Which quarter had the highest forecast expenditure?",
        answers={
            "department_budgets_quarterly": [
                {"period_year": 2024, "period_quarter": "Q1", "total_amount": "3.00"},
                {"period_year": 2024, "period_quarter": "Q4", "total_amount": "9.00"},
            ]
        },
    )
    assert len(calls) == 1
    assert calls[0].plan.aggregations[0].column_id == next(
        column.id for column in budgets.columns if column.source_name == "forecast_expenditure"
    )
    assert "forecast expenditure" in response.answer
    assert "9.00" in response.answer
    assert "actual expenditure" not in response.answer


def test_forecast_question_does_not_invent_forecast_columns():
    invoices = _table(
        "invoices",
        [
            ("invoice_date", "date", "invoice_date"),
            ("amount", "decimal", "amount"),
            ("currency", "string", "currency"),
        ],
        domain="invoices",
    )
    budgets = _table(
        "department_budgets_quarterly",
        [
            ("fiscal_year", "integer"),
            ("fiscal_quarter", "string"),
            ("forecast_expenditure", "decimal"),
        ],
    )
    response, calls = _ask(
        _catalog(invoices, budgets),
        question="Which quarter had the highest forecast expenditure?",
        answers={
            "department_budgets_quarterly": [
                {"period_year": 2024, "period_quarter": "Q1", "total_amount": "1.00"},
                {"period_year": 2024, "period_quarter": "Q2", "total_amount": "2.00"},
            ]
        },
    )
    assert {call.source_table.dataset_name for call in calls} == {"department_budgets_quarterly"}
    assert "invoices has forecast" not in response.answer


def test_service_skips_the_planner(monkeypatch):
    ledger = _table(
        "expense_transactions",
        [
            ("transaction_date", "date", "transaction_date"),
            ("amount", "decimal", "amount"),
            ("currency", "string", "currency"),
        ],
        domain="expenses",
    )
    catalog = _catalog(ledger)
    monkeypatch.setattr("relay.structured.query.service.load_workspace_catalog", lambda *args, **kwargs: catalog)

    def explode(*args, **kwargs):
        raise AssertionError("the planner must not run")

    monkeypatch.setattr("relay.structured.query.service.build_query_planner", explode)
    monkeypatch.setattr(
        "relay.structured.query.expenditure.execute_validated_plan",
        _execute_factory({"expense_transactions": _ledger_rows}, []),
    )
    response = answer_structured_question(object(), uuid4(), QUESTION)
    assert response.deterministic_extreme is True
    assert "QAR" in response.answer and "USD" in response.answer


def test_assistant_router_is_not_called_for_an_unscoped_extreme(monkeypatch):
    ledger = _table(
        "expense_transactions",
        [
            ("transaction_date", "date", "transaction_date"),
            ("amount", "decimal", "amount"),
            ("currency", "string", "currency"),
        ],
        domain="expenses",
    )
    monkeypatch.setattr(
        "relay.assistant.orchestrator.load_workspace_catalog",
        lambda session, workspace_id: _catalog(ledger),
    )

    class Router:
        def __init__(self):
            self.calls = []

        def route(self, question, catalog):
            self.calls.append(question)
            return validate_routing_decision(
                RoutingDraft(
                    route="clarification",
                    clarification_question="Which dataset?",
                    clarification_options=["Expenses"],
                    reasoning_summary="ambiguous",
                ),
                catalog,
            )

    router = Router()
    seen = []

    def structured(session, workspace_id, question):
        seen.append(question)
        from relay.schemas.structured_query import ExecutionMetadataView, StructuredQueryResponse

        return StructuredQueryResponse(
            status="answered",
            question=question,
            answer="Highest expenditure by source",
            deterministic_extreme=True,
            execution=ExecutionMetadataView(duration_ms=1, statement_timeout_ms=5000, row_limit=200),
        )

    result = orchestrate_question(
        object(),
        uuid4(),
        QUESTION,
        router=router,
        catalog=RoutingCatalog(),
        query_structured=structured,
    )
    assert router.calls == []
    assert result.routing.route == "structured_data"
    assert seen == [QUESTION]


def test_policy_expenditure_question_still_uses_the_router(monkeypatch):
    monkeypatch.setattr(
        "relay.assistant.orchestrator.load_workspace_catalog",
        lambda session, workspace_id: (_ for _ in ()).throw(AssertionError("catalog should not load")),
    )

    class Router:
        def __init__(self):
            self.calls = []

        def route(self, question, catalog):
            self.calls.append(question)
            return validate_routing_decision(
                RoutingDraft(route="documents", reasoning_summary="policy"),
                catalog,
            )

    router = Router()
    result = orchestrate_question(
        object(),
        uuid4(),
        "Which quarter had the highest expenditure according to the policy?",
        router=router,
        catalog=RoutingCatalog(),
        retrieve_documents=lambda *args, **kwargs: None,
    )
    assert router.calls
    assert result.routing.route == "unsupported"


def test_active_application_source_has_no_nexora_identity():
    from pathlib import Path

    root = Path(__file__).resolve().parents[2] / "src"
    hits = []
    for path in root.rglob("*.py"):
        text = path.read_text(encoding="utf-8")
        if "nexora" in text.lower():
            hits.append(str(path.relative_to(root.parent.parent)))
    assert hits == []
