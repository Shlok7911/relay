"""Northstar transaction ledgers stay queryable when their own keys are valid."""

from pathlib import Path

from relay.structured.parse import parse_csv_bytes
from relay.structured.profile import profile_sheet
from relay.structured.semantics import assign_role, entity_domain
from relay.structured.validate import validate_sheet

_DATA = (
    Path(__file__).resolve().parents[3]
    / "data"
    / "Business_Operations_Intelligence_RAG_Knowledge_Base"
    / "08_Datasets"
)


def _issues(filename: str):
    payload = (_DATA / filename).read_bytes()
    sheet = parse_csv_bytes(payload, Path(filename).stem)
    profile = profile_sheet(sheet, 0)
    assignments = [
        assign_role(column.source_name, column.inferred_type, sheet_name=profile.name)
        for column in profile.columns
    ]
    issues = validate_sheet(list(profile.columns), assignments, sheet_name=profile.name)
    return profile, assignments, issues


def test_expense_transactions_accept_repeated_foreign_keys():
    profile, assignments, issues = _issues("expense_transactions.csv")
    assert entity_domain(profile.name, assignments)[0] == "expenses"
    roles = {column.source_name: assignment.role for column, assignment in zip(profile.columns, assignments, strict=True)}
    assert roles["transaction_id"] == "expense_id"
    assert roles["transaction_date"] == "transaction_date"
    assert roles["vendor_id"] == "vendor_id"
    assert roles["project_id"] == "project_id"
    vendor = next(column for column in profile.columns if column.source_name == "vendor_id")
    project = next(column for column in profile.columns if column.source_name == "project_id")
    assert vendor.duplicate_count > 0
    assert project.duplicate_count > 0
    assert project.null_count > 0
    blocking = [issue for issue in issues if issue.severity == "error"]
    assert blocking == []
    assert profile.columns[0].values[0] == "EXP-00001"


def test_invoices_accept_repeated_foreign_keys():
    profile, assignments, issues = _issues("invoices.csv")
    assert entity_domain(profile.name, assignments)[0] == "invoices"
    roles = {assignment.role for assignment in assignments}
    assert "invoice_number" in roles
    assert "vendor_id" in roles
    assert "purchase_order_id" in roles
    blocking = [issue for issue in issues if issue.severity == "error"]
    assert blocking == []


def test_purchase_orders_accept_repeated_foreign_keys():
    profile, assignments, issues = _issues("purchase_orders.csv")
    assert entity_domain(profile.name, assignments)[0] == "purchase_orders"
    roles = {column.source_name: assignment.role for column, assignment in zip(profile.columns, assignments, strict=True)}
    assert roles["po_number"] == "purchase_order_id"
    assert roles["po_date"] == "po_date"
    vendor = next(column for column in profile.columns if column.source_name == "vendor_id")
    assert vendor.duplicate_count > 0
    blocking = [issue for issue in issues if issue.severity == "error"]
    assert blocking == []
