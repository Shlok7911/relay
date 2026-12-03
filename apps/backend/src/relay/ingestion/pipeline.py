"""Parse an upload through field suggestions.

Later milestones append confirmation, relationship resolution, and import.
This stage does not open a database session.
"""

from dataclasses import dataclass

from relay.ingestion.discover import discover_table
from relay.ingestion.fingerprint import structural_fingerprint
from relay.ingestion.mapping import suggest_mappings
from relay.ingestion.parse import parse_csv_bytes, parse_xlsx_bytes
from relay.ingestion.prepare import prepare_sheets
from relay.ingestion.storage import StorageError
from relay.schemas.dataset import SheetAssessment
from relay.schemas.mapping import FieldSuggestion


@dataclass(frozen=True)
class SheetAnalysis:
    assessment: SheetAssessment
    suggestions: tuple[FieldSuggestion, ...]


@dataclass(frozen=True)
class UploadAnalysis:
    sheets: tuple[SheetAnalysis, ...]

    def fingerprint(self) -> str:
        return structural_fingerprint(
            (
                sheet.assessment.profile.sheet_name,
                [column.source_name for column in sheet.assessment.profile.columns],
            )
            for sheet in self.sheets
        )


def analyze_upload(data: bytes, suffix: str, dataset_name: str) -> UploadAnalysis:
    try:
        if suffix == ".csv":
            tables = (parse_csv_bytes(data, dataset_name or "data"),)
        elif suffix == ".xlsx":
            tables = parse_xlsx_bytes(data)
        else:
            raise StorageError("unsupported_type", "Only .csv and .xlsx files are accepted.")
    except StorageError:
        raise
    except (OSError, UnicodeDecodeError, ValueError) as exc:
        message = str(exc) or "The file could not be read."
        code = "macro_rejected" if "macro" in message.casefold() else "parse_failed"
        raise StorageError(code, message) from exc

    discovered = tuple(
        sheet for table in tables if (sheet := discover_table(table)) is not None
    )
    if not discovered:
        raise StorageError("empty_dataset", "The file has no tabular data.")
    assessments = prepare_sheets(discovered)
    return UploadAnalysis(
        tuple(
            SheetAnalysis(
                assessment=assessment,
                suggestions=tuple(suggest_mappings(assessment.profile)),
            )
            for assessment in assessments
        )
    )
