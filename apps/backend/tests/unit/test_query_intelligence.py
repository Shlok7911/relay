"""R3.6 metric, filter, recovery, and clarification behavior."""

from datetime import date
from uuid import uuid4

import pytest

from relay.structured.query.catalog import CatalogColumn, CatalogTable, WorkspaceCatalog
from relay.structured.query.executor import ExclusionCounts, ExecutionResult
from relay.structured.query.intelligence import build_plan, understand_question
from relay.structured.query.plan import (
    AggregationSpec,
    ColumnSelection,
    FilterCondition,
    FilterGroup,
    PlannerDecision,
    StructuredQueryPlan,
    TableRef,
)
from relay.structured.query.recovery import MAX_RECOVERY_ATTEMPTS, attempt_recovery
from relay.structured.query.service import answer_structured_question
from relay.structured.query.temporal import check_temporal_compatibility
from relay.structured.query.validate import PlanValidationError, validate_plan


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


def _table(name, specs, domain=None):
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
    )


def _catalog(*tables):
    return WorkspaceCatalog(tables=tuple(tables))


def _ledger():
    return _table(
        "expense_transactions",
        [
            ("transaction_date", "date", "transaction_date"),
            ("department", "string", "department"),
            ("vendor_name", "string", "vendor_name"),
            ("amount", "decimal", "amount"),
            ("currency", "string", "currency"),
        ],
        "expenses",
    )


def _operating():
    return _table(
        "financial_quarterly_summary",
        [
            ("fiscal_year", "integer", "budget_period"),
            ("fiscal_quarter", "string", None),
            ("operating_expenses_usd", "decimal", None),
        ],
    )


def _projects():
    return _table(
        "project_register",
        [
            ("project_name", "string", "project_name"),
            ("start_date", "date", "project_start_date"),
            ("actual_expenditure", "decimal", None),
            ("approved_budget", "decimal", None),
        ],
        "projects",
    )


def _budgets():
    return _table(
        "department_budgets_quarterly",
        [
            ("fiscal_year", "integer", "budget_period"),
            ("fiscal_quarter", "string", None),
            ("department", "string", "department"),
            ("annual_approved_budget", "decimal", None),
            ("quarterly_allocation", "decimal", None),
        ],
        "budgets",
    )


def _invoices():
    return _table(
        "invoices",
        [
            ("invoice_date", "date", "invoice_date"),
            ("due_date", "date", "due_date"),
            ("vendor_name", "string", "vendor_name"),
            ("payment_status", "string", None),
            ("total_amount", "decimal", "amount"),
            ("currency", "string", "currency"),
        ],
        "invoices",
    )


def _payments():
    return _table(
        "payments",
        [
            ("payment_date", "date", "payment_date"),
            ("amount", "decimal", "amount"),
            ("currency", "string", "currency"),
        ],
    )


def _employees():
    return _table(
        "employees",
        [("hire_date", "date", "hire_date"), ("department", "string", "department")],
        "employees",
    )


def _northstar():
    return _catalog(_ledger(), _operating(), _projects(), _budgets(), _invoices(), _payments(), _employees())


def _understand(question, catalog=None):
    return understand_question(question, catalog or _northstar(), today=date(2026, 12, 14))


def test_metrics_stay_distinct():
    catalog = _northstar()
    transaction = _understand("What was our transaction expenditure in 2025?", catalog)
    operating = _understand("What were our reported operating expenses?", catalog)
    project = _understand("What is total project expenditure?", catalog)
    budget = _understand("What is the Engineering quarterly budget?", catalog)
    invoices = _understand("Show invoice totals by month.", catalog)
    payments = _understand("Show payments by month.", catalog)
    assert transaction.metric_id == "transaction_expenditure"
    assert transaction.primary.table.dataset_name == "expense_transactions"
    assert transaction.primary.date_column.semantic_role == "transaction_date"
    assert operating.metric_id == "operating_expenses"
    assert operating.primary.table.dataset_name == "financial_quarterly_summary"
    assert project.metric_id == "project_expenditure"
    assert project.action == "answer"
    assert project.grain is None
    assert budget.metric_id == "department_budget"
    assert budget.primary.measure_stem == "quarterly_allocation"
    assert invoices.metric_id == "invoice_total"
    assert invoices.primary.date_column.semantic_role == "invoice_date"
    assert payments.metric_id == "payment"
    assert payments.primary.date_column.semantic_role == "payment_date"


def test_expenditure_wording_does_not_collapse_operating_expenses():
    found = _understand("Show expenditure by quarter in 2025.")
    assert found.metric_id == "transaction_expenditure"
    assert found.primary.date_column.semantic_role == "transaction_date"
    operating = _understand("Show operating expenses by quarter.")
    assert operating.metric_id == "operating_expenses"
    assert operating.primary.date_column is None


def test_temporal_compatibility_uses_the_metric_date():
    catalog = _northstar()
    assert _understand("Show our transaction expenditure by quarter in 2025.", catalog).grain == "quarter"
    assert _understand("Show invoice totals by month.", catalog).primary.date_column.source_name == "invoice_date"
    payments = _understand("Show payments by month.", catalog)
    assert payments.primary.date_column.semantic_role == "payment_date"
    employees = _understand("How many employees joined each year?", catalog)
    assert employees.metric_id == "employee_count"
    assert employees.primary.date_column.semantic_role == "hire_date"
    projects = _understand("Show project counts by quarter.", catalog)
    assert projects.metric_id == "project_count"
    assert projects.primary.date_column.semantic_role == "project_start_date"
    blocked = _understand("Show project expenditure by quarter.", catalog)
    assert blocked.action == "clarification_needed" or blocked.action == "clarify"
    assert "project register" in blocked.message
    assert "quarterly" in blocked.message
    assert "project start" not in blocked.message.lower() or "cannot" in blocked.message


def test_project_expenditure_date_is_not_a_project_start_date():
    table = _projects()
    catalog = _catalog(table)
    amount = next(column for column in table.columns if column.source_name == "actual_expenditure")
    started = next(column for column in table.columns if column.semantic_role == "project_start_date")
    plan = StructuredQueryPlan(
        interpreted_intent="project expenditure by quarter",
        source=TableRef(dataset_id=table.dataset_id, table_id=table.id),
        select=[
            ColumnSelection(table_id=table.id, column_id=started.id, alias="period", time_grain="quarter")
        ],
        aggregations=[AggregationSpec(function="sum", table_id=table.id, column_id=amount.id, alias="total_amount")],
        group_by=[
            ColumnSelection(table_id=table.id, column_id=started.id, alias="period", time_grain="quarter")
        ],
    )
    with pytest.raises(PlanValidationError) as exc:
        check_temporal_compatibility("Show project expenditure by quarter.", validate_plan(plan, catalog))
    assert exc.value.code == "incompatible_date_role"
    assert "project start date" in exc.value.message.lower()


def test_operating_expenses_do_not_require_a_transaction_date():
    table = _operating()
    catalog = _catalog(table)
    amount = next(column for column in table.columns if column.source_name == "operating_expenses_usd")
    year = next(column for column in table.columns if column.source_name == "fiscal_year")
    quarter = next(column for column in table.columns if column.source_name == "fiscal_quarter")
    plan = StructuredQueryPlan(
        interpreted_intent="operating expenses by quarter",
        source=TableRef(dataset_id=table.dataset_id, table_id=table.id),
        select=[
            ColumnSelection(table_id=table.id, column_id=year.id, alias="period_year"),
            ColumnSelection(table_id=table.id, column_id=quarter.id, alias="period_quarter"),
        ],
        aggregations=[AggregationSpec(function="sum", table_id=table.id, column_id=amount.id, alias="total_amount")],
        group_by=[
            ColumnSelection(table_id=table.id, column_id=year.id, alias="period_year"),
            ColumnSelection(table_id=table.id, column_id=quarter.id, alias="period_quarter"),
        ],
    )
    check_temporal_compatibility("Show operating expenses by quarter.", validate_plan(plan, catalog))


def test_function_words_are_not_read_as_departments():
    quarter = _understand("What are operating expenses by quarter for FY2026?")
    assert quarter.metric_id == "operating_expenses"
    assert quarter.grain == "quarter"
    assert quarter.period_label == "2026"
    assert not any(item.kind == "department" for item in quarter.filters)
    plan = build_plan(quarter, quarter.primary)
    assert plan is not None and plan.filters is not None
    assert {item.value for item in plan.filters.conditions} == {2026}
    spend = _understand("What is transaction expenditure by department in 2025?")
    assert spend.metric_id == "transaction_expenditure"
    assert spend.group_by == ("department",)
    assert not any(item.value in {"is", "are"} for item in spend.filters)


def test_filters_are_kept_and_unsupported_filters_are_not_dropped():
    found = _understand("Show Engineering expenditure above 10,000 QAR in 2025.")
    assert found.action == "answer"
    assert found.metric_id == "transaction_expenditure"
    kinds = {item.kind: item for item in found.filters}
    assert kinds["department"].value == "Engineering"
    assert kinds["amount"].operator == "gt"
    assert kinds["amount"].value == "10000"
    assert kinds["currency"].value == "QAR"
    assert found.period_label == "2025"
    assert found.grain is None
    paid = _understand("Show paid invoices above 50,000 in 2025 for vendor X.")
    paid_kinds = {item.kind: item for item in paid.filters}
    assert paid.metric_id == "invoice_total"
    assert paid_kinds["status"].value == "Paid"
    assert paid_kinds["amount"].value == "50000"
    assert paid_kinds["vendor"].value == "X"
    assert paid.period_label == "2025"
    only_budget = _table(
        "department_budgets_quarterly",
        [
            ("department", "string", "department"),
            ("quarterly_allocation", "decimal", None),
        ],
        "budgets",
    )
    excluded = understand_question("Show department budgets excluding Marketing", _catalog(only_budget))
    assert excluded.action == "answer"
    assert any(
        item.kind == "department" and item.operator == "neq" and item.value == "Marketing" for item in excluded.filters
    )
    missing = _understand("Show expenditure for region North")
    assert missing.action == "clarify"
    assert "region" in (missing.message or "").lower()


def test_vendor_quarter_extreme_keeps_vendor_grouping():
    found = _understand("Which vendor had the highest expenditure in each quarter?")
    assert found.metric_id == "transaction_expenditure"
    assert found.group_by == ("vendor",)
    assert found.grain == "quarter"
    assert found.extreme == "max"
    assert found.per_period is True


def test_ambiguous_spend_and_missing_currency_ask_specific_questions():
    ambiguous = _understand("How much did we spend last quarter?")
    assert ambiguous.action == "clarify"
    assert ambiguous.message == "Do you mean transaction-level expenditure or reported operating expenses?"
    assert "Transaction-level expenditure" in ambiguous.options
    assert "Reported operating expenses" in ambiguous.options
    no_currency = _table(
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
        _catalog(no_currency),
        today=date(2026, 12, 14),
    )
    assert found.action == "clarify"
    assert "currency" in found.message.lower()
    assert "won't assume" in found.message.lower() or "was not" in found.message.lower() or "can't limit" in found.message.lower()


def test_multiple_datasets_and_date_roles_are_not_guessed():
    first = _ledger()
    second = _table(
        "card_expenses",
        [
            ("expense_date", "date", "expense_date"),
            ("amount", "decimal", "amount"),
            ("currency", "string", "currency"),
        ],
        "expenses",
    )
    found = understand_question("What was our transaction expenditure in 2025?", _catalog(first, second))
    assert found.action == "clarify"
    both = _table(
        "mixed_ledger",
        [
            ("expense_date", "date", "expense_date"),
            ("transaction_date", "date", "transaction_date"),
            ("amount", "decimal", "amount"),
            ("currency", "string", "currency"),
        ],
        "expenses",
    )
    dates = understand_question("Show expenditure by quarter in 2025.", _catalog(both))
    assert dates.action == "clarify"
    assert "expense date" in dates.message.lower()
    assert "transaction date" in dates.message.lower()


def test_recovery_replaces_one_invalid_column_and_refuses_guesses():
    table = _ledger()
    catalog = _catalog(table)
    amount = next(column for column in table.columns if column.source_name == "amount")
    spent = next(column for column in table.columns if column.semantic_role == "transaction_date")
    question = "Show expenditure by quarter in 2025."
    understanding = understand_question(question, catalog)
    bad = StructuredQueryPlan(
        interpreted_intent="expenditure by quarter",
        source=TableRef(dataset_id=table.dataset_id, table_id=table.id),
        select=[ColumnSelection(table_id=table.id, column_id=spent.id, alias="period", time_grain="quarter")],
        aggregations=[
            AggregationSpec(function="sum", table_id=table.id, column_id=uuid4(), alias="total_amount")
        ],
        group_by=[ColumnSelection(table_id=table.id, column_id=spent.id, alias="period", time_grain="quarter")],
    )
    with pytest.raises(PlanValidationError) as exc:
        validate_plan(bad, catalog)
    outcome = attempt_recovery(question, bad, exc.value, catalog, understanding)
    assert outcome.attempted is True
    assert outcome.candidate is not None
    assert outcome.candidate.aggregations[0].column_id == amount.id
    validate_plan(outcome.candidate, catalog)
    check_temporal_compatibility(question, validate_plan(outcome.candidate, catalog))

    other = _table(
        "card_expenses",
        [
            ("transaction_date", "date", "transaction_date"),
            ("amount", "decimal", "amount"),
            ("currency", "string", "currency"),
        ],
        "expenses",
    )
    ambiguous = understand_question(question, _catalog(table, other))
    wrong_table = StructuredQueryPlan(
        interpreted_intent="expenditure",
        source=TableRef(dataset_id=uuid4(), table_id=uuid4()),
        aggregations=[AggregationSpec(function="sum", table_id=uuid4(), column_id=uuid4(), alias="total_amount")],
    )
    with pytest.raises(PlanValidationError) as missing_table:
        validate_plan(wrong_table, _catalog(table, other))
    refused = attempt_recovery(question, wrong_table, missing_table.value, _catalog(table, other), ambiguous)
    assert refused.candidate is None
    assert refused.reason in {"ambiguous_dataset", "ambiguous_intent"}
    assert "more than one" in (refused.message or "").lower()

    only = understand_question(question, catalog)
    retarget = attempt_recovery(question, wrong_table, missing_table.value, catalog, only)
    assert retarget.candidate is not None
    assert retarget.candidate.source.table_id == table.id


def test_recovery_refuses_metric_changes_dropped_filters_and_missing_currency():
    table = _table(
        "expense_transactions",
        [
            ("transaction_date", "date", "transaction_date"),
            ("approved_budget", "decimal", "budget_amount"),
            ("department", "string", "department"),
        ],
        "expenses",
    )
    catalog = _catalog(table)
    question = "Show expenditure by quarter in 2025."
    understanding = understand_question(question, catalog)
    budget = next(column for column in table.columns if column.source_name == "approved_budget")
    spent = next(column for column in table.columns if column.semantic_role == "transaction_date")
    plan = StructuredQueryPlan(
        interpreted_intent="expenditure",
        source=TableRef(dataset_id=table.dataset_id, table_id=table.id),
        select=[ColumnSelection(table_id=table.id, column_id=spent.id, alias="period", time_grain="quarter")],
        aggregations=[AggregationSpec(function="sum", table_id=table.id, column_id=budget.id, alias="total_amount")],
        group_by=[ColumnSelection(table_id=table.id, column_id=spent.id, alias="period", time_grain="quarter")],
    )
    # The budget column is numeric, so this plan can validate. Recovery must not be
    # asked to swap it. A missing amount column cannot be "fixed" by summing budget.
    error = PlanValidationError("incompatible_aggregation", "Sum requires a transaction amount.")
    refused = attempt_recovery(question, plan, error, catalog, understanding)
    assert refused.candidate is None
    assert refused.reason in {"metric_change", "not_unambiguous", "unsupported_date"}

    ledger = _ledger()
    department = next(column for column in ledger.columns if column.source_name == "department")
    amount = next(column for column in ledger.columns if column.source_name == "amount")
    filtered = StructuredQueryPlan(
        interpreted_intent="engineering expenditure",
        source=TableRef(dataset_id=ledger.dataset_id, table_id=ledger.id),
        aggregations=[AggregationSpec(function="sum", table_id=ledger.id, column_id=amount.id, alias="total_amount")],
        filters=FilterGroup(
            logic="and",
            conditions=[
                FilterCondition(table_id=ledger.id, column_id=department.id, operator="gt", value="Engineering")
            ],
        ),
    )
    with pytest.raises(PlanValidationError) as bad_filter:
        validate_plan(filtered, _catalog(ledger))
    kept = attempt_recovery(
        "Show Engineering expenditure above 10.",
        filtered,
        bad_filter.value,
        _catalog(ledger),
        understand_question("Show Engineering expenditure above 10.", _catalog(ledger)),
    )
    assert kept.candidate is None
    assert kept.reason == "filter_preserved"

    currency_error = PlanValidationError(
        "invalid_currency_filter",
        "Currency filter value 'FOO' is not a recognised ISO currency code.",
        clarification=True,
    )
    currency = attempt_recovery("Show expenditure in FOO.", plan, currency_error, catalog, understanding)
    assert currency.candidate is None
    assert currency.reason == "currency"


def test_project_date_recovery_does_not_invent_a_quarter():
    table = _projects()
    catalog = _catalog(table)
    understanding = understand_question("Show project expenditure by quarter.", catalog)
    amount = next(column for column in table.columns if column.source_name == "actual_expenditure")
    started = next(column for column in table.columns if column.semantic_role == "project_start_date")
    plan = StructuredQueryPlan(
        interpreted_intent="project expenditure by quarter",
        source=TableRef(dataset_id=table.dataset_id, table_id=table.id),
        select=[ColumnSelection(table_id=table.id, column_id=started.id, alias="period", time_grain="quarter")],
        aggregations=[AggregationSpec(function="sum", table_id=table.id, column_id=amount.id, alias="total_amount")],
        group_by=[ColumnSelection(table_id=table.id, column_id=started.id, alias="period", time_grain="quarter")],
    )
    with pytest.raises(PlanValidationError) as exc:
        check_temporal_compatibility("Show project expenditure by quarter.", validate_plan(plan, catalog))
    outcome = attempt_recovery("Show project expenditure by quarter.", plan, exc.value, catalog, understanding)
    assert outcome.candidate is None
    assert outcome.reason == "unsupported_date"
    assert "quarterly" in (outcome.message or "")
    assert MAX_RECOVERY_ATTEMPTS == 1


def _result(rows):
    return ExecutionResult(
        rows=tuple(rows),
        matched_record_count=len(rows),
        total_row_count=len(rows),
        truncated=False,
        duration_ms=1,
        statement_timeout_ms=5000,
        exclusions=ExclusionCounts(),
        warnings=(),
        currencies_observed=(),
    )


def test_service_answers_a_clear_question_without_the_planner(monkeypatch):
    catalog = _catalog(_ledger())
    monkeypatch.setattr("relay.structured.query.service.load_workspace_catalog", lambda *args, **kwargs: catalog)
    monkeypatch.setattr(
        "relay.structured.query.service.build_query_planner",
        lambda *args, **kwargs: (_ for _ in ()).throw(AssertionError("planner must not run")),
    )

    def _execute(session, workspace_id, validated):
        assert validated.plan.aggregations[0].function == "sum"
        return _result([{"currency_code": "QAR", "total_amount": "10.00"}])

    monkeypatch.setattr("relay.structured.query.intelligence.execute_validated_plan", _execute)
    response = answer_structured_question(object(), uuid4(), "What was our transaction expenditure in 2025?")
    assert response.status == "answered"
    assert response.grounded_answer is True
    assert "QAR" in response.answer
    assert "10.00" in response.answer
    assert response.execution.recovery_attempted is False


def test_service_executes_only_a_revalidated_plan(monkeypatch):
    table = _ledger()
    catalog = _catalog(table)
    amount = next(column for column in table.columns if column.source_name == "amount")
    spent = next(column for column in table.columns if column.semantic_role == "transaction_date")
    calls = []

    class _Planner:
        def plan(self, question, catalog, date_order=None):
            return PlannerDecision(
                status="plan",
                interpreted_intent="bad column",
                plan=StructuredQueryPlan(
                    interpreted_intent="expenditure by quarter",
                    source=TableRef(dataset_id=table.dataset_id, table_id=table.id),
                    select=[
                        ColumnSelection(table_id=table.id, column_id=spent.id, alias="period", time_grain="quarter")
                    ],
                    aggregations=[
                        AggregationSpec(function="sum", table_id=table.id, column_id=uuid4(), alias="total_amount")
                    ],
                    group_by=[
                        ColumnSelection(table_id=table.id, column_id=spent.id, alias="period", time_grain="quarter")
                    ],
                ),
            )

    monkeypatch.setattr("relay.structured.query.service.load_workspace_catalog", lambda *args, **kwargs: catalog)

    def _execute(session, workspace_id, validated, timeout_ms=5000):
        calls.append(validated)
        assert validated.plan.aggregations[0].column_id == amount.id
        return _result([{"period": "2025-Q1", "currency_code": "QAR", "total_amount": "10.00"}])

    monkeypatch.setattr("relay.structured.query.service.execute_validated_plan", _execute)
    response = answer_structured_question(
        object(),
        uuid4(),
        "Show expenditure by quarter in 2025.",
        planner=_Planner(),
    )
    assert response.status == "answered"
    assert len(calls) == 1
    assert response.execution.recovery_attempted is True
    assert response.execution.recovery_applied is True


def test_service_does_not_execute_when_recovery_stays_invalid(monkeypatch):
    table = _ledger()
    catalog = _catalog(table)
    department = next(column for column in table.columns if column.source_name == "department")
    calls = []
    attempts = {"count": 0}
    original = attempt_recovery

    def _counted(*args, **kwargs):
        attempts["count"] += 1
        return original(*args, **kwargs)

    class _Planner:
        def plan(self, question, catalog, date_order=None):
            return PlannerDecision(
                status="plan",
                interpreted_intent="still invalid",
                plan=StructuredQueryPlan(
                    interpreted_intent="total",
                    source=TableRef(dataset_id=table.dataset_id, table_id=table.id),
                    select=[
                        ColumnSelection(
                            table_id=table.id,
                            column_id=department.id,
                            alias="period",
                            time_grain="quarter",
                        )
                    ],
                    aggregations=[
                        AggregationSpec(function="sum", table_id=table.id, column_id=uuid4(), alias="total_amount")
                    ],
                    group_by=[
                        ColumnSelection(
                            table_id=table.id,
                            column_id=department.id,
                            alias="period",
                            time_grain="quarter",
                        )
                    ],
                ),
            )

    monkeypatch.setattr("relay.structured.query.service.load_workspace_catalog", lambda *args, **kwargs: catalog)
    monkeypatch.setattr("relay.structured.query.service.attempt_recovery", _counted)
    monkeypatch.setattr(
        "relay.structured.query.service.execute_validated_plan",
        lambda *args, **kwargs: calls.append(args) or (_ for _ in ()).throw(AssertionError("executed")),
    )
    response = answer_structured_question(object(), uuid4(), "What is the total?", planner=_Planner())
    assert calls == []
    assert attempts["count"] == MAX_RECOVERY_ATTEMPTS
    assert response.status in {"unsupported", "clarification_needed"}
    assert response.execution.recovery_applied is False
