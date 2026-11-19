"""Run parse, discovery, profiling, and classification for one file."""

from pathlib import Path

from relay.ingestion.classify import classify_profile
from relay.ingestion.discover import discover_table
from relay.ingestion.parse import parse_path
from relay.ingestion.profile import profile_sheets
from relay.registry.types import Registry
from relay.schemas.dataset import DiscoveredSheet, SheetAssessment


def prepare_path(path: Path, registry: Registry | None = None) -> tuple[SheetAssessment, ...]:
    discovered = tuple(
        sheet
        for table in parse_path(path)
        if (sheet := discover_table(table)) is not None
    )
    return _assess(discovered, registry)


def prepare_sheets(
    sheets: tuple[DiscoveredSheet, ...] | list[DiscoveredSheet],
    registry: Registry | None = None,
) -> tuple[SheetAssessment, ...]:
    return _assess(tuple(sheets), registry)


def _assess(
    sheets: tuple[DiscoveredSheet, ...],
    registry: Registry | None,
) -> tuple[SheetAssessment, ...]:
    profiles = profile_sheets(sheets)
    assessments: list[SheetAssessment] = []
    for sheet, profile in zip(sheets, profiles, strict=True):
        classified, rank, explanation = classify_profile(profile, registry)
        assessments.append(
            SheetAssessment(
                profile=classified,
                header_row=sheet.header_row,
                classification_rank=rank,
                explanation=explanation,
            )
        )
    return tuple(assessments)
