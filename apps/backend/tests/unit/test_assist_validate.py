"""Proposal validation and Relay evidence rank. No model and no database."""

import pytest

from relay.ingestion.assist.context import SourceColumn, build_assist_context
from relay.ingestion.assist.fingerprint import canonical_json
from relay.ingestion.assist.policy import RELAY_RANK_CAP, DeterministicCandidate
from relay.ingestion.assist.schema import LlmMappingResponse
from relay.ingestion.assist.validate import (
    CANONICAL_FIELD_CLAIMED,
    DUPLICATE_PROPOSAL,
    INCOMPATIBLE_TYPE,
    INELIGIBLE,
    INVALID_ALTERNATIVE,
    LOW_MODEL_CONFIDENCE,
    STALE,
    UNKNOWN_COLUMN,
    UNKNOWN_ENTITY,
    UNKNOWN_FIELD,
    UNKNOWN_SHEET,
    evidence_rank,
    validate_suggestions,
)
from relay.ingestion.confirmation import ConfirmationError, MappingDecision, _validate_decisions
from relay.registry.catalog import SCHEMA_VERSION
from relay.schemas.mapping import ColumnProfile, SheetProfile

STRUCTURE = "cd" * 32


def profile(name: str, ordinal: int = 0, inferred_type: str | None = "string", **kwargs) -> ColumnProfile:
    return ColumnProfile(source_name=name, ordinal=ordinal, inferred_type=inferred_type, **kwargs)


def custom() -> DeterministicCandidate:
    return DeterministicCandidate("custom", None, 0.2, ("no canonical synonym",))


def context_for(*columns: SourceColumn, fingerprint: str = STRUCTURE):
    return build_assist_context(
        schema_version=SCHEMA_VERSION,
        structural_fingerprint=fingerprint,
        saved_profile_id=None,
        saved_profile_version=None,
        columns=columns,
    )


def column(
    name: str,
    entity: str | None = "employee",
    inferred_type: str | None = "string",
    ordinal: int = 0,
    **kwargs,
) -> SourceColumn:
    return SourceColumn(
        "Employees",
        entity,
        profile(name, ordinal=ordinal, inferred_type=inferred_type, **kwargs),
        (custom(),),
    )


def suggestion(**overrides) -> dict:
    body = {
        "sheet_name": "Employees",
        "source_field": "Worker Status",
        "canonical_field": "employment_status",
        "suggestion_type": "map",
        "model_confidence": 0.8,
        "explanation": "Header describes employment state.",
        "review_required": True,
    }
    body.update(overrides)
    return body


def response(*items: dict) -> LlmMappingResponse:
    return LlmMappingResponse.model_validate({"suggestions": list(items)})


def test_valid_eligible_proposal_stays_reviewable_and_uses_relay_rank():
    current = context_for(column("Worker Status"))
    result = validate_suggestions(response(suggestion()), current=current)

    assert result.rejected == ()
    proposal = result.proposals[0]
    assert proposal.canonical_entity == "employee"
    assert proposal.canonical_field == "employment_status"
    assert proposal.review_required is True
    assert proposal.relay_rank == 0.72
    assert proposal.relay_rank <= RELAY_RANK_CAP
    assert proposal.model_confidence == 0.8
    assert proposal.relay_rank != proposal.model_confidence


def test_ineligible_unknown_sheet_and_unknown_column_are_rejected():
    current = context_for(
        column("email"),
        SourceColumn(
            "Employees",
            "employee",
            profile("Staff Code"),
            (DeterministicCandidate("map", "employee_id", 0.98, ("exact normalized synonym for employee_id",)),),
        ),
    )
    result = validate_suggestions(
        response(
            suggestion(source_field="Staff Code", canonical_field="employee_id"),
            suggestion(sheet_name="Missing", source_field="Worker Status"),
            suggestion(source_field="missing_column"),
        ),
        current=current,
    )
    codes = {item.source_field: item.code for item in result.rejected}

    assert result.proposals == ()
    assert codes["Staff Code"] == INELIGIBLE
    assert codes["Worker Status"] == UNKNOWN_SHEET
    assert codes["missing_column"] == UNKNOWN_COLUMN


def test_stale_context_is_rejected():
    original = context_for(column("Worker Status", inferred_type="string"))
    current = context_for(column("Worker Status", inferred_type="date"))

    result = validate_suggestions(response(suggestion()), current=current, original=original)

    assert result.proposals == ()
    assert result.rejected[0].code == STALE


def test_unknown_entity_and_field_are_rejected():
    invented = context_for(column("Worker Status", entity="not_an_entity"))
    unknown_field = context_for(column("Worker Status"))
    entity_result = validate_suggestions(response(suggestion()), current=invented)
    field_result = validate_suggestions(
        response(suggestion(canonical_field="blood_type")),
        current=unknown_field,
    )

    assert entity_result.rejected[0].code == UNKNOWN_ENTITY
    assert field_result.rejected[0].code == UNKNOWN_FIELD


def test_severe_type_conflict_is_rejected_and_reviewable_conflict_stays_low():
    severe = context_for(column("Worker Status", inferred_type="date"))
    reviewable = context_for(column("Worker Status", inferred_type="string"))
    severe_result = validate_suggestions(
        response(suggestion(canonical_field="email")),
        current=severe,
    )
    reviewable_result = validate_suggestions(
        response(suggestion(canonical_field="join_date")),
        current=reviewable,
    )

    assert severe_result.rejected[0].code == INCOMPATIBLE_TYPE
    assert reviewable_result.proposals[0].relay_rank == 0.45
    assert reviewable_result.proposals[0].review_required is True


def test_duplicate_source_column_is_rejected():
    current = context_for(column("Worker Status", ordinal=0), column("Cost Centre", ordinal=1))
    duplicated = validate_suggestions(
        response(suggestion(), suggestion(explanation="again")),
        current=current,
    )

    assert {item.code for item in duplicated.rejected} == {DUPLICATE_PROPOSAL}
    assert duplicated.proposals == ()


def test_deterministic_claim_keeps_the_assisted_proposal_as_custom():
    claimed = SourceColumn(
        "Employees",
        "employee",
        profile("Staff Code", ordinal=0),
        (DeterministicCandidate("map", "employee_id", 0.98, ("exact normalized synonym for employee_id",)),),
    )
    current = context_for(claimed, column("Worker Status", ordinal=1))
    before = canonical_json(current.run_document)
    deterministic = current.binding("Employees", "Staff Code").document

    result = validate_suggestions(
        response(suggestion(canonical_field="employee_id")),
        current=current,
    )
    proposal = result.proposals[0]

    assert result.rejected == ()
    assert proposal.disposition == "custom"
    assert proposal.reason == CANONICAL_FIELD_CLAIMED
    assert proposal.review_required is True
    assert proposal.llm_origin_allowed is False
    assert proposal.conflicts_with == ()
    assert proposal.canonical_field == "employee_id"
    assert current.binding("Employees", "Staff Code").document == deterministic
    assert deterministic["deterministic_field"] == "employee_id"
    assert deterministic["deterministic_disposition"] == "map"
    assert canonical_json(current.run_document) == before


def test_two_assisted_proposals_for_an_unclaimed_field_both_remain():
    current = context_for(column("Worker Status", ordinal=0), column("Cost Centre", ordinal=1))
    result = validate_suggestions(
        response(
            suggestion(canonical_field="email"),
            suggestion(source_field="Cost Centre", canonical_field="email"),
        ),
        current=current,
    )
    by_source = {item.source_field: item for item in result.proposals}

    assert result.rejected == ()
    assert set(by_source) == {"Worker Status", "Cost Centre"}
    assert by_source["Worker Status"].conflicts_with == ("Cost Centre",)
    assert by_source["Cost Centre"].conflicts_with == ("Worker Status",)
    assert by_source["Worker Status"].disposition == "map"
    assert by_source["Cost Centre"].review_required is True
    assert by_source["Worker Status"].llm_origin_allowed is True


def test_three_assisted_proposals_name_every_other_conflict():
    current = context_for(
        column("Worker Status", ordinal=0),
        column("Cost Centre", ordinal=1),
        column("Grade", ordinal=2),
    )
    result = validate_suggestions(
        response(
            suggestion(canonical_field="email"),
            suggestion(source_field="Cost Centre", canonical_field="email"),
            suggestion(source_field="Grade", canonical_field="email"),
        ),
        current=current,
    )
    by_source = {item.source_field: item for item in result.proposals}

    assert result.rejected == ()
    assert by_source["Worker Status"].conflicts_with == ("Cost Centre", "Grade")
    assert by_source["Cost Centre"].conflicts_with == ("Grade", "Worker Status")
    assert by_source["Grade"].conflicts_with == ("Cost Centre", "Worker Status")


def test_the_same_field_on_another_sheet_is_not_a_collision():
    current = context_for(
        column("Worker Status"),
        SourceColumn("Vendors", "vendor", profile("poc", ordinal=0), (custom(),)),
    )
    result = validate_suggestions(
        response(
            suggestion(canonical_field="email"),
            suggestion(sheet_name="Vendors", source_field="poc", canonical_field="email"),
        ),
        current=current,
    )

    assert result.rejected == ()
    assert all(item.conflicts_with == () for item in result.proposals)
    assert {item.sheet_name for item in result.proposals} == {"Employees", "Vendors"}


def test_an_invalid_proposal_is_rejected_without_dropping_a_valid_one():
    current = context_for(column("Worker Status", ordinal=0), column("Cost Centre", ordinal=1))
    result = validate_suggestions(
        response(
            suggestion(canonical_field="blood_type"),
            suggestion(source_field="Cost Centre", canonical_field="email"),
        ),
        current=current,
    )

    assert [item.code for item in result.rejected] == [UNKNOWN_FIELD]
    assert result.proposals[0].source_field == "Cost Centre"
    assert result.proposals[0].conflicts_with == ()
    assert result.proposals[0].disposition == "map"


def test_assisted_collisions_still_fail_m5_confirmation_when_both_are_mapped():
    columns = [
        ColumnProfile(source_name="Worker Status", inferred_type="string"),
        ColumnProfile(source_name="Cost Centre", inferred_type="string"),
    ]
    profiles = [
        SheetProfile(sheet_name="Employees", classified_entity="employee", columns=columns),
    ]
    decisions = (
        MappingDecision("Employees", "Worker Status", "map", "email"),
        MappingDecision("Employees", "Cost Centre", "map", "email"),
    )

    with pytest.raises(ConfirmationError, match="already mapped"):
        _validate_decisions(
            decisions,
            profiles,
            {"Employees": {item.source_name: item for item in columns}},
        )


def test_invalid_alternative_rejects_the_proposal():
    current = context_for(column("Worker Status"))
    result = validate_suggestions(
        response(
            suggestion(
                alternatives=[{"canonical_field": "not_a_field", "reason": "invented"}],
            )
        ),
        current=current,
    )

    assert result.proposals == ()
    assert result.rejected[0].code == INVALID_ALTERNATIVE


def test_model_confidence_does_not_change_relay_rank_and_rank_stays_capped():
    plain = context_for(column("Worker Status"))
    matched = context_for(column("Grade", sample_values=["L2", "L4"]))
    outside = context_for(column("Grade", sample_values=["boss"]))
    low = validate_suggestions(response(suggestion(model_confidence=0.55)), current=plain)
    high = validate_suggestions(response(suggestion(model_confidence=0.99)), current=plain)
    enum_match = validate_suggestions(
        response(suggestion(source_field="Grade", canonical_field="job_level", model_confidence=0.99)),
        current=matched,
    )
    enum_outside = validate_suggestions(
        response(suggestion(source_field="Grade", canonical_field="job_level", model_confidence=0.99)),
        current=outside,
    )
    dropped = validate_suggestions(response(suggestion(model_confidence=0.4)), current=plain)

    assert low.proposals[0].relay_rank == high.proposals[0].relay_rank == 0.72
    assert enum_match.proposals[0].relay_rank == 0.80
    assert enum_outside.proposals[0].relay_rank == 0.45
    assert all(item.relay_rank <= RELAY_RANK_CAP for item in (*low.proposals, *high.proposals, *enum_match.proposals))
    assert all(item.review_required is True for item in (low.proposals[0], high.proposals[0], enum_match.proposals[0]))
    assert dropped.proposals == ()
    assert dropped.rejected[0].code == LOW_MODEL_CONFIDENCE
    assert evidence_rank(type_fit="compatible", enum_samples="match", model_confidence=0.99) == 0.80
    assert evidence_rank(type_fit="severe", enum_samples="none", model_confidence=0.99) is None
