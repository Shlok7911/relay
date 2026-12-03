"""Context hashing and the two approved freshness transitions."""

from relay.ingestion.assist.fingerprint import (
    PrimarySuggestion,
    ProfileHandoff,
    build_column_context,
    build_run_context,
    canonical_json,
    column_context_from_run,
    column_context_matches,
    column_context_sha256,
    run_context_sha256,
)

SCHEMA = "1.0.0"
STRUCTURE = "a" * 64
PRIMARY = PrimarySuggestion("map", "employment_status")
JOB = "job-1"
WORKSPACE = "workspace-1"
PROFILE = "profile-1"
DRAFT = "draft-1"


def handoff(**overrides) -> ProfileHandoff:
    proof = {
        "job_id": JOB,
        "workspace_id": WORKSPACE,
        "attached_profile_id": DRAFT,
        "attached_status": "draft",
        "attached_name": f"job:{JOB}",
        "attached_workspace_id": WORKSPACE,
        "verified_profile_id": PROFILE,
        "verified_profile_version": 3,
        "verified_workspace_id": WORKSPACE,
        "stored_profile_is_active": True,
    }
    proof.update(overrides)
    return ProfileHandoff(**proof)


def column(**overrides) -> dict:
    document = build_column_context(
        schema_version=SCHEMA,
        structural_fingerprint=STRUCTURE,
        saved_profile_id=PROFILE,
        saved_profile_version=3,
        sheet_name="Employees",
        source_field="Worker Status",
        ordinal=4,
        inferred_type="string",
        classified_entity="employee",
        deterministic_disposition="custom",
        deterministic_field=None,
        deterministic_confidence=0.2,
        eligible=True,
        exclusion=None,
        decision=None,
    )
    if not overrides:
        return document
    return {**document, **overrides}


def decision(field: str = "employment_status", disposition: str = "map", scope: str = "draft") -> dict:
    return {"canonical_field": field, "disposition": disposition, "scope": scope}


def confirmed(document: dict, **overrides) -> dict:
    updated = {
        **document,
        "saved_profile_id": None,
        "saved_profile_version": None,
        "eligible": False,
        "exclusion": "confirmed_mapping",
        "decision": decision(),
    }
    updated.update(overrides)
    return updated


def matches(original: dict, recomputed: dict, **proof) -> bool:
    return column_context_matches(
        original,
        recomputed,
        stored_sha256=column_context_sha256(original),
        primary=PRIMARY,
        handoff=handoff(**proof),
    )


def test_canonical_json_is_stable_regardless_of_key_insertion_order():
    left = {"b": True, "a": None, "c": "Café"}
    right = {"c": "Café", "a": None, "b": True}

    assert canonical_json(left) == canonical_json(right)
    assert canonical_json(left) == '{"a":null,"b":true,"c":"Café"}'
    assert column_context_sha256(left) == column_context_sha256(right)


def test_run_and_column_hashes_are_reproducible_and_ignore_input_order():
    first = column(source_field="Worker Status", ordinal=4)
    second = column(source_field="Cost Centre", ordinal=2)
    forward = build_run_context(
        schema_version=SCHEMA,
        structural_fingerprint=STRUCTURE,
        saved_profile_id=PROFILE,
        saved_profile_version=3,
        columns=(first, second),
    )
    reverse = build_run_context(
        schema_version=SCHEMA,
        structural_fingerprint=STRUCTURE,
        saved_profile_id=PROFILE,
        saved_profile_version=3,
        columns=(second, first),
    )

    assert run_context_sha256(forward) == run_context_sha256(reverse)
    assert run_context_sha256(forward) == run_context_sha256(forward)
    assert column_context_sha256(first) == column_context_sha256(dict(reversed(list(first.items()))))
    loaded = column_context_from_run(forward, "Employees", "Cost Centre")
    assert column_context_sha256(loaded) == column_context_sha256(second)


def test_different_meaningful_contexts_produce_different_hashes():
    original = column()

    confirmed = {
        **original,
        "eligible": False,
        "exclusion": "confirmed_mapping",
        "decision": {"canonical_field": "employment_status", "disposition": "map", "scope": "draft"},
    }
    assert column_context_sha256(original) != column_context_sha256(confirmed)
    assert column_context_sha256(original) != column_context_sha256(column(inferred_type="date"))
    assert column_context_sha256(original) != column_context_sha256(column(classified_entity="vendor"))
    assert run_context_sha256(
        build_run_context(
            schema_version=SCHEMA,
            structural_fingerprint=STRUCTURE,
            saved_profile_id=None,
            saved_profile_version=None,
            columns=(column(saved_profile_id=None, saved_profile_version=None),),
        )
    ) != run_context_sha256(
        build_run_context(
            schema_version=SCHEMA,
            structural_fingerprint=STRUCTURE,
            saved_profile_id=PROFILE,
            saved_profile_version=3,
            columns=(original,),
        )
    )


def test_unchanged_column_matches_its_stored_hash():
    original = column()

    assert matches(original, dict(original)) is True


def test_active_profile_to_draft_handoff_matches_after_normalisation():
    original = column()
    recomputed = {**original, "saved_profile_id": None, "saved_profile_version": None}

    assert matches(original, recomputed) is True


def test_exact_primary_confirmation_matches_after_normalisation():
    original = column(saved_profile_id=None, saved_profile_version=None)
    recomputed = {
        **original,
        "eligible": False,
        "exclusion": "confirmed_mapping",
        "decision": decision(),
    }

    assert matches(original, recomputed) is True


def test_both_permitted_transitions_together_match():
    original = column()

    assert matches(original, confirmed(original)) is True


def test_changed_inferred_type_fails():
    original = column()

    assert matches(original, confirmed(original, inferred_type="date")) is False
    assert matches(original, {**original, "inferred_type": None}) is False


def test_changed_sheet_classification_fails():
    original = column()

    assert matches(original, confirmed(original, classified_entity="vendor")) is False
    assert matches(original, {**original, "classified_entity": None}) is False


def test_changed_deterministic_disposition_field_or_confidence_fails():
    original = column()

    assert matches(original, confirmed(original, deterministic_disposition="map")) is False
    assert matches(original, confirmed(original, deterministic_field="email")) is False
    assert matches(original, confirmed(original, deterministic_confidence="0.70")) is False


def test_changed_sheet_source_or_ordinal_fails():
    original = column()

    assert matches(original, confirmed(original, sheet_name="Vendors")) is False
    assert matches(original, confirmed(original, source_field="Cost Centre")) is False
    assert matches(original, confirmed(original, ordinal=5)) is False


def test_different_confirmation_decision_fails():
    original = column(saved_profile_id=None, saved_profile_version=None)
    other_field = {
        **original,
        "eligible": False,
        "exclusion": "confirmed_mapping",
        "decision": decision(field="department"),
    }
    other_disposition = {
        **original,
        "eligible": False,
        "exclusion": "confirmed_mapping",
        "decision": decision(disposition="custom", field=None),
    }

    assert matches(original, other_field) is False
    assert matches(original, other_disposition) is False


def test_different_profile_id_or_version_fails():
    original = column()

    assert matches(original, {**original, "saved_profile_version": 4}) is False
    assert matches(original, {**original, "saved_profile_id": "profile-2"}) is False


def test_new_profile_attachment_is_not_a_handoff():
    original = column(saved_profile_id=None, saved_profile_version=None)
    attached = {**original, "saved_profile_id": PROFILE, "saved_profile_version": 3}

    assert matches(original, attached) is False


def test_unrelated_change_alongside_a_permitted_transition_fails():
    original = column()

    assert matches(original, confirmed(original, schema_version="1.0.1")) is False
    assert matches(original, confirmed(original, structural_fingerprint="b" * 64)) is False
    assert matches(original, confirmed(original, inferred_type="date")) is False


def test_handoff_proof_must_name_the_job_draft_and_the_still_active_profile():
    original = column()
    recomputed = {**original, "saved_profile_id": None, "saved_profile_version": None}

    assert matches(original, recomputed, attached_name="other") is False
    assert matches(original, recomputed, attached_status="active") is False
    assert matches(original, recomputed, attached_workspace_id="other-workspace") is False
    assert matches(original, recomputed, attached_profile_id=PROFILE) is False
    assert matches(original, recomputed, stored_profile_is_active=False) is False
    assert matches(original, recomputed, verified_profile_version=4) is False
    assert matches(original, recomputed, verified_workspace_id="other-workspace") is False


def test_null_profile_and_null_decision_round_trip_through_the_run_document():
    original = column(
        saved_profile_id=None,
        saved_profile_version=None,
        inferred_type=None,
        classified_entity=None,
        deterministic_field=None,
        eligible=False,
        exclusion="unclassified_sheet",
    )
    run = build_run_context(
        schema_version=SCHEMA,
        structural_fingerprint=STRUCTURE,
        saved_profile_id=None,
        saved_profile_version=None,
        columns=(original,),
    )
    loaded = column_context_from_run(run, "Employees", "Worker Status")

    assert run["saved_profile"] is None
    assert loaded["decision"] is None
    assert loaded["inferred_type"] is None
    assert column_context_sha256(loaded) == column_context_sha256(original)
    assert '"saved_profile":null' in canonical_json(run)
