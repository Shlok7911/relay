"""Upload, ask, delete, and keep one workspace from reading another."""

from uuid import uuid4

import pytest

from relay.api.deps import get_answer_model, get_embedder
from relay.core.config import get_settings
from relay.knowledge.grounding import INSUFFICIENT_ANSWER, DraftAnswer
from relay.models.knowledge import EMBEDDING_DIMENSIONS

POLICY = (
    "Expense reports must be submitted within 30 days of the purchase.\n\n"
    "The office is closed on Sundays and public holidays.\n"
)


class KeywordEmbedder:
    provider = "test"
    model = "test-embedding"
    dimensions = EMBEDDING_DIMENSIONS

    def embed_documents(self, texts):
        return [self.embed_query(text) for text in texts]

    def embed_query(self, text: str) -> list[float]:
        vector = [0.0] * EMBEDDING_DIMENSIONS
        lowered = text.lower()
        if "expense" in lowered or "30 days" in lowered:
            vector[0] = 1.0
        elif "sunday" in lowered or "closed" in lowered:
            vector[1] = 1.0
        else:
            vector[2] = 1.0
        return vector


class ScriptedAnswer:
    def __init__(self) -> None:
        self.calls = 0

    def complete(self, question, evidence):
        self.calls += 1
        first = evidence[0]
        return DraftAnswer(
            sufficient=True,
            answer=f"{first.content} [{first.marker}]",
            used_evidence=(first.marker,),
            inferences=(),
        )


def test_upload_answers_with_a_citation_and_delete_removes_it(client, monkeypatch):
    _small_chunks(monkeypatch)
    owner = _workspace(client, "Acme Knowledge")
    embedder = KeywordEmbedder()
    answerer = ScriptedAnswer()
    client.app.dependency_overrides[get_embedder] = lambda: embedder
    client.app.dependency_overrides[get_answer_model] = lambda: answerer

    created = client.post(
        "/api/v1/documents",
        headers=_headers(owner),
        files={"file": ("hr-policy.txt", POLICY.encode(), "text/plain")},
    )
    assert created.status_code == 201, created.text
    body = created.json()
    assert body["status"] == "ready"
    assert body["filename"] == "hr-policy.txt"
    assert body["chunk_count"] >= 2
    assert "workspace_id" not in body

    listed = client.get("/api/v1/documents", headers=_headers(owner))
    assert listed.status_code == 200, listed.text
    assert [item["id"] for item in listed.json()["documents"]] == [body["id"]]

    expense = client.post(
        "/api/v1/assistant/questions",
        headers=_headers(owner),
        json={"question": "When are expense reports due?"},
    )
    assert expense.status_code == 200, expense.text
    answer = expense.json()
    assert answer["insufficient_evidence"] is False
    assert answer["citations"][0]["filename"] == "hr-policy.txt"
    assert answer["citations"][0]["page"] is None
    assert "30 days" in answer["citations"][0]["excerpt"]
    assert answer["citations"][0]["document_id"] == body["id"]
    assert "workspace_id" not in answer["citations"][0]

    sunday = client.post(
        "/api/v1/assistant/questions",
        headers=_headers(owner),
        json={"question": "Is the office open on Sunday?"},
    )
    assert sunday.status_code == 200, sunday.text
    assert "closed" in sunday.json()["citations"][0]["excerpt"].lower()

    missing = client.post(
        "/api/v1/assistant/questions",
        headers=_headers(owner),
        json={"question": "What is the parental leave allowance?"},
    )
    assert missing.status_code == 200, missing.text
    assert missing.json()["insufficient_evidence"] is True
    assert missing.json()["citations"] == []
    assert missing.json()["answer"] == INSUFFICIENT_ANSWER

    removed = client.delete(f"/api/v1/documents/{body['id']}", headers=_headers(owner))
    assert removed.status_code == 204, removed.text
    assert client.get("/api/v1/documents", headers=_headers(owner)).json()["documents"] == []
    after = client.post(
        "/api/v1/assistant/questions",
        headers=_headers(owner),
        json={"question": "When are expense reports due?"},
    )
    assert after.json()["insufficient_evidence"] is True
    assert "30 days" not in after.json()["answer"]


def test_another_workspace_cannot_list_read_delete_or_retrieve(client, monkeypatch):
    _small_chunks(monkeypatch)
    owner = _workspace(client, "Owner Knowledge")
    other = _workspace(client, "Other Knowledge")
    client.app.dependency_overrides[get_embedder] = lambda: KeywordEmbedder()
    client.app.dependency_overrides[get_answer_model] = lambda: ScriptedAnswer()

    created = client.post(
        "/api/v1/documents",
        headers=_headers(owner),
        files={"file": ("hr-policy.txt", POLICY.encode(), "text/plain")},
    )
    assert created.status_code == 201, created.text
    document_id = created.json()["id"]

    assert client.get("/api/v1/documents", headers=_headers(other)).json()["documents"] == []
    hidden = client.get(f"/api/v1/documents/{document_id}", headers=_headers(other))
    assert hidden.status_code == 404
    assert hidden.json()["detail"]["code"] == "document_not_found"
    hidden_chunks = client.get(f"/api/v1/documents/{document_id}/chunks", headers=_headers(other))
    assert hidden_chunks.status_code == 404
    denied = client.delete(f"/api/v1/documents/{document_id}", headers=_headers(other))
    assert denied.status_code == 404
    still_there = client.get(f"/api/v1/documents/{document_id}", headers=_headers(owner))
    assert still_there.status_code == 200

    leaked = client.post(
        "/api/v1/assistant/questions",
        headers=_headers(other),
        json={"question": "When are expense reports due?"},
    )
    assert leaked.status_code == 200, leaked.text
    assert leaked.json()["insufficient_evidence"] is True
    assert leaked.json()["citations"] == []
    assert "30 days" not in leaked.json()["answer"]
    assert "hr-policy" not in leaked.json()["answer"]


def test_a_missing_provider_key_is_reported_and_stores_nothing(client, monkeypatch):
    monkeypatch.setenv("RAG_EMBEDDING_PROVIDER", "openai")
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    get_settings.cache_clear()
    owner = _workspace(client, "Unconfigured")

    created = client.post(
        "/api/v1/documents",
        headers=_headers(owner),
        files={"file": ("notes.txt", b"A policy.", "text/plain")},
    )
    assert created.status_code == 503, created.text
    assert created.json()["detail"]["code"] == "embedding_not_configured"
    assert client.get("/api/v1/documents", headers=_headers(owner)).json()["documents"] == []


def test_blank_text_is_stored_as_a_failed_document(client, monkeypatch):
    _small_chunks(monkeypatch)
    owner = _workspace(client, "Blank Docs")
    client.app.dependency_overrides[get_embedder] = lambda: KeywordEmbedder()

    created = client.post(
        "/api/v1/documents",
        headers=_headers(owner),
        files={"file": ("empty.txt", b" \n\n ", "text/plain")},
    )
    assert created.status_code == 201, created.text
    body = created.json()
    assert body["status"] == "failed"
    assert body["chunk_count"] == 0
    assert body["error_detail"]
    chunks = client.get(f"/api/v1/documents/{body['id']}/chunks", headers=_headers(owner))
    assert chunks.json()["chunks"] == []


def test_questions_cannot_choose_a_workspace(client):
    owner = _workspace(client, "Question Scope")
    rejected = client.post(
        "/api/v1/assistant/questions",
        headers=_headers(owner),
        json={"question": "Hello", "workspace_id": str(uuid4())},
    )
    assert rejected.status_code == 422


def test_questions_cannot_enable_retrieval_debug_from_the_browser(client):
    owner = _workspace(client, "Debug Scope")
    rejected = client.post(
        "/api/v1/assistant/questions",
        headers=_headers(owner),
        json={"question": "Hello", "rag_debug_retrieval": True, "debug": True},
    )
    assert rejected.status_code == 422


def _small_chunks(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("RAG_CHUNK_SIZE", "80")
    monkeypatch.setenv("RAG_CHUNK_OVERLAP", "0")
    get_settings.cache_clear()


def _workspace(client, name: str) -> dict:
    response = client.post("/api/v1/workspaces", json={"name": name})
    assert response.status_code == 201, response.text
    return response.json()


def _headers(workspace: dict) -> dict[str, str]:
    return {"X-Workspace-Id": workspace["id"]}
