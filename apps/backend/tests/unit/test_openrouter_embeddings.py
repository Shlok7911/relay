"""OpenRouter embedding request construction and error mapping without live calls."""

from types import SimpleNamespace

import pytest

from relay.core.config import Settings
from relay.knowledge.embeddings import (
    OpenAIEmbeddingProvider,
    build_embedding_provider,
    embedding_client_kwargs,
    embedding_request,
)
from relay.knowledge.errors import KnowledgeConfigError, KnowledgeError
from relay.models.knowledge import EMBEDDING_DIMENSIONS


class StatusError(Exception):
    def __init__(self, status_code: int, message: str = "provider error") -> None:
        self.status_code = status_code
        super().__init__(message)


class FakeEmbeddings:
    def __init__(self, outcomes: list) -> None:
        self.calls: list[dict] = []
        self._outcomes = list(outcomes)

    def create(self, **kwargs):
        self.calls.append(kwargs)
        outcome = self._outcomes.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome


class FakeClient:
    def __init__(self, outcomes: list) -> None:
        self.embeddings = FakeEmbeddings(outcomes)


def _settings(**overrides) -> Settings:
    base = {
        "_env_file": None,
        "openai_api_key": None,
        "openrouter_api_key": "sk-or-test",
        "embedding_provider": "openrouter",
        "embedding_model": "openai/text-embedding-3-small",
        "embedding_dimensions": EMBEDDING_DIMENSIONS,
        "rag_llm_base_url": "https://openrouter.ai/api/v1",
        "llm_max_retries": 0,
        "llm_timeout_seconds": 12,
    }
    base.update(overrides)
    return Settings(**base)


def _vector(value: float = 0.01) -> list[float]:
    return [value] * EMBEDDING_DIMENSIONS


def _response(vectors: list[list[float]]) -> SimpleNamespace:
    return SimpleNamespace(
        data=[SimpleNamespace(index=index, embedding=vector) for index, vector in enumerate(vectors)]
    )


def test_openrouter_embedding_request_uses_the_backend_key_and_not_openai():
    settings = _settings()
    kwargs = embedding_client_kwargs(settings)
    body = embedding_request(settings, ["expense reports"])

    assert kwargs["api_key"] == "sk-or-test"
    assert kwargs["base_url"] == "https://openrouter.ai/api/v1"
    assert kwargs["max_retries"] == 0
    assert body["model"] == "openai/text-embedding-3-small"
    assert body["input"] == ["expense reports"]
    assert body["dimensions"] == 1536
    assert "api_key" not in body
    assert "sk-or-test" not in str(body)


def test_openrouter_defaults_base_url_when_unset():
    settings = _settings(rag_llm_base_url="")
    assert embedding_client_kwargs(settings)["base_url"] == "https://openrouter.ai/api/v1"


def test_missing_openrouter_key_is_a_configuration_error():
    settings = _settings(openrouter_api_key=None)

    with pytest.raises(KnowledgeConfigError) as exc:
        build_embedding_provider(settings)

    assert exc.value.code == "embedding_not_configured"
    assert "OPENROUTER_API_KEY" in exc.value.message
    assert "OPENAI_API_KEY" not in exc.value.message


def test_single_and_batch_embeddings_are_parsed_in_order():
    client = FakeClient(
        [
            _response([_vector(0.1)]),
            _response([_vector(0.2), _vector(0.3)]),
        ]
    )
    provider = OpenAIEmbeddingProvider(_settings(), client=client)

    query = provider.embed_query("when are expenses due?")
    batch = provider.embed_documents(["one", "two"])

    assert provider.provider == "openrouter"
    assert len(query) == 1536
    assert query[0] == 0.1
    assert [item[0] for item in batch] == [0.2, 0.3]
    assert client.embeddings.calls[0]["input"] == ["when are expenses due?"]
    assert client.embeddings.calls[1]["input"] == ["one", "two"]


def test_malformed_and_short_responses_are_rejected():
    provider = OpenAIEmbeddingProvider(
        _settings(),
        client=FakeClient([_response([]), _response([[0.0]]), SimpleNamespace(data=[SimpleNamespace(index=0, embedding="nope")])]),
    )

    with pytest.raises(KnowledgeError) as incomplete:
        provider.embed_query("policy")
    assert incomplete.value.code == "embedding_unavailable"

    with pytest.raises(KnowledgeConfigError) as short:
        provider.embed_query("policy")
    assert short.value.code == "embedding_dimension_mismatch"

    with pytest.raises(KnowledgeError) as unusable:
        provider.embed_query("policy")
    assert unusable.value.code == "embedding_unavailable"


def test_http_402_is_insufficient_credits_and_not_retried():
    client = FakeClient([StatusError(402), StatusError(402)])
    provider = OpenAIEmbeddingProvider(_settings(llm_max_retries=2), client=client)

    with pytest.raises(KnowledgeConfigError) as exc:
        provider.embed_query("policy")

    assert exc.value.code == "embedding_insufficient_credits"
    assert "insufficient credits" in exc.value.message
    assert len(client.embeddings.calls) == 1


def test_http_429_is_rate_limited():
    provider = OpenAIEmbeddingProvider(_settings(), client=FakeClient([StatusError(429)]))

    with pytest.raises(KnowledgeError) as exc:
        provider.embed_query("policy")

    assert exc.value.code == "embedding_unavailable"
    assert "rate-limited" in exc.value.message


def test_http_401_and_404_are_reported_without_payloads():
    unauthorized = OpenAIEmbeddingProvider(_settings(), client=FakeClient([StatusError(401, "secret-key")]))
    missing = OpenAIEmbeddingProvider(_settings(), client=FakeClient([StatusError(404)]))

    with pytest.raises(KnowledgeConfigError) as auth:
        unauthorized.embed_query("policy")
    with pytest.raises(KnowledgeError) as not_found:
        missing.embed_query("policy")

    assert auth.value.code == "embedding_unauthorized"
    assert "secret-key" not in auth.value.message
    assert not_found.value.code == "embedding_unavailable"
    assert "not found" in not_found.value.message
