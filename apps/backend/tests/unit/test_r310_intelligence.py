"""R3.10 reporting-currency intent and conversion execution."""

from datetime import date, datetime, timezone
from decimal import Decimal
from uuid import uuid4

from relay.fx.convert import convert_amount
from relay.fx.memory import MemoryRateBook
from relay.fx.provider import RateQuote
from relay.structured.query.catalog import CatalogColumn, CatalogTable, WorkspaceCatalog
from relay.structured.query.executor import ExclusionCounts, ExecutionResult
from relay.structured.query.intelligence import try_answer_with_intelligence, understand_question
from relay.structured.query.service import answer_structured_question
from relay.structured.query.plan import PlannerDecision, StructuredQueryPlan, TableRef, AggregationSpec, ColumnSelection


def _column(table_id, name, inferred_type, role=None, ordinal=0):
    return CatalogColumn(
        id=uuid4(),
        table_id=table_id,
        ordinal=ordinal,
        source_name=name,
        inferred_type=inferred_type,
        semantic_role=role,
        semantic_label=None,
        semantic_confidence=0.9 if role else None,
        semantic_origin="system" if role else "unresolved",
        validation_status="inferred" if role else "unresolved",
        null_count=0,
        distinct_count=4,
        duplicate_count=1,
    )


def _table(name, specs, domain=None, currency=None):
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
        version_number=1,
        filename=f"{name}.csv",
        name=name,
        position=0,
        row_count=10,
        column_count=len(columns),
        blank_row_count=0,
        suggested_domain=domain,
        domain_confidence=0.9 if domain else None,
        columns=columns,
        dataset_currency_code=currency,
        dataset_currency_provenance="source_column" if currency else None,
    )


def _ledger():
    return _table(
        "expense_transactions",
        [
            ("transaction_date", "date", "transaction_date"),
            ("department", "string", "department"),
            ("amount", "decimal", "amount"),
            ("currency", "string", "currency"),
        ],
        "expenses",
    )


def _quote(base, quote, rate, on):
    return RateQuote(
        base_currency=base,
        quote_currency=quote,
        rate=Decimal(rate),
        requested_date=on,
        observation_date=on,
        provider="frankfurter",
        rate_type="reference",
        fetched_at=datetime(2026, 1, 1, tzinfo=timezone.utc),
    )


def test_in_usd_is_reporting_currency_not_a_source_filter():
    found = understand_question(
        "Show 2025 transaction expenditure in USD.",
        WorkspaceCatalog(tables=(_ledger(),)),
        today=date(2026, 12, 14),
    )
    assert found.action == "answer"
    assert found.reporting_currency == "USD"
    assert found.conversion_mode == "historical"
    assert not any(item.kind == "currency" for item in found.filters)


def test_only_qar_stays_a_source_filter():
    found = understand_question(
        "Show only QAR transaction expenditure in 2025.",
        WorkspaceCatalog(tables=(_ledger(),)),
        today=date(2026, 12, 14),
    )
    assert found.action == "answer"
    assert any(item.kind == "currency" and item.value == "QAR" for item in found.filters)


def test_unknown_budget_currency_is_not_converted():
    budgets = _table(
        "department_budgets_quarterly",
        [
            ("fiscal_year", "integer", "budget_period"),
            ("department", "string", "department"),
            ("quarterly_allocation", "decimal", None),
        ],
        "budgets",
    )
    found = understand_question(
        "What is the Engineering budget in QAR?",
        WorkspaceCatalog(tables=(budgets,)),
        today=date(2026, 12, 14),
    )
    assert found.action == "clarify"
    assert "currency" in (found.message or "").lower()


def test_spot_conversion_is_current_and_indicative():
    book = MemoryRateBook([_quote("GBP", "USD", "1.25", date(2026, 12, 11))])
    response = try_answer_with_intelligence(
        object(),
        uuid4(),
        "What is GBP 100000 in USD today?",
        WorkspaceCatalog(tables=(_ledger(),)),
        started=0,
        today=date(2026, 12, 14),
        rates=book,
    )
    assert response is not None
    assert response.status == "answered"
    assert "indicative" in response.answer.lower()
    assert "reference" in response.answer.lower()
    assert "settlement" in response.answer.lower() or "accounting" in response.answer.lower()
    expected = convert_amount(
        Decimal("100000"), "GBP", "USD", mode="current", book=book, today=date(2026, 12, 14)
    )
    assert str(expected.converted_amount) in response.answer


def test_accounting_valuation_wording_uses_the_existing_gate():
    response = try_answer_with_intelligence(
        object(),
        uuid4(),
        "Give me an accounting-approved valuation of QAR 100,000 in USD.",
        WorkspaceCatalog(tables=(_ledger(),)),
        started=0,
        today=date(2026, 12, 14),
        rates=MemoryRateBook(),
    )
    assert response is not None
    assert response.status == "unsupported"
    assert response.row_count == 0 or not response.rows
    assert "accounting" in response.answer.lower()


def test_qar_spot_conversion_is_explicitly_unavailable():
    response = try_answer_with_intelligence(
        object(),
        uuid4(),
        "What is QAR 100000 in USD today?",
        WorkspaceCatalog(tables=(_ledger(),)),
        started=0,
        today=date(2026, 12, 14),
        rates=MemoryRateBook(),
    )
    assert response is not None
    assert response.status == "unsupported"
    assert "rate" in response.answer.lower() or "qar" in response.answer.lower()


def test_historical_conversion_aggregates_after_per_row_rates():
    table = _ledger()
    catalog = WorkspaceCatalog(tables=(table,))
    on = date(2025, 1, 8)
    book = MemoryRateBook(
        [
            _quote("GBP", "USD", "1.20", on),
            _quote("EUR", "USD", "1.10", on),
        ]
    )

    def _execute(session, workspace_id, validated):
        return ExecutionResult(
            rows=(
                {"fx_date": "2025-01-08", "currency_code": "GBP", "total_amount": "100.00", "department": "Engineering"},
                {"fx_date": "2025-01-08", "currency_code": "EUR", "total_amount": "50.00", "department": "Engineering"},
            ),
            matched_record_count=2,
            total_row_count=2,
            truncated=False,
            duration_ms=1,
            statement_timeout_ms=5000,
            exclusions=ExclusionCounts(),
            warnings=(),
            currencies_observed=("GBP", "EUR"),
        )

    response = try_answer_with_intelligence(
        object(),
        uuid4(),
        "Show 2025 transaction expenditure in USD.",
        catalog,
        started=0,
        execute=_execute,
        today=date(2026, 12, 14),
        rates=book,
    )
    assert response is not None
    assert response.status == "answered"
    assert response.conversion is not None
    assert response.conversion.mode == "historical"
    assert response.conversion.provider == "frankfurter"
    assert "120.00" in {row["total_amount"] for row in response.rows} or "175.00" in {
        row["total_amount"] for row in response.rows
    }
    assert "GBP" in response.answer
    assert "EUR" in response.answer
    assert "reference" in response.answer.lower()


def test_workspace_default_is_disclosed_and_overridden():
    found = understand_question(
        "What was our transaction expenditure in 2025?",
        WorkspaceCatalog(tables=(_ledger(),)),
        today=date(2026, 12, 14),
        reporting_currency_code="USD",
    )
    assert found.reporting_currency == "USD"
    assert found.reporting_origin == "workspace_default"
    override = understand_question(
        "Show 2025 transaction expenditure in EUR.",
        WorkspaceCatalog(tables=(_ledger(),)),
        today=date(2026, 12, 14),
        reporting_currency_code="USD",
    )
    assert override.reporting_currency == "EUR"
    assert override.reporting_origin == "user"


def test_llm_planner_path_uses_configured_headcount(monkeypatch):
    from types import SimpleNamespace
    directory = _table(
        "employee_directory",
        [("employee_id", "string", "employee_id"), ("department", "string", "department")],
        "employees",
    )
    reference = _table(
        "employee_reference",
        [("employee_ref", "string", None), ("department", "string", "department")],
        "employees",
    )
    catalog = WorkspaceCatalog(tables=(directory, reference))

    class _Planner:
        def plan(self, question, catalog, date_order=None):
            return PlannerDecision(
                status="plan",
                interpreted_intent="wrong roster",
                plan=StructuredQueryPlan(
                    interpreted_intent="count",
                    source=TableRef(dataset_id=reference.dataset_id, table_id=reference.id),
                    aggregations=[AggregationSpec(function="count", table_id=reference.id, alias="record_count")],
                ),
            )

    monkeypatch.setattr("relay.structured.query.service.load_workspace_catalog", lambda *args, **kwargs: catalog)
    monkeypatch.setattr(
        "relay.structured.governance.resolve_headcount_source",
        lambda session, workspace_id: SimpleNamespace(
            status="configured", dataset_id=directory.dataset_id, dataset_name="employee_directory", reason=None
        ),
    )
    monkeypatch.setattr(
        "relay.structured.governance.get_reporting_currency",
        lambda session, workspace_id: SimpleNamespace(status="unconfigured", currency_code=None),
    )

    def _execute(session, workspace_id, validated, timeout_ms=5000):
        assert validated.source_table.dataset_id == directory.dataset_id
        return ExecutionResult(
            rows=({"record_count": 3},),
            matched_record_count=3,
            total_row_count=3,
            truncated=False,
            duration_ms=1,
            statement_timeout_ms=5000,
            exclusions=ExclusionCounts(),
            warnings=(),
            currencies_observed=(),
        )

    monkeypatch.setattr("relay.structured.query.service.execute_validated_plan", _execute)
    monkeypatch.setattr("relay.structured.query.intelligence.execute_validated_plan", _execute)
    response = answer_structured_question(
        object(),
        uuid4(),
        "What's our total headcount?",
        planner=_Planner(),
    )
    assert response.status == "answered"
    assert response.matched_record_count == 3
    assert response.datasets_used[0].dataset_id == directory.dataset_id
