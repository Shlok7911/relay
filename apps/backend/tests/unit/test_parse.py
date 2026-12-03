from io import BytesIO

from openpyxl import Workbook

from relay.ingestion.discover import discover_table
from relay.ingestion.mapping import suggest_mappings
from relay.ingestion.parse import parse_csv_bytes, parse_path, parse_xlsx_bytes
from relay.ingestion.prepare import prepare_path
from relay.schemas.dataset import RawTable


def test_excel_formula_is_blank_and_not_executed():
    workbook = Workbook()
    worksheet = workbook.active
    worksheet.title = "People"
    worksheet["A1"] = "People export"
    worksheet["A2"] = "Staff Code"
    worksheet["B2"] = "Org Unit"
    worksheet["A3"] = "E1"
    worksheet["B3"] = "=1+1"
    worksheet["A4"] = "E2"
    worksheet["B4"] = "Finance"
    payload = BytesIO()
    workbook.save(payload)
    workbook.close()

    tables = parse_xlsx_bytes(payload.getvalue())

    assert len(tables) == 1
    table = tables[0]
    flat = [cell for row in table.rows for cell in row]
    assert "2" not in flat
    assert "=1+1" not in flat
    assert table.formula_blanks[0].row == 3
    assert table.formula_blanks[0].column == 2
    assert table.rows[2][1] == ""


def test_csv_keeps_formula_text_and_reads_a_banner_semicolon_and_bom(tmp_path):
    path = tmp_path / "people.csv"
    path.write_text(
        "People export\n\nstaff_code;org_unit\nE1;Finance\n=1+1;Legal\n",
        encoding="utf-8-sig",
    )

    table = parse_csv_bytes(path.read_bytes(), "people")
    assessments = prepare_path(path)

    assert table.rows[0] == ("People export",)
    assert table.rows[2] == ("staff_code", "org_unit")
    assert ("=1+1", "Legal") in table.rows
    assert assessments[0].header_row == 2
    assert assessments[0].profile.classified_entity == "employee"
    org_unit = next(
        column
        for column in assessments[0].profile.columns
        if column.source_name == "org_unit"
    )
    assert org_unit.distinct_count == 2
    assert [column.ordinal for column in assessments[0].profile.columns] == [0, 1]


def test_reordered_csv_columns_keep_file_order_and_map(tmp_path):
    path = tmp_path / "people.csv"
    path.write_text("Org Unit,Staff Code\nFinance,E1\nLegal,E2\n", encoding="utf-8")

    assessment = prepare_path(path)[0]
    suggestions = suggest_mappings(assessment.profile)
    mapped = {suggestion.source_field: suggestion.canonical_field for suggestion in suggestions}

    assert [column.source_name for column in assessment.profile.columns] == ["Org Unit", "Staff Code"]
    assert [column.ordinal for column in assessment.profile.columns] == [0, 1]
    assert mapped["Staff Code"] == "employee_id"
    assert mapped["Org Unit"] == "department"


def test_macro_and_legacy_workbooks_are_rejected(tmp_path):
    macro = tmp_path / "book.xlsm"
    legacy = tmp_path / "book.xls"
    macro.write_bytes(b"not a workbook")
    legacy.write_bytes(b"not a workbook")

    for path in (macro, legacy):
        try:
            parse_path(path)
        except ValueError as error:
            assert path.suffix in str(error)
        else:
            raise AssertionError(f"{path.name} was accepted")


def test_prepared_workbook_profiles_a_blanked_formula(tmp_path):
    workbook = Workbook()
    worksheet = workbook.active
    worksheet.title = "People"
    worksheet.append(["Staff Code", "Org Unit"])
    worksheet.append(["E1", "=1+1"])
    worksheet.append(["E2", "Finance"])
    path = tmp_path / "people.xlsx"
    workbook.save(path)
    workbook.close()

    assessment = prepare_path(path)[0]
    org_unit = assessment.profile.columns[1]
    suggestions = suggest_mappings(assessment.profile)

    assert assessment.profile.classified_entity == "employee"
    assert org_unit.null_count == 1
    assert "2" not in org_unit.sample_values
    assert any(
        suggestion.source_field == "Staff Code" and suggestion.canonical_field == "employee_id"
        for suggestion in suggestions
    )


def test_blank_rows_keep_the_file_index():
    discovered = discover_table(
        RawTable(
            name="People",
            rows=(
                ("People export",),
                ("employee_id", "manager_id"),
                ("E1", ""),
                ("", ""),
                ("E2", "E1"),
            ),
        )
    )

    assert discovered is not None
    assert discovered.header_row == 1
    assert discovered.source_rows == (2, 4)
    assert discovered.rows[1][0] == "E2"
