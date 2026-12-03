"""Build a mapping-assist context from caller-supplied ingestion state.

The hashed document is the M8.1 run context. It carries schema version,
structural fingerprint, saved-profile identity, and one entry per source
column. It does not carry spreadsheet rows, sample values, minima, maxima,
or prompts.

``ColumnProfile`` stays on the in-memory binding so validation can apply
``canonical_type_fit`` and the enum-sample rule. That profile is not part of
either hash. Missing profile fields stay null. This module does not invent a
structural fingerprint, a schema version, or a mapping decision.

Sheet row count is optional caller-supplied sheet metadata. It stays on the
binding for the provider and is not part of either hash. This module does not
derive it from column statistics or samples.
"""

from collections.abc import Sequence
from dataclasses import dataclass

from relay.ingestion.assist.fingerprint import (
    build_column_context,
    build_run_context,
    column_context_from_run,
    column_context_sha256,
    run_context_sha256,
)
from relay.ingestion.assist.policy import (
    ColumnEligibility,
    DeterministicCandidate,
    MappingDecision,
    classify_column,
    summarize_deterministic,
)
from relay.schemas.mapping import ColumnProfile


@dataclass(frozen=True)
class SourceColumn:
    """One persisted source column and the decisions already stored for it.

    ``candidates`` is the deterministic suggestion list for this column.
    Pass an empty tuple when the mapping engine produced none. ``None`` is not
    accepted, so a missing list cannot be treated as an empty one.

    ``draft_decision`` and ``saved_decision`` are null when no row is stored.

    ``row_count`` is that sheet's data-row count from ``SheetProfile.row_count``
    or persisted ``DatasetSheet.row_count``. It is not a column non-null count.
    Leave it null when that metadata was not supplied.
    """

    sheet_name: str
    classified_entity: str | None
    profile: ColumnProfile
    candidates: tuple[DeterministicCandidate, ...]
    draft_decision: MappingDecision | None = None
    saved_decision: MappingDecision | None = None
    row_count: int | None = None


@dataclass(frozen=True)
class ColumnBinding:
    document: dict
    sha256: str
    eligibility: ColumnEligibility
    profile: ColumnProfile
    candidates: tuple[DeterministicCandidate, ...]
    row_count: int | None = None


@dataclass(frozen=True)
class AssistContext:
    """Hashed assist context plus the profiles needed for later validation."""

    run_document: dict
    run_sha256: str
    columns: tuple[ColumnBinding, ...]

    def binding(self, sheet_name: str, source_field: str) -> ColumnBinding | None:
        for column in self.columns:
            if column.document["sheet_name"] == sheet_name and column.document["source_field"] == source_field:
                return column
        return None


def build_assist_context(
    *,
    schema_version: str,
    structural_fingerprint: str,
    saved_profile_id: str | None,
    saved_profile_version: int | None,
    columns: Sequence[SourceColumn],
) -> AssistContext:
    """Build the run document and one column document per source column."""

    if not schema_version.strip():
        raise ValueError("schema version is required")
    if not structural_fingerprint.strip():
        raise ValueError("structural fingerprint is required")
    documents: list[dict] = []
    bindings: list[ColumnBinding] = []
    seen: set[tuple[str, str]] = set()
    for source in columns:
        identity = _identity(source)
        if identity in seen:
            raise ValueError(
                f"duplicate column {identity[1]!r} on sheet {identity[0]!r}"
            )
        seen.add(identity)
        eligibility = classify_column(
            classified_entity=source.classified_entity,
            candidates=source.candidates,
            draft_decision=source.draft_decision,
            saved_decision=source.saved_decision,
        )
        snapshot = summarize_deterministic(source.candidates)
        decision = eligibility.decision.to_document() if eligibility.decision is not None else None
        document = build_column_context(
            schema_version=schema_version,
            structural_fingerprint=structural_fingerprint,
            saved_profile_id=saved_profile_id,
            saved_profile_version=saved_profile_version,
            sheet_name=identity[0],
            source_field=identity[1],
            ordinal=source.profile.ordinal,
            inferred_type=source.profile.inferred_type,
            classified_entity=source.classified_entity,
            deterministic_disposition=snapshot.disposition,
            deterministic_field=snapshot.canonical_field,
            deterministic_confidence=snapshot.confidence,
            eligible=eligibility.eligible,
            exclusion=eligibility.exclusion,
            decision=decision,
        )
        documents.append(document)
        bindings.append(
            ColumnBinding(
                document=document,
                sha256=column_context_sha256(document),
                eligibility=eligibility,
                profile=source.profile,
                candidates=tuple(source.candidates),
                row_count=source.row_count,
            )
        )
    run_document = build_run_context(
        schema_version=schema_version,
        structural_fingerprint=structural_fingerprint,
        saved_profile_id=saved_profile_id,
        saved_profile_version=saved_profile_version,
        columns=documents,
    )
    checked = _reload(run_document, bindings)
    return AssistContext(
        run_document=run_document,
        run_sha256=run_context_sha256(run_document),
        columns=tuple(checked),
    )


def _identity(source: SourceColumn) -> tuple[str, str]:
    sheet_name = source.sheet_name.strip()
    source_field = source.profile.source_name.strip()
    if not sheet_name:
        raise ValueError("sheet name is required")
    if not source_field:
        raise ValueError("source column name is required")
    if sheet_name != source.sheet_name or source_field != source.profile.source_name:
        raise ValueError("sheet name and source column name must already be trimmed")
    return sheet_name, source_field


def _reload(run_document: dict, bindings: Sequence[ColumnBinding]) -> list[ColumnBinding]:
    """Rebuild column documents from the run document and require the same hash."""

    order = {
        (column.document["sheet_name"], column.document["source_field"]): column
        for column in bindings
    }
    reloaded: list[ColumnBinding] = []
    for column in run_document["columns"]:
        key = (column["sheet_name"], column["source_field"])
        original = order[key]
        document = column_context_from_run(run_document, key[0], key[1])
        digest = column_context_sha256(document)
        if digest != original.sha256:
            raise ValueError(f"column hash for {key[1]!r} on {key[0]!r} did not round-trip")
        reloaded.append(
            ColumnBinding(
                document=document,
                sha256=digest,
                eligibility=original.eligibility,
                profile=original.profile,
                candidates=original.candidates,
                row_count=original.row_count,
            )
        )
    return reloaded
