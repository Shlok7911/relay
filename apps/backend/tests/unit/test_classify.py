from relay.ingestion.classify import CLASSIFICATION_MIN_RANK, classify_profile
from relay.ingestion.prepare import prepare_sheets
from relay.ingestion.profile import profile_sheets
from relay.schemas.dataset import DiscoveredSheet


def _sheet(name: str, headers: list[str]) -> DiscoveredSheet:
    return DiscoveredSheet(name=name, header_row=0, headers=tuple(headers), rows=())


def test_employee_headers_classify_without_company_sheet_names():
    profile = profile_sheets(
        [_sheet("People", ["Staff Code", "Grade", "Reporting To", "Org Unit"])]
    )[0]
    classified, rank, explanation = classify_profile(profile)

    assert classified.classified_entity == "employee"
    assert rank >= CLASSIFICATION_MIN_RANK
    assert any("employee.employee_id" in line for line in explanation)
    assert any("employee.department" in line for line in explanation)


def test_vendor_headers_are_not_classified_as_clients():
    profile = profile_sheets([_sheet("Suppliers", ["Vendor Id", "Name", "Email", "Status"])])[0]
    classified, rank, _explanation = classify_profile(profile)

    assert classified.classified_entity == "vendor"
    assert rank >= CLASSIFICATION_MIN_RANK


def test_unrecognised_headers_stay_unassigned():
    profile = profile_sheets([_sheet("Notes", ["Comment"])])[0]
    classified, rank, explanation = classify_profile(profile)

    assert classified.classified_entity is None
    assert rank < CLASSIFICATION_MIN_RANK
    assert any("unassigned" in line for line in explanation)


def test_prepare_sheets_keeps_header_row_and_entity():
    assessments = prepare_sheets(
        [_sheet("Employees", ["employee_id", "department", "job_title"])]
    )

    assert len(assessments) == 1
    assessment = assessments[0]
    assert assessment.header_row == 0
    assert assessment.profile.classified_entity == "employee"
    assert assessment.classification_rank >= CLASSIFICATION_MIN_RANK
    assert assessment.explanation
