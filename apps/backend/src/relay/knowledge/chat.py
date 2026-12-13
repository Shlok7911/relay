"""Chat completion for a grounded answer.

The model returns structured JSON. Citation text still comes from the
retrieved chunks, not from the completion.
"""

import json
from collections.abc import Sequence
from typing import Any

from pydantic import BaseModel, ConfigDict, ValidationError

from relay.core.config import Settings
from relay.core.logging import get_logger
from relay.knowledge.errors import KnowledgeConfigError, KnowledgeError
from relay.knowledge.grounding import DraftAnswer, build_messages
from relay.knowledge.retrieve import RetrievedChunk

logger = get_logger(__name__)

_SCHEMA_NAME = "relay_grounded_answer"
_MAX_COMPLETION_TOKENS = 800
_RETRYABLE_STATUS = frozenset({408, 429, 500, 502, 503, 504})
_AUTH_STATUS = frozenset({401, 403})

_WIRE_SCHEMA: dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "required": ["sufficient", "answer", "used_evidence", "inferences"],
    "properties": {
        "sufficient": {"type": "boolean"},
        "answer": {"type": "string"},
        "used_evidence": {"type": "array", "items": {"type": "integer"}},
        "inferences": {"type": "array", "items": {"type": "string"}},
    },
}


class _DraftModel(BaseModel):
    model_config = ConfigDict(extra="forbid")

    sufficient: bool
    answer: str
    used_evidence: list[int]
    inferences: list[str]


class OpenAIAnswerGenerator:
    def __init__(self, settings: Settings, *, client: Any | None = None) -> None:
        self._settings = settings
        self._client = client
        self.model = settings.rag_llm_model.strip()

    def complete(self, question: str, evidence: Sequence[RetrievedChunk]) -> DraftAnswer:
        client = self._client if self._client is not None else _live_client(self._settings)
        body = {
            "model": self.model,
            "temperature": 0,
            "max_completion_tokens": _MAX_COMPLETION_TOKENS,
            "store": False,
            "messages": build_messages(question, evidence),
            "response_format": {
                "type": "json_schema",
                "json_schema": {"name": _SCHEMA_NAME, "strict": True, "schema": _WIRE_SCHEMA},
            },
        }
        attempts = max(0, self._settings.llm_max_retries) + 1
        last_error: KnowledgeError | None = None
        for attempt in range(1, attempts + 1):
            try:
                completion = client.chat.completions.create(**body)
            except Exception as exc:
                last_error = _error_for_exception(exc)
                if attempt >= attempts or not _retryable(exc):
                    raise last_error from exc
                continue
            draft = _draft_from_completion(completion)
            if isinstance(draft, KnowledgeError):
                raise draft
            return draft
        if last_error is None:
            raise KnowledgeError("assistant_unavailable", "The assistant is unavailable.")
        raise last_error


def build_answer_generator(settings: Settings, *, client: Any | None = None) -> OpenAIAnswerGenerator:
    if not settings.openai_api_key or not settings.rag_llm_model.strip():
        raise KnowledgeConfigError(
            "assistant_not_configured",
            "Set OPENAI_API_KEY and RAG_LLM_MODEL before asking a question.",
        )
    return OpenAIAnswerGenerator(settings, client=client)


def _live_client(settings: Settings) -> Any:
    from openai import OpenAI

    return OpenAI(
        api_key=settings.openai_api_key,
        timeout=settings.llm_timeout_seconds,
        max_retries=0,
    )


def _draft_from_completion(completion: Any) -> DraftAnswer | KnowledgeError:
    choices = getattr(completion, "choices", None) or []
    if not choices:
        return KnowledgeError("invalid_model_output", "The assistant returned no answer.")
    choice = choices[0]
    finish = getattr(choice, "finish_reason", None)
    if finish not in {None, "stop"}:
        return KnowledgeError("invalid_model_output", "The assistant could not finish an answer.")
    message = getattr(choice, "message", None)
    if message is not None and getattr(message, "refusal", None):
        return KnowledgeError("invalid_model_output", "The assistant refused the question.")
    content = getattr(message, "content", None) if message is not None else None
    if not isinstance(content, str) or not content.strip():
        return KnowledgeError("invalid_model_output", "The assistant returned no answer.")
    try:
        parsed = _DraftModel.model_validate(json.loads(content))
    except (json.JSONDecodeError, ValidationError, TypeError, ValueError):
        return KnowledgeError("invalid_model_output", "The assistant returned an unusable answer.")
    return DraftAnswer(
        sufficient=parsed.sufficient,
        answer=parsed.answer,
        used_evidence=tuple(parsed.used_evidence),
        inferences=tuple(parsed.inferences),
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
    if status in _RETRYABLE_STATUS or "APIConnectionError" in names:
        return KnowledgeError("assistant_unavailable", "The assistant is unavailable.")
    return KnowledgeError("invalid_model_output", "The assistant returned an unusable answer.")
