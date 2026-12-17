"""Public demo credential, read-only mode, and pinned workspace checks."""

from unittest.mock import patch

import pytest

from relay.api.errors import APIError
from relay.core.config import get_settings

SECRET = "relay-test-service-secret"


@pytest.fixture(autouse=True)
def _reset_settings(monkeypatch):
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


def _auth(**extra: str) -> dict[str, str]:
    return {"X-Relay-Service-Token": SECRET, **extra}


def _enable(monkeypatch, *, demo: bool, workspace_id: str | None = None) -> None:
    monkeypatch.setenv("RELAY_SERVICE_SECRET", SECRET)
    monkeypatch.setenv("RELAY_DEMO_MODE", "true" if demo else "false")
    if workspace_id is None:
        monkeypatch.delenv("RELAY_WORKSPACE_ID", raising=False)
    else:
        monkeypatch.setenv("RELAY_WORKSPACE_ID", workspace_id)
    get_settings.cache_clear()


def test_missing_service_secret_is_rejected(client, monkeypatch):
    _enable(monkeypatch, demo=False)
    response = client.get("/api/v1/datasets")
    assert response.status_code == 401
    assert response.json()["detail"]["code"] == "service_unauthorized"


def test_incorrect_service_secret_is_rejected(client, monkeypatch):
    _enable(monkeypatch, demo=False)
    response = client.get("/api/v1/datasets", headers={"X-Relay-Service-Token": "wrong-secret"})
    assert response.status_code == 401
    assert response.json()["detail"]["code"] == "service_unauthorized"


def test_correct_service_secret_reaches_the_workspace_check(client, monkeypatch):
    _enable(monkeypatch, demo=False)
    missing_workspace = client.get("/api/v1/datasets", headers=_auth())
    assert missing_workspace.status_code == 401
    assert missing_workspace.json()["detail"]["code"] == "workspace_required"

    created = client.post("/api/v1/workspaces", json={"name": "Northstar"}, headers=_auth())
    assert created.status_code == 201, created.text


def test_demo_mode_without_a_configured_secret_is_rejected(client, monkeypatch):
    monkeypatch.setenv("RELAY_SERVICE_SECRET", "")
    monkeypatch.setenv("RELAY_DEMO_MODE", "true")
    get_settings.cache_clear()
    response = client.get("/api/v1/datasets", headers={"X-Relay-Service-Token": "anything"})
    assert response.status_code == 401
    assert response.json()["detail"]["code"] == "service_unauthorized"


def test_demo_mode_blocks_mutations_and_keeps_reads(client, monkeypatch):
    _enable(monkeypatch, demo=False)
    created = client.post("/api/v1/workspaces", json={"name": "Northstar"}, headers=_auth())
    assert created.status_code == 201, created.text
    workspace_id = created.json()["id"]
    headers = _auth(**{"X-Workspace-Id": workspace_id})

    _enable(monkeypatch, demo=True)
    listed = client.get("/api/v1/datasets", headers=headers)
    assert listed.status_code == 200, listed.text
    loaded = client.get(f"/api/v1/workspaces/{workspace_id}", headers=headers)
    assert loaded.status_code == 200, loaded.text
    assert loaded.json()["name"] == "Northstar"

    created_again = client.post("/api/v1/workspaces", json={"name": "Elsewhere"}, headers=_auth())
    assert created_again.status_code == 403
    assert created_again.json()["detail"]["code"] == "demo_read_only"
    renamed = client.patch(
        f"/api/v1/workspaces/{workspace_id}",
        headers=headers,
        json={"name": "Renamed"},
    )
    assert renamed.status_code == 403
    assert client.post("/api/v1/imports", headers=headers).status_code == 403
    assert client.post("/api/v1/documents", headers=headers).status_code == 403
    assert client.post("/api/v1/datasets", headers=headers).status_code == 403
    assert client.put("/api/v1/datasets/headcount-source", headers=headers, json={"dataset_id": None}).status_code == 403
    assert client.delete(f"/api/v1/documents/{workspace_id}", headers=headers).status_code == 403

    unchanged = client.get(f"/api/v1/workspaces/{workspace_id}", headers=headers)
    assert unchanged.status_code == 200
    assert unchanged.json()["name"] == "Northstar"

    for path in ("/docs", "/redoc", "/openapi.json"):
        hidden = client.get(path, headers=_auth())
        assert hidden.status_code == 404


def test_demo_mode_allows_read_only_ai_queries(client, monkeypatch):
    _enable(monkeypatch, demo=False)
    created = client.post("/api/v1/workspaces", json={"name": "Northstar"}, headers=_auth())
    workspace_id = created.json()["id"]
    _enable(monkeypatch, demo=True)
    headers = _auth(**{"X-Workspace-Id": workspace_id})

    with patch(
        "relay.api.routes.assistant.answer_question",
        side_effect=APIError(422, "query_stopped", "stopped"),
    ):
        question = client.post("/api/v1/assistant/questions", headers=headers, json={"question": "What is the SLA?"})
    assert question.status_code == 422
    assert question.json()["detail"]["code"] == "query_stopped"

    with patch(
        "relay.api.routes.assistant.answer_workspace_question",
        side_effect=RuntimeError("stopped"),
    ):
        query = client.post("/api/v1/assistant/query", headers=headers, json={"question": "How many employees?"})
    assert query.status_code == 500
    assert query.json()["detail"]["code"] == "assistant_failed"

    with patch(
        "relay.api.routes.datasets.answer_structured_question",
        side_effect=APIError(422, "query_stopped", "stopped"),
    ):
        structured = client.post("/api/v1/datasets/query", headers=headers, json={"question": "How many employees?"})
    assert structured.status_code == 422
    assert structured.json()["detail"]["code"] == "query_stopped"


def test_browser_workspace_header_cannot_override_the_configured_workspace(client, monkeypatch):
    _enable(monkeypatch, demo=False)
    northstar = client.post("/api/v1/workspaces", json={"name": "Northstar"}, headers=_auth())
    other = client.post("/api/v1/workspaces", json={"name": "Elsewhere"}, headers=_auth())
    assert northstar.status_code == 201 and other.status_code == 201
    northstar_id = northstar.json()["id"]
    other_id = other.json()["id"]

    _enable(monkeypatch, demo=False, workspace_id=northstar_id)
    rejected = client.get(
        f"/api/v1/workspaces/{other_id}",
        headers=_auth(**{"X-Workspace-Id": other_id}),
    )
    assert rejected.status_code == 403
    assert rejected.json()["detail"]["code"] == "workspace_mismatch"

    pinned = _auth(**{"X-Workspace-Id": northstar_id})
    cross = client.get(f"/api/v1/workspaces/{other_id}", headers=pinned)
    assert cross.status_code == 404
    loaded = client.get(f"/api/v1/workspaces/{northstar_id}", headers=pinned)
    assert loaded.status_code == 200
    assert loaded.json()["id"] == northstar_id
    assert loaded.json()["name"] == "Northstar"

    datasets = client.get("/api/v1/datasets", headers=_auth(**{"X-Workspace-Id": other_id}))
    assert datasets.status_code == 403
