"""OpenRouter and OpenAI answer-generator wiring without live network calls."""

import json
from types import SimpleNamespace
from uuid import uuid4

import pytest

from relay.core.config import Settings
from relay.knowledge.chat import (
    OpenAIAnswerGenerator,
    build_answer_generator,
    client_kwargs,
    completion_request,
)
from relay.knowledge.errors import KnowledgeConfigError, KnowledgeError
from relay.knowledge.grounding import answer_from_hits
from relay.knowledge.retrieve import RetrievedChunk


class FakeCompletions:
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
        self.chat = SimpleNamespace(completions=FakeCompletions(outcomes))


def _settings(**overrides) -> Settings:
    base = {
        "_env_file": None,
        "openai_api_key": "sk-openai-test",
        "openrouter_api_key": "sk-or-test",
        "rag_llm_provider": "openrouter",
        "rag_llm_model": "configured/model",
        "rag_llm_base_url": "https://openrouter.ai/api/v1",
        "llm_max_retries": 0,
        "llm_timeout_seconds": 12,
    }
    base.update(overrides)
    return Settings(**base)


def _hit() -> RetrievedChunk:
    return RetrievedChunk(
        chunk_id=uuid4(),
        document_id=uuid4(),
        chunk_index=0,
        content="Expense reports must be submitted within 30 days.",
        filename="hr-policy.txt",
        page=2,
        section="Expenses",
        similarity=0.9,
        marker=1,
    )


def _completion(payload: dict) -> SimpleNamespace:
    return SimpleNamespace(
        choices=[
            SimpleNamespace(
                finish_reason="stop",
                message=SimpleNamespace(content=json.dumps(payload), refusal=None),
            )
        ]
    )


def test_settings_load_openrouter_environment(monkeypatch):
    monkeypatch.setenv("RAG_LLM_PROVIDER", "openrouter")
    monkeypatch.setenv("RAG_LLM_MODEL", "configured/model")
    monkeypatch.setenv("RAG_LLM_BASE_URL", "https://openrouter.ai/api/v1")
    monkeypatch.setenv("RAG_EMBEDDING_PROVIDER", "openrouter")
    monkeypatch.setenv("RAG_EMBEDDING_MODEL", "openai/text-embedding-3-small")
    monkeypatch.setenv("RAG_EMBEDDING_DIMENSIONS", "1536")
    monkeypatch.setenv("OPENROUTER_API_KEY", "sk-or-from-env")
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)

    settings = Settings(_env_file=None)

    assert settings.rag_llm_provider == "openrouter"
    assert settings.rag_llm_model == "configured/model"
    assert settings.rag_llm_base_url == "https://openrouter.ai/api/v1"
    assert settings.embedding_provider == "openrouter"
    assert settings.embedding_model == "openai/text-embedding-3-small"
    assert settings.embedding_dimensions == 1536
    assert settings.openrouter_api_key == "sk-or-from-env"
    assert settings.openai_api_key is None


def test_openrouter_client_uses_configured_base_url_and_api_key():
    settings = _settings()
    kwargs = client_kwargs(settings)

    assert kwargs["api_key"] == "sk-or-test"
    assert kwargs["base_url"] == "https://openrouter.ai/api/v1"
    assert kwargs["timeout"] == 12
    assert kwargs["max_retries"] == 0
    assert "sk-openai-test" not in kwargs.values()


def test_openrouter_defaults_base_url_when_unset():
    settings = _settings(rag_llm_base_url="")
    assert client_kwargs(settings)["base_url"] == "https://openrouter.ai/api/v1"


def test_openai_provider_remains_available_without_openrouter_base_url():
    settings = _settings(
        rag_llm_provider="openai",
        rag_llm_model="gpt-4o-mini",
        rag_llm_base_url="",
        openrouter_api_key=None,
    )
    kwargs = client_kwargs(settings)

    assert kwargs["api_key"] == "sk-openai-test"
    assert "base_url" not in kwargs


def test_openrouter_request_is_openai_compatible_json_schema_without_store():
    settings = _settings()
    body = completion_request(settings, "When are expenses due?", [_hit()])

    assert body["model"] == "configured/model"
    assert body["temperature"] == 0
    assert body["max_completion_tokens"] == 4000
    assert body["messages"][0]["role"] == "system"
    assert "Never invent a source" in body["messages"][0]["content"]
    assert body["response_format"]["type"] == "json_schema"
    assert body["response_format"]["json_schema"]["strict"] is True
    assert body["response_format"]["json_schema"]["name"] == "relay_grounded_answer"
    assert "store" not in body
    assert body["extra_body"]["provider"] == {"require_parameters": True}
    assert body["extra_body"]["reasoning"] == {"effort": "low"}
    serialized = json.dumps(body)
    assert "sk-or-test" not in serialized
    assert "sk-openai-test" not in serialized


def test_openai_request_keeps_store_false():
    settings = _settings(rag_llm_provider="openai", rag_llm_model="gpt-4o-mini", rag_llm_base_url="")
    body = completion_request(settings, "When are expenses due?", [_hit()])

    assert body["store"] is False
    assert "extra_body" not in body


def test_structured_json_response_is_parsed_and_citations_stay_grounded():
    payload = {
        "sufficient": True,
        "answer": "Expense reports are due within 30 days. [1]",
        "used_evidence": [1, 99],
        "inferences": ["The deadline is strict."],
        "conflicts": [],
    }
    client = FakeClient([_completion(payload)])
    generator = build_answer_generator(_settings(), client=client)
    hit = _hit()

    result = answer_from_hits("When are expenses due?", [hit], threshold=0.25, generator=generator)

    assert len(client.chat.completions.calls) == 1
    assert client.chat.completions.calls[0]["model"] == "configured/model"
    assert result.insufficient_evidence is False
    assert len(result.citations) == 1
    assert result.citations[0].chunk_id == hit.chunk_id
    assert result.citations[0].excerpt == hit.content
    assert result.citations[0].filename == "hr-policy.txt"
    assert "[1]" in result.answer
    assert "30" in result.answer
    assert result.inferences == ("The deadline is strict.",)


def test_fabricated_citation_numbers_are_dropped_before_return():
    payload = {
        "sufficient": True,
        "answer": "Parental leave is 40 days. [7]",
        "used_evidence": [7],
        "inferences": [],
        "conflicts": [],
    }
    generator = OpenAIAnswerGenerator(_settings(), client=FakeClient([_completion(payload)]))

    result = answer_from_hits("How much leave?", [_hit()], threshold=0.25, generator=generator)

    assert result.insufficient_evidence is True
    assert result.citations == ()
    assert "40" not in result.answer


def test_missing_openrouter_key_is_a_configuration_error(monkeypatch):
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    settings = _settings(openrouter_api_key=None)

    with pytest.raises(KnowledgeConfigError) as exc:
        build_answer_generator(settings)

    assert exc.value.code == "assistant_not_configured"


def test_unsupported_provider_is_rejected():
    settings = Settings.model_construct(
        openai_api_key="sk-openai-test",
        openrouter_api_key=None,
        rag_llm_provider="local",
        rag_llm_model="made-up",
        rag_llm_base_url="",
        llm_max_retries=0,
        llm_timeout_seconds=12,
    )

    with pytest.raises(KnowledgeConfigError) as exc:
        build_answer_generator(settings)

    assert exc.value.code == "assistant_provider_unsupported"


def test_length_finish_with_complete_json_is_kept():
    payload = {
        "sufficient": True,
        "answer": "Expense reports are due within 30 days. [1]",
        "used_evidence": [1],
        "inferences": [],
        "conflicts": [],
    }
    generator = OpenAIAnswerGenerator(
        _settings(),
        client=FakeClient(
            [
                SimpleNamespace(
                    choices=[
                        SimpleNamespace(
                            finish_reason="length",
                            message=SimpleNamespace(content=json.dumps(payload), refusal=None),
                        )
                    ]
                )
            ]
        ),
    )

    draft = generator.complete("When are expenses due?", [_hit()])

    assert draft.sufficient is True
    assert "30" in draft.answer


def test_length_finish_with_truncated_json_is_a_provider_error():
    truncated = SimpleNamespace(
        choices=[
            SimpleNamespace(
                finish_reason="length",
                message=SimpleNamespace(content='{"sufficient": true, "answer":', refusal=None),
            )
        ]
    )
    client = FakeClient([truncated, truncated])
    generator = OpenAIAnswerGenerator(_settings(), client=client)

    with pytest.raises(KnowledgeError) as exc:
        generator.complete("When are expenses due?", [_hit()])

    assert exc.value.code == "invalid_model_output"
    assert "truncated" in exc.value.message
    assert len(client.chat.completions.calls) == 2


def test_invalid_json_from_provider_is_rejected():
    bad = SimpleNamespace(
        choices=[SimpleNamespace(finish_reason="stop", message=SimpleNamespace(content="{not-json", refusal=None))]
    )
    generator = OpenAIAnswerGenerator(_settings(), client=FakeClient([bad]))

    with pytest.raises(KnowledgeError) as exc:
        generator.complete("When are expenses due?", [_hit()])

    assert exc.value.code == "invalid_model_output"


class _StatusError(Exception):
    def __init__(self, status_code: int) -> None:
        self.status_code = status_code
        super().__init__("provider error")


def test_a_blank_model_is_a_configuration_error():
    settings = _settings(rag_llm_model=" ")

    with pytest.raises(KnowledgeConfigError) as exc:
        build_answer_generator(settings)

    assert exc.value.code == "assistant_not_configured"
    assert "RAG_LLM_MODEL" in exc.value.message


def test_a_refusal_is_not_a_successful_answer():
    generator = OpenAIAnswerGenerator(
        _settings(),
        client=FakeClient(
            [
                SimpleNamespace(
                    choices=[
                        SimpleNamespace(
                            finish_reason="stop",
                            message=SimpleNamespace(content=None, refusal="I will not answer that."),
                        )
                    ]
                )
            ]
        ),
    )

    with pytest.raises(KnowledgeError) as exc:
        generator.complete("When are expenses due?", [_hit()])

    assert exc.value.code == "invalid_model_output"
    assert "refused" in exc.value.message


def test_a_truncated_reply_is_retried_once_with_a_shorter_request():
    payload = {
        "sufficient": True,
        "answer": "Expense reports are due within 30 days. [1]",
        "used_evidence": [1],
        "inferences": [],
        "conflicts": [],
    }
    truncated = SimpleNamespace(
        choices=[
            SimpleNamespace(
                finish_reason="length",
                message=SimpleNamespace(content='{"sufficient": true, "answer":', refusal=None),
            )
        ]
    )
    client = FakeClient([truncated, _completion(payload)])
    generator = OpenAIAnswerGenerator(_settings(), client=client)

    draft = generator.complete("When are expenses due?", [_hit()])

    assert draft.sufficient is True
    assert len(client.chat.completions.calls) == 2
    assert "shorter" in client.chat.completions.calls[1]["messages"][-1]["content"].lower()


def test_a_second_truncated_reply_remains_a_failure():
    truncated = SimpleNamespace(
        choices=[
            SimpleNamespace(
                finish_reason="length",
                message=SimpleNamespace(content='{"sufficient":', refusal=None),
            )
        ]
    )
    client = FakeClient([truncated, truncated])
    generator = OpenAIAnswerGenerator(_settings(), client=client)

    with pytest.raises(KnowledgeError) as exc:
        generator.complete("When are expenses due?", [_hit()])

    assert exc.value.code == "invalid_model_output"
    assert "truncated" in exc.value.message
    assert len(client.chat.completions.calls) == 2


def test_a_refusal_is_not_retried():
    client = FakeClient(
        [
            SimpleNamespace(
                choices=[
                    SimpleNamespace(
                        finish_reason="stop",
                        message=SimpleNamespace(content=None, refusal="I will not answer that."),
                    )
                ]
            )
        ]
    )
    generator = OpenAIAnswerGenerator(_settings(), client=client)

    with pytest.raises(KnowledgeError) as exc:
        generator.complete("When are expenses due?", [_hit()])

    assert "refused" in exc.value.message
    assert len(client.chat.completions.calls) == 1


def test_provider_errors_are_not_treated_as_answers():
    limited = OpenAIAnswerGenerator(_settings(), client=FakeClient([_StatusError(429)]))
    missing = OpenAIAnswerGenerator(_settings(), client=FakeClient([_StatusError(404)]))
    unpaid = OpenAIAnswerGenerator(_settings(), client=FakeClient([_StatusError(402)]))

    with pytest.raises(KnowledgeError) as rate_limited:
        limited.complete("When are expenses due?", [_hit()])
    with pytest.raises(KnowledgeError) as not_found:
        missing.complete("When are expenses due?", [_hit()])
    with pytest.raises(KnowledgeConfigError) as credits:
        unpaid.complete("When are expenses due?", [_hit()])

    assert "rate-limited" in rate_limited.value.message
    assert not_found.value.code == "assistant_unavailable"
    assert "not found" in not_found.value.message
    assert credits.value.code == "assistant_insufficient_credits"
