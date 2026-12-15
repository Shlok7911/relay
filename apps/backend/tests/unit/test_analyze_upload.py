"""Upload analysis for the supplied operational workbook.

Column-level acceptance stays in a later milestone. This check only proves
the file parses, profiles, and produces a suggestion for every source column.
"""

from pathlib import Path

import pytest

from relay.ingestion.pipeline import analyze_upload

SAMPLE = (
    Path(__file__).resolve().parents[2]
    / "sample_data"
    / "Nexora_Relay_Operational_Data_v2.xlsx"
)

EXPECTED_SHEETS = (
    "START_HERE",
    "Employees",
    "HR_Requests",
    "Vendors",
    "Vendor_Tickets",
    "Expense_Claims",
    "Approvals",
    "Clients",
    "Client_Tickets",
    "Meetings",
    "Feedback",
    "Invoices",
    "Payments",
    "Department_Leadership",
)


def test_sample_workbook_analyzes_through_suggestions():
    if not SAMPLE.is_file():
        pytest.skip("sample workbook is not in sample_data")

    analysis = analyze_upload(SAMPLE.read_bytes(), ".xlsx", SAMPLE.stem)

    assert tuple(sheet.assessment.profile.sheet_name for sheet in analysis.sheets) == EXPECTED_SHEETS
    assert len(analysis.fingerprint()) == 64
    for sheet in analysis.sheets:
        sources = {column.source_name for column in sheet.assessment.profile.columns}
        suggested = {item.source_field for item in sheet.suggestions}
        assert sources
        assert sources <= suggested
        assert all(item.explanation for item in sheet.suggestions)
        assert all(item.review_band.value for item in sheet.suggestions)
