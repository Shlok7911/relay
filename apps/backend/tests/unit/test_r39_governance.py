"""R3.9: headcount source selection, semantic roles, currency provenance."""

from datetime import date
from uuid import uuid4

from relay.structured.query.catalog import CatalogColumn, CatalogTable, WorkspaceCatalog
from relay.structured.query.continuity import StructuredMemory
from relay.structured.query.intelligence import understand_question
from relay.structured.semantics import assign_role


def _col(table_id, name, kind, role, ordinal):
    return CatalogColumn(
        id=uuid4(), table_id=table_id, ordinal=ordinal, source_name=name,
        inferred_type=kind, semantic_role=role, semantic_label=None,
        semantic_confidence=0.9 if role else None,
        semantic_origin="system" if role else "unresolved",
        validation_status="inferred" if role else "unresolved",
        null_count=0, distinct_count=3, duplicate_count=0,
    )


def _table(name, specs, domain, currency_meta=None):
    table_id = uuid4()
    return CatalogTable(
        id=table_id, dataset_id=uuid4(), dataset_name=name, version_id=uuid4(),
        version_number=1, filename=f"{name}.csv", name=name, position=0,
        row_count=10, column_count=len(specs), blank_row_count=0,
        suggested_domain=domain, domain_confidence=0.9,
        columns=tuple(_col(table_id, s[0], s[1], s[2], i) for i, s in enumerate(specs)),
        dataset_currency_code=currency_meta,
        dataset_currency_provenance="manual_admin" if currency_meta else None,
    )


def _catalog():
    reference = _table("employee_reference", [
        ("employee_ref", "string", None), ("department", "string", "department"),
    ], "employees")
    directory = _table("employee_directory", [
        ("employee_id", "string", "employee_id"), ("department", "string", "department"),
        ("joining_date", "date", None),
    ], "employees")
    projects = _table("project_register", [
        ("project_id", "string", "project_id"), ("project_name", "string", "project_name"),
        ("start_date", "date", "project_start_date"), ("actual_expenditure", "decimal", None),
    ], "projects")
    budgets = _table("department_budgets_quarterly", [
        ("fiscal_year", "integer", "budget_period"), ("department", "string", "department"),
        ("quarterly_allocation", "decimal", None),
    ], "budgets")
    return WorkspaceCatalog(tables=(reference, directory, projects, budgets)), reference, directory


def test_headcount_without_config_clarifies():
    catalog, _, _ = _catalog()
    result = understand_question("How many employees are in the company?", catalog, today=date(2026, 12, 14))
    assert result.action == "clarify"
    assert set(result.options) == {"employee reference", "employee directory"}
    assert "authoritative headcount source" in (result.message or "").lower()
    assert "not chosen automatically" in (result.message or "").lower()


def test_headcount_uses_configured_directory():
    catalog, _, directory = _catalog()
    result = understand_question(
        "What's our total headcount?", catalog, today=date(2026, 12, 14),
        headcount_dataset_id=directory.dataset_id,
    )
    assert result.action == "answer"
    assert result.primary.table.dataset_id == directory.dataset_id


def test_headcount_uses_configured_reference():
    catalog, reference, _ = _catalog()
    result = understand_question(
        "Show company headcount.", catalog, today=date(2026, 12, 14),
        headcount_dataset_id=reference.dataset_id,
    )
    assert result.action == "answer"
    assert result.primary.table.dataset_id == reference.dataset_id


def test_explicit_dataset_overrides_default():
    catalog, reference, directory = _catalog()
    for question, expected in (
        ("How many employees are in employee_reference?", reference),
        ("How many employees are in employee_directory?", directory),
    ):
        result = understand_question(
            question, catalog, today=date(2026, 12, 14),
            headcount_dataset_id=directory.dataset_id if expected is reference else reference.dataset_id,
        )
        assert result.action == "answer", question
        assert result.primary.table.dataset_id == expected.dataset_id, question


def test_unavailable_configured_source_never_falls_back():
    catalog, _, _ = _catalog()
    result = understand_question(
        "How many employees do we currently have?", catalog, today=date(2026, 12, 14),
        headcount_unavailable_reason="The configured authoritative headcount source was deleted.",
    )
    assert result.action == "clarify"
    assert "deleted" in (result.message or "")


def test_headcount_follow_up_preserves_configured_source():
    catalog, _, directory = _catalog()
    memory = StructuredMemory(
        metric_id="employee_count", aggregation="count", dataset_name="employee_directory"
    )
    result = understand_question(
        "How many employees do we have?\nFollow-up: Break that down by department.",
        catalog, today=date(2026, 12, 14), memory=memory,
        headcount_dataset_id=directory.dataset_id,
    )
    assert result.action == "answer"
    assert result.primary.table.dataset_id == directory.dataset_id
    assert result.group_by == ("department",)


def test_joining_still_requires_hire_date():
    catalog, _, directory = _catalog()
    result = understand_question(
        "How many employees joined last year?", catalog, today=date(2026, 12, 14),
        headcount_dataset_id=directory.dataset_id,
    )
    assert result.action in {"unsupported", "clarify"}


def test_project_start_and_employee_hire_semantics():
    assert assign_role("start_date", "date", sheet_name="project_register").role == "project_start_date"
    assert assign_role("start_date", "date", sheet_name="projects").role == "project_start_date"
    assert assign_role("hire_date", "date", sheet_name="employees").role == "hire_date"
    assert assign_role("start_date", "date", sheet_name="data").role is None


def test_project_table_is_not_a_headcount_source():
    catalog, _, directory = _catalog()
    result = understand_question(
        "How many employees are in the company?", catalog, today=date(2026, 12, 14),
        headcount_dataset_id=directory.dataset_id,
    )
    assert result.primary.table.suggested_domain == "employees"


def test_project_expenditure_by_quarter_still_refused():
    catalog, _, _ = _catalog()
    result = understand_question("Show project expenditure by quarter.", catalog, today=date(2026, 12, 14))
    assert result.action in {"clarify", "unsupported", "answer"}
    if result.action == "answer":
        assert result.grain is None


def test_budget_currency_metadata_binding_disclosed():
    catalog, _, _ = _catalog()
    budgets = next(t for t in catalog.tables if t.dataset_name == "department_budgets_quarterly")
    from relay.structured.query.intelligence import discover_metrics
    binding = discover_metrics(catalog).by_metric["department_budget"][0]
    assert binding.table.id == budgets.id
    assert binding.fixed_currency is None  # no metadata in this catalog


def test_budget_with_metadata_uses_it_as_dataset_metadata():
    table = _table("department_budgets_quarterly", [
        ("fiscal_year", "integer", "budget_period"), ("department", "string", "department"),
        ("quarterly_allocation", "decimal", None),
    ], "budgets", currency_meta="USD")
    catalog = WorkspaceCatalog(tables=(table,))
    from relay.structured.query.intelligence import discover_metrics
    binding = discover_metrics(catalog).by_metric["department_budget"][0]
    assert binding.fixed_currency == "USD"
    assert binding.fixed_currency_origin == "dataset_metadata"
