from pathlib import Path

import pytest

from relay.ingestion.storage import StorageError, inspect_filename


def test_csv_and_xlsx_names_are_accepted():
    assert inspect_filename("staff.csv") == ".csv"
    assert inspect_filename("Q1 Staff.XLSX") == ".xlsx"


@pytest.mark.parametrize(
    ("filename", "code"),
    [
        ("../staff.csv", "filename_rejected"),
        ("folder\\staff.csv", "filename_rejected"),
        ("staff.csv.xlsx", "double_extension"),
        ("staff.xlsx.zip", "double_extension"),
        ("book.xlsm", "macro_rejected"),
        ("book.xls", "macro_rejected"),
        ("notes.txt", "unsupported_type"),
        ("archive.zip", "unsupported_type"),
        ("", "filename_rejected"),
        (".csv", "unsupported_type"),
    ],
)
def test_rejected_upload_names(filename: str, code: str):
    with pytest.raises(StorageError) as caught:
        inspect_filename(filename)

    assert caught.value.code == code


def test_only_the_workspace_context_reads_the_dev_header():
    """Server code may read the header only in workspace_context.

    Live evaluation harnesses under structured/evaluation/ are HTTP clients that
    *set* the header on requests; they are not an authorization seam.
    """

    root = Path(__file__).resolve().parents[2] / "src" / "relay"
    header = "X-Workspace-Id"
    hits = []
    for path in sorted(root.rglob("*.py")):
        text = path.read_text(encoding="utf-8")
        if header in text or header.lower() in text.lower():
            hits.append(path.relative_to(root).as_posix())

    server_hits = [path for path in hits if not path.startswith("structured/evaluation/")]
    assert server_hits == ["api/workspace_context.py"]
    assert all(path.startswith("structured/evaluation/") for path in hits if path not in server_hits)
