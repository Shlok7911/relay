"""Profiling, schema inference, and validation without a database."""

from io import BytesIO

from openpyxl import Workbook

from relay.structured.files import MAX_DATA_ROWS
from relay.structured.parse import parse_csv_bytes, parse_xlsx_bytes
from relay.structured.profile import profile_sheet
from relay.structured.semantics import assign_role, suggest_domain
from relay.structured.synthetic import build_northstar_workbook
from relay.structured.validate import validate_sheet


def test_csv_profile_keeps_source_text_and_infers_employee_columns():
    sheet = parse_csv_bytes(
        (
            "employee_id,employee_name,notes,hire_date\n"
            "E-1001,Amina Rahman,Joined in Dubai,2021-03-14\n"
            "E-1001,Lina Rahman,Joined in Dubai,not-a-date\n"
            "E-1002,Jonas Keller, ,2019-11-02\n"
        ).encode(),
        "employees",
    )
    profile = profile_sheet(sheet, 0)
    assignments = [assign_role(column.source_name, column.inferred_type) for column in profile.columns]

    assert [column.source_name for column in profile.columns] == [
        "employee_id",
        "employee_name",
        "notes",
        "hire_date",
    ]
    assert profile.columns[3].values[1] == "not-a-date"
    assert assignments[0].role == "employee_id"
    assert assignments[0].origin == "system"
    assert assignments[2].role is None
    assert assignments[2].validation_status == "unresolved"
    assert assignments[3].role == "hire_date"
    domain, confidence = suggest_domain(assignments)
    assert domain == "employees"
    assert confidence is not None and confidence >= 0.5

    issues = validate_sheet(list(profile.columns), assignments)
    codes = {issue.code for issue in issues}
    assert "invalid_date" in codes
    assert "duplicate_record" in codes
    invalid = next(issue for issue in issues if issue.code == "invalid_date")
    assert invalid.source_value == "not-a-date"
    assert invalid.severity == "error"


def test_low_confidence_and_generic_headers_are_not_forced():
    assert assign_role("name", "string").role is None
    assert assign_role("id", "string").role is None
    assert assign_role("total", "decimal").role is None
    conflict = assign_role("invoice_date", "integer")
    assert conflict.role is None
    assert conflict.candidates[0].role == "invoice_date"
    assert conflict.candidates[0].confidence < 0.75


def test_unfamiliar_sheet_has_no_domain_and_keeps_duplicate_rows():
    sheet = parse_csv_bytes(b"item_code,color,qty_on_hand\nPEN-1,Teal,40\nPEN-1,Teal,40\n", "supplies")
    profile = profile_sheet(sheet, 0)
    assignments = [assign_role(column.source_name, column.inferred_type) for column in profile.columns]

    assert all(item.role is None for item in assignments)
    assert suggest_domain(assignments) == (None, None)
    assert profile.columns[2].inferred_type == "integer"
    issues = validate_sheet(list(profile.columns), assignments)
    assert [issue.code for issue in issues] == ["duplicate_record"]
    assert issues[0].severity == "warning"


def test_semicolon_csv_and_padded_numbers_keep_the_original_cell():
    sheet = parse_csv_bytes("amount;currency\n 1,200.50 ;EUR\n".encode(), "amounts")
    profile = profile_sheet(sheet, 0)
    assert profile.columns[0].values == (" 1,200.50 ",)
    assert profile.columns[0].inferred_type == "decimal"
    assert profile.columns[0].min_value == "1200.5"


def test_xlsx_lists_every_sheet_including_empty_and_keeps_formulas():
    sheets = parse_xlsx_bytes(build_northstar_workbook())
    names = [sheet.name for sheet in sheets]
    assert names[:7] == [
        "Employees",
        "Vendors",
        "Invoices",
        "Expenses",
        "Budgets",
        "Projects",
        "Purchase Orders",
    ]
    assert "Office Supplies" in names
    assert "Empty" in names
    empty = next(sheet for sheet in sheets if sheet.name == "Empty")
    profile = profile_sheet(empty, names.index("Empty"))
    assert profile.is_empty is True
    assert profile.columns == ()
    supplies = next(sheet for sheet in sheets if sheet.name == "Office Supplies")
    formula = [cell for row in supplies.rows for cell in row if isinstance(cell, str) and cell.startswith("=")]
    assert formula == ["=C2"]


def test_malformed_files_are_explicit():
    try:
        parse_csv_bytes(b"\xff\xfe\x00", "broken")
    except Exception as exc:
        assert exc.code == "malformed_file"
    else:
        raise AssertionError("binary csv was accepted")
    try:
        parse_xlsx_bytes(b"not-a-workbook")
    except Exception as exc:
        assert exc.code == "malformed_file"
    else:
        raise AssertionError("corrupt workbook was accepted")


def test_oversized_csv_is_rejected_without_a_partial_table():
    header = "employee_id,employee_name\n"
    body = "".join(f"E-{index},Person {index}\n" for index in range(MAX_DATA_ROWS + 1))
    try:
        parse_csv_bytes((header + body).encode(), "huge")
    except Exception as exc:
        assert exc.code == "too_many_rows"
        assert "did not keep" in exc.message
    else:
        raise AssertionError("oversized csv was accepted")


def test_ambiguous_dates_warn_and_do_not_rewrite_values():
    sheet = parse_csv_bytes(b"invoice_date,amount\n01/02/2026,10\n03/04/2026,12\n", "invoices")
    profile = profile_sheet(sheet, 0)
    assignments = [assign_role(column.source_name, column.inferred_type) for column in profile.columns]
    issues = [*profile.issues, *validate_sheet(list(profile.columns), assignments)]
    warning = next(issue for issue in issues if issue.code == "ambiguous_date_format")
    assert "Source values were not changed" in warning.message
    assert profile.columns[0].values == ("01/02/2026", "03/04/2026")


def test_checked_in_sample_workbooks_profile():
    from pathlib import Path

    root = Path(__file__).resolve().parents[2] / "sample_data" / "structured"
    employees = parse_csv_bytes((root / "employees.csv").read_bytes(), "employees")
    profile = profile_sheet(employees, 0)
    roles = [assign_role(column.source_name, column.inferred_type).role for column in profile.columns]
    assert "employee_id" in roles
    assert "notes" not in roles
    assert suggest_domain([assign_role(column.source_name, column.inferred_type) for column in profile.columns])[0] == "employees"
    sheets = parse_xlsx_bytes((root / "nexora_operations.xlsx").read_bytes())
    assert {sheet.name for sheet in sheets} >= {"Employees", "Invoices", "Purchase Orders", "Empty"}


def test_workbook_builder_round_trips():
    payload = build_northstar_workbook()
    assert payload.startswith(b"PK")
    workbook = Workbook()
    workbook.active.title = "Only"
    workbook.active["A1"] = "label"
    buffer = BytesIO()
    workbook.save(buffer)
    workbook.close()
    parsed = parse_xlsx_bytes(buffer.getvalue())
    assert parsed[0].rows[0][0] == "label"
