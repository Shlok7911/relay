"""Model response schema. Proposals are not confirmations."""

import pytest
from pydantic import ValidationError

from relay.ingestion.assist.schema import LlmColumnSuggestion, LlmMappingResponse


def payload(**overrides) -> dict:
    body = {
        "sheet_name": "Employees",
        "source_field": "Worker Status",
        "canonical_field": "employment_status",
        "suggestion_type": "map",
        "model_confidence": 0.8,
        "explanation": "The header describes employment state.",
        "evidence": ["header wording"],
        "alternatives": [{"canonical_field": "job_title", "reason": "less specific"}],
        "review_required": True,
    }
    body.update(overrides)
    return body


def test_valid_response_keeps_model_confidence_and_review():
    suggestion = LlmColumnSuggestion.model_validate(payload())
    response = LlmMappingResponse(suggestions=[suggestion])

    assert response.suggestions[0].canonical_field == "employment_status"
    assert response.suggestions[0].model_confidence == 0.8
    assert response.suggestions[0].review_required is True
    assert "relay_rank" not in LlmColumnSuggestion.model_fields


def test_missing_required_field_is_rejected():
    body = payload()
    del body["suggestion_type"]

    with pytest.raises(ValidationError):
        LlmColumnSuggestion.model_validate(body)


def test_unexpected_approval_and_confirmation_fields_are_rejected():
    with pytest.raises(ValidationError):
        LlmColumnSuggestion.model_validate(payload(approved=True))
    with pytest.raises(ValidationError):
        LlmColumnSuggestion.model_validate(payload(confirmed=True))
    with pytest.raises(ValidationError):
        LlmColumnSuggestion.model_validate(payload(sql="update employees set email = 'x'"))


def test_invalid_types_and_confidence_ranges_are_rejected():
    with pytest.raises(ValidationError):
        LlmColumnSuggestion.model_validate(payload(model_confidence="high"))
    with pytest.raises(ValidationError):
        LlmColumnSuggestion.model_validate(payload(model_confidence=1.5))
    with pytest.raises(ValidationError):
        LlmColumnSuggestion.model_validate(payload(model_confidence=-0.1))
    with pytest.raises(ValidationError):
        LlmColumnSuggestion.model_validate(payload(suggestion_type="confirm"))


def test_excessive_or_duplicate_alternatives_are_rejected():
    many = [{"canonical_field": f"field_{index}", "reason": "candidate"} for index in range(4)]
    with pytest.raises(ValidationError):
        LlmColumnSuggestion.model_validate(payload(alternatives=many))
    with pytest.raises(ValidationError):
        LlmColumnSuggestion.model_validate(
            payload(
                alternatives=[
                    {"canonical_field": "job_title", "reason": "one"},
                    {"canonical_field": "job_title", "reason": "again"},
                ]
            )
        )
    with pytest.raises(ValidationError):
        LlmColumnSuggestion.model_validate(
            payload(alternatives=[{"canonical_field": "employment_status", "reason": "same field"}])
        )


def test_invalid_identifiers_are_rejected():
    with pytest.raises(ValidationError):
        LlmColumnSuggestion.model_validate(payload(canonical_field="Employment Status"))
    with pytest.raises(ValidationError):
        LlmColumnSuggestion.model_validate(payload(canonical_field="email; drop table employees"))
    with pytest.raises(ValidationError):
        LlmMappingResponse.model_validate(
            {"suggestions": [payload()], "tool_calls": [{"name": "confirm_mapping"}]}
        )
    with pytest.raises(ValidationError):
        LlmColumnSuggestion.model_validate(payload(conflicts_with=["Cost Centre"]))


def test_review_cannot_be_waived_and_none_cannot_name_a_field():
    with pytest.raises(ValidationError):
        LlmColumnSuggestion.model_validate(payload(review_required=False))
    with pytest.raises(ValidationError):
        LlmColumnSuggestion.model_validate(payload(suggestion_type="none", canonical_field="email"))
    none = LlmColumnSuggestion.model_validate(
        payload(suggestion_type="none", canonical_field=None, alternatives=[])
    )
    assert none.canonical_field is None
