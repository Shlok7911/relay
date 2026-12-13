"""Embedding providers.

OpenAI is the first implementation. Callers depend on the protocol, and a
missing key is a configuration error rather than a stand-in vector.
"""

from collections.abc import Sequence
from typing import Any, Protocol

from relay.core.config import Settings
from relay.core.logging import get_logger
from relay.knowledge.errors import KnowledgeConfigError, KnowledgeError
from relay.models.knowledge import EMBEDDING_DIMENSIONS

logger = get_logger(__name__)

_BATCH = 64
_RETRYABLE_STATUS = frozenset({408, 429, 500, 502, 503, 504})
_AUTH_STATUS = frozenset({401, 403})


class EmbeddingProvider(Protocol):
    provider: str
    model: str
    dimensions: int

    def embed_documents(self, texts: Sequence[str]) -> list[list[float]]:
        """Return one vector per text, in the same order."""

    def embed_query(self, text: str) -> list[float]:
        """Return the vector for a question."""


class OpenAIEmbeddingProvider:
    provider = "openai"

    def __init__(self, settings: Settings, *, client: Any | None = None) -> None:
        self.model = settings.embedding_model.strip()
        self.dimensions = settings.embedding_dimensions
        self._settings = settings
        self._client = client

    def embed_documents(self, texts: Sequence[str]) -> list[list[float]]:
        if not texts:
            return []
        client = self._client if self._client is not None else _live_client(self._settings)
        vectors: list[list[float]] = []
        for start in range(0, len(texts), _BATCH):
            vectors.extend(self._embed_batch(client, list(texts[start : start + _BATCH])))
        return vectors

    def embed_query(self, text: str) -> list[float]:
        return self.embed_documents([text])[0]

    def _embed_batch(self, client: Any, texts: list[str]) -> list[list[float]]:
        body: dict[str, Any] = {"model": self.model, "input": texts}
        if self.model.startswith("text-embedding-3"):
            body["dimensions"] = self.dimensions
        try:
            response = client.embeddings.create(**body)
        except Exception as exc:
            raise _error_for_exception(exc) from exc
        rows = list(getattr(response, "data", None) or [])
        if len(rows) != len(texts):
            raise KnowledgeError("embedding_unavailable", "The embedding provider returned an incomplete response.")
        ordered = sorted(rows, key=lambda item: getattr(item, "index", 0))
        vectors: list[list[float]] = []
        for item in ordered:
            raw = getattr(item, "embedding", None)
            if not isinstance(raw, list):
                raise KnowledgeError("embedding_unavailable", "The embedding provider returned an unusable vector.")
            vector = require_dimensions([float(value) for value in raw])
            vectors.append(vector)
        return vectors


def build_embedding_provider(settings: Settings, *, client: Any | None = None) -> OpenAIEmbeddingProvider:
    if settings.embedding_provider.strip().lower() != "openai":
        raise KnowledgeConfigError(
            "embedding_provider_unsupported",
            "The configured embedding provider is not supported.",
        )
    if settings.embedding_dimensions != EMBEDDING_DIMENSIONS:
        raise KnowledgeConfigError(
            "embedding_dimension_mismatch",
            f"EMBEDDING_DIMENSIONS is {settings.embedding_dimensions}, but the vector column stores {EMBEDDING_DIMENSIONS} values.",
        )
    if not settings.openai_api_key or not settings.embedding_model.strip():
        raise KnowledgeConfigError(
            "embedding_not_configured",
            "Set OPENAI_API_KEY and EMBEDDING_MODEL before using the knowledge assistant.",
        )
    return OpenAIEmbeddingProvider(settings, client=client)


def require_dimensions(vector: Sequence[float]) -> list[float]:
    if len(vector) != EMBEDDING_DIMENSIONS:
        raise KnowledgeConfigError(
            "embedding_dimension_mismatch",
            f"The embedding provider returned {len(vector)} dimensions, but the vector column stores {EMBEDDING_DIMENSIONS}.",
        )
    return [float(item) for item in vector]


def _live_client(settings: Settings) -> Any:
    from openai import OpenAI

    return OpenAI(
        api_key=settings.openai_api_key,
        timeout=settings.llm_timeout_seconds,
        max_retries=0,
    )


def _error_for_exception(exc: BaseException) -> KnowledgeError:
    names = {item.__name__ for item in type(exc).mro()}
    status = getattr(exc, "status_code", None)
    status = status if isinstance(status, int) else None
    logger.warning("embedding provider failed status=%s error=%s", status, type(exc).__name__)
    if "APITimeoutError" in names:
        return KnowledgeError("embedding_unavailable", "The embedding provider timed out.")
    if status in _AUTH_STATUS:
        return KnowledgeConfigError("embedding_unauthorized", "The embedding provider rejected the API key.")
    if status in _RETRYABLE_STATUS or "APIConnectionError" in names:
        return KnowledgeError("embedding_unavailable", "The embedding provider is unavailable.")
    return KnowledgeError("embedding_unavailable", "The embedding provider could not embed this document.")
