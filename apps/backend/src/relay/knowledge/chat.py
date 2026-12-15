"""Chat completion for a grounded answer.

OpenAI and OpenRouter both speak the OpenAI Chat Completions API. The
model returns structured JSON. Citation text still comes from the
retrieved chunks, not from the completion.
"""

import json
import time
from collections.abc import Sequence
from typing import Any

from pydantic import BaseModel, ConfigDict, ValidationError

from relay.core.config import Settings
from relay.core.llm_pace import before_model_request, retry_delay_seconds
from relay.core.logging import get_logger
from relay.knowledge.errors import KnowledgeConfigError, KnowledgeError
from relay.knowledge.grounding import DraftAnswer, DraftConflict, build_messages
from relay.knowledge.retrieve import RetrievedChunk

logger = get_logger(__name__)

_SCHEMA_NAME = "relay_grounded_answer"
_MAX_COMPLETION_TOKENS = 4000
_SHORTER_REPLY = (
    "The previous reply was cut off. Return one shorter JSON object only. "
    "Keep answer to two sentences, use at most one inference, and describe at most one conflict in one sentence."
)
_COMPLETE_FINISH = frozenset({None, "stop"})
_RETRYABLE_STATUS = frozenset({408, 429, 500, 502, 503, 504})
_AUTH_STATUS = frozenset({401, 403})
_DEFAULT_OPENROUTER_BASE_URL = "https://openrouter.ai/api/v1"
_SUPPORTED_PROVIDERS = frozenset({"openai", "openrouter"})

_WIRE_SCHEMA: dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "required": ["sufficient", "answer", "used_evidence", "inferences", "conflicts"],
    "properties": {
        "sufficient": {"type": "boolean"},
        "answer": {"type": "string"},
        "used_evidence": {"type": "array", "items": {"type": "integer"}},
        "inferences": {"type": "array", "items": {"type": "string"}},
        "conflicts": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["summary", "evidence"],
                "properties": {
                    "summary": {"type": "string"},
                    "evidence": {"type": "array", "items": {"type": "integer"}},
                },
            },
        },
    },
}


class _ConflictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")

    summary: str
    evidence: list[int]


class _DraftModel(BaseModel):
    model_config = ConfigDict(extra="forbid")

    sufficient: bool
    answer: str
    used_evidence: list[int]
    inferences: list[str]
    conflicts: list[_ConflictModel]


class OpenAIAnswerGenerator:
    """OpenAI-compatible chat completions adapter for grounded answers."""

    def __init__(self, settings: Settings, *, client: Any | None = None) -> None:
        self._settings = settings
        self._client = client
        self.provider = _provider_name(settings)
        self.model = settings.rag_llm_model.strip()

    def complete(self, question: str, evidence: Sequence[RetrievedChunk]) -> DraftAnswer:
        client = self._client if self._client is not None else _live_client(self._settings)
        body = completion_request(self._settings, question, evidence)
        draft = self._complete_once(client, body)
        if _is_truncation(draft):
            draft = self._complete_once(client, shorter_completion_request(body))
        if isinstance(draft, KnowledgeError):
            raise draft
        return draft

    def _complete_once(self, client: Any, body: dict[str, Any]) -> DraftAnswer | KnowledgeError:
        attempts = max(0, self._settings.llm_max_retries) + 1
        last_error: KnowledgeError | None = None
        started = time.monotonic()
        for attempt in range(1, attempts + 1):
            before_model_request(self._settings)
            try:
                completion = client.chat.completions.create(**body)
            except Exception as exc:
                last_error = _error_for_exception(exc)
                if attempt >= attempts or not _retryable(exc):
                    return last_error
                delay = retry_delay_seconds(self._settings, exc, attempt, started)
                if delay is None:
                    return last_error
                if delay > 0:
                    time.sleep(delay)
                continue
            return _draft_from_completion(completion)
        if last_error is None:
            return KnowledgeError("assistant_unavailable", "The assistant is unavailable.")
        return last_error


def build_answer_generator(settings: Settings, *, client: Any | None = None) -> OpenAIAnswerGenerator:
    provider = _provider_name(settings)
    if provider not in _SUPPORTED_PROVIDERS:
        raise KnowledgeConfigError(
            "assistant_provider_unsupported",
            "The configured assistant provider is not supported.",
        )
    if not _api_key(settings, provider) or not settings.rag_llm_model.strip():
        raise KnowledgeConfigError(
            "assistant_not_configured",
            _missing_config_message(provider),
        )
    return OpenAIAnswerGenerator(settings, client=client)


def completion_request(
    settings: Settings,
    question: str,
    evidence: Sequence[RetrievedChunk],
) -> dict[str, Any]:
    """OpenAI-compatible chat.completions.create kwargs. Never includes API keys."""

    provider = _provider_name(settings)
    body: dict[str, Any] = {
        "model": settings.rag_llm_model.strip(),
        "temperature": 0,
        "max_completion_tokens": _MAX_COMPLETION_TOKENS,
        "messages": build_messages(question, evidence),
        "response_format": {
            "type": "json_schema",
            "json_schema": {"name": _SCHEMA_NAME, "strict": True, "schema": _WIRE_SCHEMA},
        },
    }
    if provider == "openai":
        # OpenAI-only retention control. OpenRouter rejects unknown fields on some routes.
        body["store"] = False
    if provider == "openrouter":
        # Fail rather than silently drop json_schema when no free endpoint supports it.
        # This free model spends the completion budget on reasoning before the JSON.
        # A low effort keeps that trace short enough for the structured answer to finish.
        body["extra_body"] = {
            "provider": {"require_parameters": True},
            "reasoning": {"effort": "low"},
        }
    return body


def shorter_completion_request(body: dict[str, Any]) -> dict[str, Any]:
    """One explicit shorter retry. The original request is left unchanged."""

    retry = dict(body)
    retry["messages"] = [*body["messages"], {"role": "user", "content": _SHORTER_REPLY}]
    return retry


def client_kwargs(settings: Settings) -> dict[str, Any]:
    """Arguments for ``OpenAI(...)``. The SDK must not retry on its own."""

    provider = _provider_name(settings)
    kwargs: dict[str, Any] = {
        "api_key": _api_key(settings, provider),
        "timeout": settings.llm_timeout_seconds,
        "max_retries": 0,
    }
    base_url = _base_url(settings, provider)
    if base_url:
        kwargs["base_url"] = base_url
    return kwargs


def _live_client(settings: Settings) -> Any:
    from openai import OpenAI

    return OpenAI(**client_kwargs(settings))


def _provider_name(settings: Settings) -> str:
    return settings.rag_llm_provider.strip().lower()


def _api_key(settings: Settings, provider: str) -> str | None:
    if provider == "openrouter":
        return settings.openrouter_api_key
    return settings.openai_api_key


def _base_url(settings: Settings, provider: str) -> str | None:
    configured = settings.rag_llm_base_url.strip()
    if configured:
        return configured
    if provider == "openrouter":
        return _DEFAULT_OPENROUTER_BASE_URL
    return None


def _missing_config_message(provider: str) -> str:
    if provider == "openrouter":
        return "Set OPENROUTER_API_KEY and RAG_LLM_MODEL before asking a question."
    return "Set OPENAI_API_KEY and RAG_LLM_MODEL before asking a question."


def _is_truncation(draft: DraftAnswer | KnowledgeError) -> bool:
    return isinstance(draft, KnowledgeError) and "truncated" in draft.message


def _draft_from_completion(completion: Any) -> DraftAnswer | KnowledgeError:
    choices = getattr(completion, "choices", None) or []
    if not choices:
        return KnowledgeError("invalid_model_output", "The assistant returned no answer.")
    choice = choices[0]
    finish = getattr(choice, "finish_reason", None)
    message = getattr(choice, "message", None)
    if message is not None and getattr(message, "refusal", None):
        return KnowledgeError("invalid_model_output", "The assistant refused the question.")
    content = getattr(message, "content", None) if message is not None else None
    parsed = _parse_draft(content) if isinstance(content, str) and content.strip() else None
    if parsed is not None and finish in _COMPLETE_FINISH | {"length"}:
        return parsed
    if finish == "length":
        return KnowledgeError("invalid_model_output", "The assistant answer was truncated.")
    if finish not in _COMPLETE_FINISH:
        return KnowledgeError("invalid_model_output", "The assistant could not finish an answer.")
    if parsed is None:
        return KnowledgeError("invalid_model_output", "The assistant returned an unusable answer.")
    return parsed


def _parse_draft(content: str) -> DraftAnswer | None:
    try:
        parsed = _DraftModel.model_validate(json.loads(content))
    except (json.JSONDecodeError, ValidationError, TypeError, ValueError):
        return None
    return DraftAnswer(
        sufficient=parsed.sufficient,
        answer=parsed.answer,
        used_evidence=tuple(parsed.used_evidence),
        inferences=tuple(parsed.inferences),
        conflicts=tuple(
            DraftConflict(summary=item.summary, evidence=tuple(item.evidence)) for item in parsed.conflicts
        ),
    )


def _retryable(exc: BaseException) -> bool:
    names = {item.__name__ for item in type(exc).mro()}
    if names & {"APITimeoutError", "APIConnectionError"}:
        return True
    status = getattr(exc, "status_code", None)
    return isinstance(status, int) and status in _RETRYABLE_STATUS


def _error_for_exception(exc: BaseException) -> KnowledgeError:
    names = {item.__name__ for item in type(exc).mro()}
    status = getattr(exc, "status_code", None)
    status = status if isinstance(status, int) else None
    logger.warning("assistant provider failed status=%s error=%s", status, type(exc).__name__)
    if "APITimeoutError" in names:
        return KnowledgeError("assistant_unavailable", "The assistant timed out.")
    if status in _AUTH_STATUS:
        return KnowledgeConfigError("assistant_unauthorized", "The assistant provider rejected the API key.")
    if status == 402:
        return KnowledgeConfigError(
            "assistant_insufficient_credits",
            "The assistant provider has insufficient credits.",
        )
    if status == 404:
        return KnowledgeError("assistant_unavailable", "The assistant model was not found.")
    if status == 429:
        return KnowledgeError("assistant_unavailable", "The assistant provider rate-limited the request.")
    if status in _RETRYABLE_STATUS or "APIConnectionError" in names:
        return KnowledgeError("assistant_unavailable", "The assistant is unavailable.")
    return KnowledgeError("invalid_model_output", "The assistant returned an unusable answer.")
