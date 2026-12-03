"""Assist context documents. No model and no database."""

import pytest

from relay.ingestion.assist.context import SourceColumn, build_assist_context
from relay.ingestion.assist.fingerprint import canonical_json, column_context_sha256, run_context_sha256
from relay.ingestion.assist.policy import (
    CONFIRMED_MAPPING,
    HIGH_DETERMINISTIC,
    SAVED_MAPPING,
    DeterministicCandidate,
    MappingDecision,
)
from relay.registry.catalog import SCHEMA_VERSION
from relay.schemas.mapping import ColumnProfile

STRUCTURE = "ab" * 32
SECRET = "SECRET-SAMPLE-VALUE"


def profile(name: str, ordinal: int = 0, inferred_type: str | None = "string", **kwargs) -> ColumnProfile:
    return ColumnProfile(source_name=name, ordinal=ordinal, inferred_type=inferred_type, **kwargs)


def source(
    sheet: str,
    column: ColumnProfile,
    entity: str | None = "employee",
    candidates: tuple[DeterministicCandidate, ...] = (),
    draft: MappingDecision | None = None,
    saved: MappingDecision | None = None,
) -> SourceColumn:
    return SourceColumn(sheet, entity, column, candidates, draft, saved)


def custom(name: str) -> DeterministicCandidate:
    return DeterministicCandidate("custom", None, 0.2, (f"no canonical synonym for {name}",))


def test_context_uses_supplied_state_and_sorts_columns():
    context = build_assist_context(
        schema_version=SCHEMA_VERSION,
        structural_fingerprint=STRUCTURE,
        saved_profile_id="profile-1",
        saved_profile_version=3,
        columns=(
            source("Vendors", profile("category", 1), "vendor"),
            source("Employees", profile("Worker Status", 2), candidates=(custom("Worker Status"),)),
            source("Employees", profile("email", 0), candidates=(custom("email"),)),
        ),
    )

    names = [(column["sheet_name"], column["ordinal"], column["source_field"]) for column in context.run_document["columns"]]
    assert names == [
        ("Employees", 0, "email"),
        ("Employees", 2, "Worker Status"),
        ("Vendors", 1, "category"),
    ]
    assert context.run_document["schema_version"] == SCHEMA_VERSION
    assert context.run_document["structural_fingerprint"] == STRUCTURE
    assert context.run_document["saved_profile"] == {"id": "profile-1", "version": 3}
    assert context.run_sha256 == run_context_sha256(context.run_document)
    for binding in context.columns:
        assert binding.sha256 == column_context_sha256(binding.document)


def test_reversed_input_reproduces_the_same_hashes():
    columns = (
        source("Employees", profile("Worker Status", 1), candidates=(custom("Worker Status"),)),
        source("Vendors", profile("category", 0), "vendor", (custom("category"),)),
    )
    forward = build_assist_context(
        schema_version=SCHEMA_VERSION,
        structural_fingerprint=STRUCTURE,
        saved_profile_id=None,
        saved_profile_version=None,
        columns=columns,
    )
    reverse = build_assist_context(
        schema_version=SCHEMA_VERSION,
        structural_fingerprint=STRUCTURE,
        saved_profile_id=None,
        saved_profile_version=None,
        columns=tuple(reversed(columns)),
    )

    assert forward.run_sha256 == reverse.run_sha256
    assert canonical_json(forward.run_document) == canonical_json(reverse.run_document)
    assert forward.binding("Employees", "Worker Status").sha256 == reverse.binding("Employees", "Worker Status").sha256


def test_profile_samples_are_not_part_of_the_hashed_context():
    context = build_assist_context(
        schema_version=SCHEMA_VERSION,
        structural_fingerprint=STRUCTURE,
        saved_profile_id=None,
        saved_profile_version=None,
        columns=(
            source(
                "Employees",
                profile("Worker Status", sample_values=[SECRET], min_value=SECRET, max_value=SECRET),
                candidates=(custom("Worker Status"),),
            ),
        ),
    )
    encoded = canonical_json(context.run_document)
    for binding in context.columns:
        encoded += canonical_json(binding.document)

    assert SECRET not in encoded
    assert "sample_values" not in encoded
    assert "rows" not in encoded
    assert context.binding("Employees", "Worker Status").profile.sample_values == [SECRET]


def test_missing_sheet_or_column_identity_is_rejected():
    with pytest.raises(ValueError):
        build_assist_context(
            schema_version=SCHEMA_VERSION,
            structural_fingerprint=STRUCTURE,
            saved_profile_id=None,
            saved_profile_version=None,
            columns=(source("", profile("email")),),
        )
    with pytest.raises(ValueError):
        build_assist_context(
            schema_version=SCHEMA_VERSION,
            structural_fingerprint=STRUCTURE,
            saved_profile_id=None,
            saved_profile_version=None,
            columns=(source("Employees", profile("")),),
        )
    with pytest.raises(ValueError):
        build_assist_context(
            schema_version="",
            structural_fingerprint=STRUCTURE,
            saved_profile_id=None,
            saved_profile_version=None,
            columns=(),
        )


def test_saved_and_draft_decisions_and_exclusions_are_represented():
    context = build_assist_context(
        schema_version=SCHEMA_VERSION,
        structural_fingerprint=STRUCTURE,
        saved_profile_id="profile-1",
        saved_profile_version=2,
        columns=(
            source(
                "Employees",
                profile("email", 0),
                candidates=(DeterministicCandidate("map", "email", 0.98, ("exact normalized synonym for email",)),),
            ),
            source(
                "Employees",
                profile("badge_color", 1),
                candidates=(custom("badge_color"),),
                saved=MappingDecision("saved_profile", "custom", None),
            ),
            source(
                "Employees",
                profile("Worker Status", 2),
                candidates=(custom("Worker Status"),),
                draft=MappingDecision("draft", "map", "employment_status"),
                saved=MappingDecision("saved_profile", "custom", None),
            ),
        ),
    )
    email = context.binding("Employees", "email").document
    badge = context.binding("Employees", "badge_color").document
    status = context.binding("Employees", "Worker Status").document

    assert email["eligible"] is False
    assert email["exclusion"] == HIGH_DETERMINISTIC
    assert email["decision"] is None
    assert email["deterministic_field"] == "email"
    assert email["deterministic_confidence"] == "0.98"
    assert badge["exclusion"] == SAVED_MAPPING
    assert badge["decision"]["scope"] == "saved_profile"
    assert status["exclusion"] == CONFIRMED_MAPPING
    assert status["decision"] == {
        "canonical_field": "employment_status",
        "disposition": "map",
        "scope": "draft",
    }


def test_null_inferred_type_and_unclassified_sheet_stay_null():
    context = build_assist_context(
        schema_version=SCHEMA_VERSION,
        structural_fingerprint=STRUCTURE,
        saved_profile_id=None,
        saved_profile_version=None,
        columns=(source("Notes", profile("comment", inferred_type=None), None, ()),),
    )
    document = context.binding("Notes", "comment").document

    assert document["inferred_type"] is None
    assert document["classified_entity"] is None
    assert document["eligible"] is False
    assert document["exclusion"] == "unclassified_sheet"
    assert document["deterministic_confidence"] == "0.00"
