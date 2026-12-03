"""Mapping-assist HTTP routes. The provider is a fake; upload never calls it."""

import hashlib
import json
from uuid import UUID

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from relay.api.deps import get_mapping_model
from relay.core.config import get_settings
from relay.ingestion.assist.provider import MappingCompletion, ProviderError
from relay.ingestion.assist.schema import LlmMappingResponse
from relay.models import ImportJob, MappingAssistRun
from relay.models.enums import ImportJobStatus

STAFF = b"employee_id,department\nstaff-1,Finance\nstaff-2,Operations\n"
ASSISTED = b"employee_id,badge\nstaff-1,blue\nstaff-2,red\n"
UPLOAD_KEYS = {
    "job_id",
    "status",
    "filename",
    "sha256",
    "size",
    "media_type",
    "structural_fingerprint",
    "mapping_profile_id",
    "fingerprint_matches",
    "sheets",
    "suggestions",
    "saved_mappings",
    "drift",
}


class RecordingModel:
    def __init__(self, outcome) -> None:
        self.outcome = outcome
        self.calls = 0

    def complete(self, context):
        self.calls += 1
        if isinstance(self.outcome, Exception):
            raise self.outcome
        return self.outcome


def test_upload_shape_is_unchanged_and_does_not_call_a_provider(client, session, monkeypatch):
    def forbidden(_settings):
        raise AssertionError("upload called the mapping provider")

    monkeypatch.setattr("relay.ingestion.assist.service._live_model", forbidden)
    _enable(monkeypatch)
    owner = _workspace(client, "Acme")

    created = client.post(
        "/api/v1/imports",
        headers=_headers(owner),
        files={"file": ("staff.csv", ASSISTED, "text/csv")},
    )

    assert created.status_code == 201, created.text
    assert set(created.json()) == UPLOAD_KEYS
    assert session.scalar(select(func.count()).select_from(MappingAssistRun)) == 0


def test_disabled_missing_foreign_and_locked_requests_are_rejected(client, session, monkeypatch):
    monkeypatch.setenv("LLM_MAPPING_ENABLED", "false")
    get_settings.cache_clear()
    owner = _workspace(client, "Acme")
    other = _workspace(client, "Other Co")
    created = _upload(client, owner, ASSISTED)
    job_id = created["job_id"]
    model = RecordingModel(_proposal("staff", "badge", "job_title"))
    _use_model(client, model)

    disabled = client.post(f"/api/v1/imports/{job_id}/mapping-assist", headers=_headers(owner))
    assert disabled.status_code == 409
    assert disabled.json()["detail"]["code"] == "assist_disabled"
    assert model.calls == 0

    _enable(monkeypatch)
    missing = client.post(f"/api/v1/imports/{UUID(int=0)}/mapping-assist", headers=_headers(owner))
    foreign = client.post(f"/api/v1/imports/{job_id}/mapping-assist", headers=_headers(other))
    assert missing.status_code == 404
    assert missing.json()["detail"]["code"] == "import_not_found"
    assert foreign.status_code == 404
    assert foreign.json()["detail"]["code"] == "import_not_found"

    job = session.get(ImportJob, UUID(job_id))
    assert job is not None
    job.status = ImportJobStatus.COMMITTED
    session.commit()
    locked = client.post(f"/api/v1/imports/{job_id}/mapping-assist", headers=_headers(owner), json={})
    locked_read = client.get(f"/api/v1/imports/{job_id}/mapping-assist", headers=_headers(owner))
    assert locked.status_code == 409
    assert locked.json()["detail"]["code"] == "mapping_locked"
    assert locked_read.status_code == 409
    assert locked_read.json()["detail"]["code"] == "mapping_locked"
    assert model.calls == 0
    assert session.scalar(select(func.count()).select_from(MappingAssistRun)) == 0


def test_empty_eligible_set_completes_without_calling_the_provider(client, monkeypatch):
    owner = _workspace(client, "Acme")
    created = _upload(client, owner, STAFF)
    model = RecordingModel(_proposal("staff", "department", "department"))
    _use_model(client, model)
    _enable(monkeypatch)

    response = client.post(
        f"/api/v1/imports/{created['job_id']}/mapping-assist",
        headers=_headers(owner),
        json={},
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["status"] == "completed"
    assert body["current"] is True
    assert body["reused"] is False
    assert body["suggestions"] == []
    assert body["failure_code"] is None
    assert model.calls == 0


def test_post_and_get_return_the_run_and_confirmation_keeps_provenance(client, session, monkeypatch):
    owner = _workspace(client, "Acme")
    other = _workspace(client, "Other Co")
    created = _upload(client, owner, ASSISTED)
    job_id = created["job_id"]
    holder: dict[str, RecordingModel] = {"model": RecordingModel(_proposal("staff", "badge", "job_title"))}
    _use_model(client, holder)
    _enable(monkeypatch)

    absent = client.get(f"/api/v1/imports/{job_id}/mapping-assist", headers=_headers(owner))
    assert absent.status_code == 404
    assert absent.json()["detail"]["code"] == "assist_not_found"

    created_run = client.post(
        f"/api/v1/imports/{job_id}/mapping-assist",
        headers=_headers(owner),
        json={"sheet_name": " staff ", "refresh": False},
    )
    assert created_run.status_code == 200, created_run.text
    body = created_run.json()
    assert body["status"] == "completed"
    assert body["current"] is True
    assert body["reused"] is False
    assert body["provider"] == "openai"
    assert body["prompt_version"] == "m8.1"
    assert body["model"] == "gpt-test"
    assert len(body["context_sha256"]) == 64
    assert body["structural_fingerprint"]
    assert body["latest_attempt"] is None
    assert body["suggestions"] == [
        {
            "sheet_name": "staff",
            "source_field": "badge",
            "canonical_entity": "employee",
            "canonical_field": "job_title",
            "suggestion_kind": "map",
            "disposition": "map",
            "confidence": body["suggestions"][0]["confidence"],
            "model_confidence": 0.81,
            "review_required": True,
            "current": True,
            "alternatives": [],
            "origin": "llm",
        }
    ]
    assert holder["model"].calls == 1

    reused = client.post(f"/api/v1/imports/{job_id}/mapping-assist", headers=_headers(owner))
    assert reused.status_code == 200, reused.text
    assert reused.json()["reused"] is True
    assert reused.json()["run_id"] == body["run_id"]
    assert holder["model"].calls == 1

    hidden = client.get(f"/api/v1/imports/{job_id}/mapping-assist", headers=_headers(other))
    assert hidden.status_code == 404
    assert hidden.json()["detail"]["code"] == "import_not_found"

    listed = client.get(f"/api/v1/imports/{job_id}/mapping-assist", headers=_headers(owner))
    assert listed.status_code == 200, listed.text
    assert listed.json()["run_id"] == body["run_id"]
    assert listed.json()["suggestions"][0]["current"] is True
    assert holder["model"].calls == 1

    confirmed = client.put(
        f"/api/v1/imports/{job_id}/mappings",
        headers=_headers(owner),
        json={
            "decisions": [
                _decision("staff", "employee_id", "map", "employee_id"),
                _decision("staff", "badge", "map", "job_title"),
            ]
        },
    )
    assert confirmed.status_code == 200, confirmed.text
    origins = {item["source_field"]: item["origin"] for item in confirmed.json()["mappings"]}
    assert origins == {"employee_id": "synonym", "badge": "llm"}

    refreshed = client.get(f"/api/v1/imports/{job_id}/mapping-assist", headers=_headers(owner))
    assert refreshed.status_code == 200, refreshed.text
    assert refreshed.json()["suggestions"][0]["current"] is True
    assert refreshed.json()["suggestions"][0]["origin"] == "llm"
    assert session.scalar(select(func.count()).select_from(MappingAssistRun)) == 1


def test_fallback_get_keeps_the_completed_run_and_reports_the_latest_attempt(client, monkeypatch):
    owner = _workspace(client, "Acme")
    created = _upload(client, owner, ASSISTED)
    job_id = created["job_id"]
    holder: dict[str, RecordingModel] = {"model": RecordingModel(_proposal("staff", "badge", "job_title"))}
    _use_model(client, holder)
    _enable(monkeypatch)

    first = client.post(f"/api/v1/imports/{job_id}/mapping-assist", headers=_headers(owner), json={})
    assert first.status_code == 200, first.text
    holder["model"] = RecordingModel(ProviderError("provider_timeout", "Mapping assistance timed out."))

    failed = client.post(
        f"/api/v1/imports/{job_id}/mapping-assist",
        headers=_headers(owner),
        json={"refresh": True},
    )
    assert failed.status_code == 200, failed.text
    assert failed.json()["status"] == "fallback"
    assert failed.json()["failure_code"] == "provider_timeout"
    assert failed.json()["suggestions"] == []

    current = client.get(f"/api/v1/imports/{job_id}/mapping-assist", headers=_headers(owner))
    assert current.status_code == 200, current.text
    body = current.json()
    assert body["run_id"] == first.json()["run_id"]
    assert body["status"] == "completed"
    assert body["suggestions"][0]["canonical_field"] == "job_title"
    assert body["latest_attempt"]["status"] == "fallback"
    assert body["latest_attempt"]["failure_code"] == "provider_timeout"
    assert body["latest_attempt"]["attempt_number"] == 2


def test_unconfigured_provider_and_unknown_sheet_do_not_call_openai(client, monkeypatch):
    owner = _workspace(client, "Acme")
    created = _upload(client, owner, ASSISTED)
    job_id = created["job_id"]

    def forbidden(_settings):
        raise AssertionError("the route called OpenAI")

    monkeypatch.setattr("relay.ingestion.assist.service._live_model", forbidden)
    monkeypatch.setenv("LLM_MAPPING_ENABLED", "true")
    monkeypatch.setenv("LLM_MODEL", "")
    monkeypatch.setenv("OPENAI_API_KEY", "")
    get_settings.cache_clear()

    fallback = client.post(f"/api/v1/imports/{job_id}/mapping-assist", headers=_headers(owner), json={})
    assert fallback.status_code == 200, fallback.text
    assert fallback.json()["status"] == "fallback"
    assert fallback.json()["failure_code"] == "provider_not_configured"

    monkeypatch.setenv("LLM_MODEL", "gpt-test")
    get_settings.cache_clear()
    model = RecordingModel(_proposal("staff", "badge", "job_title"))
    _use_model(client, model)
    unknown = client.post(
        f"/api/v1/imports/{job_id}/mapping-assist",
        headers=_headers(owner),
        json={"sheet_name": "Missing"},
    )
    assert unknown.status_code == 422
    assert unknown.json()["detail"]["code"] == "invalid_mapping"
    assert model.calls == 0


def test_custom_collision_is_not_presented_as_llm_and_confirms_as_human(client, monkeypatch):
    owner = _workspace(client, "Acme")
    created = _upload(client, owner, ASSISTED)
    job_id = created["job_id"]
    _use_model(client, RecordingModel(_proposal("staff", "badge", "employee_id")))
    _enable(monkeypatch)

    assisted = client.post(f"/api/v1/imports/{job_id}/mapping-assist", headers=_headers(owner), json={})
    assert assisted.status_code == 200, assisted.text
    suggestion = assisted.json()["suggestions"][0]
    assert suggestion["disposition"] == "custom"
    assert suggestion["canonical_field"] == "employee_id"
    assert suggestion["origin"] is None

    confirmed = client.put(
        f"/api/v1/imports/{job_id}/mappings",
        headers=_headers(owner),
        json={
            "decisions": [
                _decision("staff", "employee_id", "ignore", None),
                _decision("staff", "badge", "map", "employee_id"),
            ]
        },
    )
    assert confirmed.status_code == 200, confirmed.text
    origins = {item["source_field"]: item["origin"] for item in confirmed.json()["mappings"]}
    assert origins["badge"] == "human"


def test_get_does_not_request_a_new_run(client, monkeypatch):
    owner = _workspace(client, "Acme")
    created = _upload(client, owner, ASSISTED)
    model = RecordingModel(_proposal("staff", "badge", "job_title"))
    _use_model(client, model)
    _enable(monkeypatch)
    posted = client.post(
        f"/api/v1/imports/{created['job_id']}/mapping-assist",
        headers=_headers(owner),
        json={},
    )
    assert posted.status_code == 200, posted.text

    def forbidden(*_args, **_kwargs):
        raise AssertionError("GET requested a new assist run")

    monkeypatch.setattr("relay.api.routes.imports.request_mapping_assist", forbidden)
    listed = client.get(
        f"/api/v1/imports/{created['job_id']}/mapping-assist",
        headers=_headers(owner),
    )
    assert listed.status_code == 200, listed.text
    assert model.calls == 1


def _enable(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LLM_MAPPING_ENABLED", "true")
    monkeypatch.setenv("LLM_MODEL", "gpt-test")
    get_settings.cache_clear()


def _use_model(client, model) -> None:
    if isinstance(model, dict):
        client.app.dependency_overrides[get_mapping_model] = lambda: model["model"]
    else:
        client.app.dependency_overrides[get_mapping_model] = lambda: model


def _proposal(sheet: str, source: str, field: str) -> MappingCompletion:
    response = LlmMappingResponse.model_validate(
        {
            "suggestions": [
                {
                    "sheet_name": sheet,
                    "source_field": source,
                    "canonical_field": field,
                    "suggestion_type": "map",
                    "model_confidence": 0.81,
                    "explanation": "Proposed from the header.",
                    "evidence": [],
                    "alternatives": [],
                    "review_required": True,
                }
            ]
        }
    )
    content = json.dumps({"suggestions": [item.model_dump() for item in response.suggestions]})
    return MappingCompletion(
        response=response,
        completion_id="chatcmpl-test",
        response_model="gpt-test",
        system_fingerprint="fp",
        service_tier="default",
        finish_reason="stop",
        prompt_tokens=3,
        completion_tokens=4,
        total_tokens=7,
        completion_sha256=hashlib.sha256(content.encode("utf-8")).hexdigest(),
    )


def _workspace(client, name: str) -> dict:
    response = client.post("/api/v1/workspaces", json={"name": name})
    assert response.status_code == 201, response.text
    return response.json()


def _headers(workspace: dict) -> dict[str, str]:
    return {"X-Workspace-Id": workspace["id"]}


def _upload(client, workspace: dict, payload: bytes) -> dict:
    response = client.post(
        "/api/v1/imports",
        headers=_headers(workspace),
        files={"file": ("staff.csv", payload, "text/csv")},
    )
    assert response.status_code == 201, response.text
    return response.json()


def _decision(sheet: str, source: str, disposition: str, canonical: str | None) -> dict:
    return {
        "sheet_name": sheet,
        "source_field": source,
        "disposition": disposition,
        "canonical_field": canonical,
    }
