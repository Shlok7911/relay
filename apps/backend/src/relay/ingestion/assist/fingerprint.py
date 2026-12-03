"""Canonical mapping-context documents and freshness.

Hashing uses canonical JSON: sorted keys, compact separators, and UTF-8.
Nulls and booleans keep their JSON forms. Deterministic confidence is a
two-decimal string so binary float noise cannot change a digest.

``column_context_sha256`` covers the complete per-column document, including
profile, eligibility, exclusion, and decision. Freshness does not drop those
fields. The two approved transitions are applied by writing the original
values of only those fields back onto a copy of the recomputed document, then
hashing that copy.

This module does not query the database. The caller supplies the stored run
document and the proof that a draft is the job draft created for an active
profile that still exists.
"""

import hashlib
import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

CONTEXT_VERSION = 1

_PROFILE_FIELDS = ("saved_profile_id", "saved_profile_version")
_CONFIRMATION_FIELDS = ("eligible", "exclusion", "decision")
_COLUMN_FIELDS = (
    "sheet_name",
    "source_field",
    "ordinal",
    "inferred_type",
    "classified_entity",
    "deterministic_disposition",
    "deterministic_field",
    "deterministic_confidence",
    *_CONFIRMATION_FIELDS,
)
_COLUMN_DOCUMENT_FIELDS = (
    "v",
    "schema_version",
    "structural_fingerprint",
    *_PROFILE_FIELDS,
    *_COLUMN_FIELDS,
)
_DECISION_FIELDS = frozenset({"canonical_field", "disposition", "scope"})


@dataclass(frozen=True)
class PrimarySuggestion:
    """The stored primary a confirmation transition must repeat exactly."""

    disposition: str
    canonical_field: str


@dataclass(frozen=True)
class ProfileHandoff:
    """Proof that the job moved from a still-existing active profile to its draft.

    ``stored_profile_is_active`` is true only when a profile row with
    ``verified_profile_id``, ``verified_profile_version``, and this workspace
    is still active. This module does not look that row up.
    """

    job_id: str
    workspace_id: str
    attached_profile_id: str | None
    attached_status: str | None
    attached_name: str | None
    attached_workspace_id: str | None
    verified_profile_id: str | None
    verified_profile_version: int | None
    verified_workspace_id: str | None
    stored_profile_is_active: bool


def canonical_json(document: Mapping[str, Any]) -> str:
    """Serialise one JSON object with sorted keys and compact separators."""

    return json.dumps(document, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def sha256_text(payload: str) -> str:
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def context_sha256(document: Mapping[str, Any]) -> str:
    return sha256_text(canonical_json(document))


def run_context_sha256(document: Mapping[str, Any]) -> str:
    return context_sha256(document)


def column_context_sha256(document: Mapping[str, Any]) -> str:
    return context_sha256(document)


def format_confidence(confidence: float) -> str:
    """Format a deterministic rank with two decimal places."""

    if confidence < 0 or confidence > 1:
        raise ValueError("confidence must be between 0 and 1")
    return format(confidence, ".2f")


def build_run_context(
    *,
    schema_version: str,
    structural_fingerprint: str,
    saved_profile_id: str | None,
    saved_profile_version: int | None,
    columns: Sequence[Mapping[str, Any]],
) -> dict[str, Any]:
    """Build the run document. Column order in ``columns`` does not matter."""

    _require_profile_pair(saved_profile_id, saved_profile_version)
    saved_profile = _saved_profile(saved_profile_id, saved_profile_version)
    projected = [_project_column(column) for column in columns]
    projected.sort(key=_column_sort_key)
    return {
        "v": CONTEXT_VERSION,
        "schema_version": schema_version,
        "structural_fingerprint": structural_fingerprint,
        "saved_profile": saved_profile,
        "columns": projected,
    }


def build_column_context(
    *,
    schema_version: str,
    structural_fingerprint: str,
    saved_profile_id: str | None,
    saved_profile_version: int | None,
    sheet_name: str,
    source_field: str,
    ordinal: int,
    inferred_type: str | None,
    classified_entity: str | None,
    deterministic_disposition: str,
    deterministic_field: str | None,
    deterministic_confidence: float,
    eligible: bool,
    exclusion: str | None,
    decision: Mapping[str, Any] | None,
) -> dict[str, Any]:
    """Build the complete per-column document that ``column_context_sha256`` covers."""

    _require_profile_pair(saved_profile_id, saved_profile_version)
    if eligible and (exclusion is not None or decision is not None):
        raise ValueError("an eligible column has no exclusion and no decision")
    if not eligible and exclusion is None:
        raise ValueError("an excluded column requires an exclusion reason")
    return {
        "v": CONTEXT_VERSION,
        "schema_version": schema_version,
        "structural_fingerprint": structural_fingerprint,
        "saved_profile_id": saved_profile_id,
        "saved_profile_version": saved_profile_version,
        "sheet_name": sheet_name,
        "source_field": source_field,
        "ordinal": ordinal,
        "inferred_type": inferred_type,
        "classified_entity": classified_entity,
        "deterministic_disposition": deterministic_disposition,
        "deterministic_field": deterministic_field,
        "deterministic_confidence": format_confidence(deterministic_confidence),
        "eligible": eligible,
        "exclusion": exclusion,
        "decision": _decision_document(decision),
    }


def column_context_from_run(
    run_document: Mapping[str, Any],
    sheet_name: str,
    source_field: str,
) -> dict[str, Any]:
    """Load the original per-column document stored on a run.

    The result is the document that was hashed. It is not recomputed from
    current sheets.
    """

    saved = run_document.get("saved_profile")
    if saved is None:
        profile_id = None
        profile_version = None
    else:
        profile_id = saved["id"]
        profile_version = saved["version"]
    for column in run_document["columns"]:
        if column["sheet_name"] == sheet_name and column["source_field"] == source_field:
            return build_column_context(
                schema_version=run_document["schema_version"],
                structural_fingerprint=run_document["structural_fingerprint"],
                saved_profile_id=profile_id,
                saved_profile_version=profile_version,
                sheet_name=column["sheet_name"],
                source_field=column["source_field"],
                ordinal=column["ordinal"],
                inferred_type=column["inferred_type"],
                classified_entity=column["classified_entity"],
                deterministic_disposition=column["deterministic_disposition"],
                deterministic_field=column["deterministic_field"],
                deterministic_confidence=float(column["deterministic_confidence"]),
                eligible=column["eligible"],
                exclusion=column["exclusion"],
                decision=column["decision"],
            )
    raise KeyError(f"column {source_field!r} on sheet {sheet_name!r} is not in the run")


def column_context_matches(
    original: Mapping[str, Any],
    recomputed: Mapping[str, Any],
    *,
    stored_sha256: str,
    primary: PrimarySuggestion,
    handoff: ProfileHandoff,
) -> bool:
    """Return whether recomputed state still matches the stored column hash.

    Profile and confirmation differences are classified independently. Only a
    proven active-profile-to-draft handoff, and only confirmation of this exact
    primary, may be written back to the stored values before hashing. Any other
    difference fails the match.
    """

    if column_context_sha256(original) != stored_sha256:
        return False
    if set(original) != set(_COLUMN_DOCUMENT_FIELDS) or set(recomputed) != set(original):
        return False

    profile_changed = any(original[field] != recomputed[field] for field in _PROFILE_FIELDS)
    confirmation_changed = any(
        original[field] != recomputed[field] for field in _CONFIRMATION_FIELDS
    )
    if profile_changed and not _profile_handoff_valid(original, recomputed, handoff):
        return False
    if confirmation_changed and not _confirmation_valid(original, recomputed, primary):
        return False

    normalised = dict(recomputed)
    if profile_changed:
        for field in _PROFILE_FIELDS:
            normalised[field] = original[field]
    if confirmation_changed:
        for field in _CONFIRMATION_FIELDS:
            normalised[field] = original[field]
    return column_context_sha256(normalised) == stored_sha256


def _profile_handoff_valid(
    original: Mapping[str, Any],
    recomputed: Mapping[str, Any],
    handoff: ProfileHandoff,
) -> bool:
    stored_id = original["saved_profile_id"]
    stored_version = original["saved_profile_version"]
    if stored_id is None or stored_version is None:
        return False
    if recomputed["saved_profile_id"] is not None or recomputed["saved_profile_version"] is not None:
        return False
    if handoff.attached_status != "draft":
        return False
    if handoff.attached_workspace_id != handoff.workspace_id:
        return False
    if handoff.attached_name != f"job:{handoff.job_id}":
        return False
    if handoff.attached_profile_id is None or handoff.attached_profile_id == stored_id:
        return False
    if not handoff.stored_profile_is_active:
        return False
    return (
        handoff.verified_profile_id == stored_id
        and handoff.verified_profile_version == stored_version
        and handoff.verified_workspace_id == handoff.workspace_id
    )


def _confirmation_valid(
    original: Mapping[str, Any],
    recomputed: Mapping[str, Any],
    primary: PrimarySuggestion,
) -> bool:
    if original["eligible"] is not True or original["exclusion"] is not None or original["decision"] is not None:
        return False
    if recomputed["eligible"] is not False or recomputed["exclusion"] != "confirmed_mapping":
        return False
    decision = recomputed["decision"]
    if not isinstance(decision, Mapping) or set(decision) != _DECISION_FIELDS:
        return False
    return (
        decision.get("scope") == "draft"
        and decision.get("disposition") == primary.disposition
        and decision.get("canonical_field") == primary.canonical_field
    )


def _require_profile_pair(profile_id: str | None, version: int | None) -> None:
    if (profile_id is None) != (version is None):
        raise ValueError("saved profile id and version must both be set or both be null")


def _saved_profile(profile_id: str | None, version: int | None) -> dict[str, Any] | None:
    if profile_id is None or version is None:
        return None
    return {"id": profile_id, "version": version}


def _project_column(column: Mapping[str, Any]) -> dict[str, Any]:
    missing = [field for field in _COLUMN_FIELDS if field not in column]
    if missing:
        raise ValueError(f"column context is missing {missing[0]}")
    return {field: column[field] for field in _COLUMN_FIELDS}


def _column_sort_key(column: Mapping[str, Any]) -> tuple[str, int, str]:
    return (column["sheet_name"], column["ordinal"], column["source_field"])


def _decision_document(decision: Mapping[str, Any] | None) -> dict[str, Any] | None:
    if decision is None:
        return None
    if set(decision) != _DECISION_FIELDS:
        raise ValueError("a decision must contain scope, disposition, and canonical_field")
    return {
        "canonical_field": decision["canonical_field"],
        "disposition": decision["disposition"],
        "scope": decision["scope"],
    }
