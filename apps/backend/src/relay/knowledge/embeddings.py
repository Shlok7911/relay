"""Embedding providers.

OpenRouter and OpenAI both speak the OpenAI Embeddings API. The local
provider runs FastEmbed in-process and does not call an embedding API.
Callers depend on the protocol. A missing key, a credit error, or a vector
of the wrong width is a configuration failure, not a hash vector.
"""

import time
from collections.abc import Callable, Sequence
from typing import Any, Protocol

from relay.core.config import Settings
from relay.core.llm_pace import before_model_request, retry_delay_seconds
from relay.core.logging import get_logger
from relay.knowledge.errors import KnowledgeConfigError, KnowledgeError
from relay.models.knowledge import EMBEDDING_DIMENSIONS, SUPPORTED_EMBEDDING_DIMENSIONS

logger = get_logger(__name__)

_BATCH = 64
_RETRYABLE_STATUS = frozenset({408, 429, 500, 502, 503, 504})
_AUTH_STATUS = frozenset({401, 403})
_DEFAULT_OPENROUTER_BASE_URL = "https://openrouter.ai/api/v1"
_REMOTE_PROVIDERS = frozenset({"openai", "openrouter"})
_SUPPORTED_PROVIDERS = _REMOTE_PROVIDERS | {"local"}
_LOCAL_MODELS: dict[str, Any] = {}

Encoder = Callable[..., list[list[float]]]


class EmbeddingProvider(Protocol):
    provider: str
    model: str
    dimensions: int
    version: str

    def embed_documents(self, texts: Sequence[str]) -> list[list[float]]:
        """Return one vector per text, in the same order."""

    def embed_query(self, text: str) -> list[float]:
        """Return the vector for a question."""


class OpenAIEmbeddingProvider:
    """OpenAI-compatible embeddings adapter. Provider is openai or openrouter."""

    def __init__(self, settings: Settings, *, client: Any | None = None) -> None:
        self.provider = _provider_name(settings)
        self.model = settings.embedding_model.strip()
        self.dimensions = settings.embedding_dimensions
        self.version = _version(settings)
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
        body = embedding_request(self._settings, texts)
        attempts = max(0, self._settings.llm_max_retries) + 1
        last_error: KnowledgeError | None = None
        response = None
        started = time.monotonic()
        for attempt in range(1, attempts + 1):
            before_model_request(self._settings)
            try:
                response = client.embeddings.create(**body)
                break
            except Exception as exc:
                last_error = _error_for_exception(exc)
                if attempt >= attempts or not _retryable(exc):
                    raise last_error from exc
                delay = retry_delay_seconds(self._settings, exc, attempt, started)
                if delay is None:
                    raise last_error from exc
                if delay > 0:
                    time.sleep(delay)
        if response is None:
            raise last_error or KnowledgeError("embedding_unavailable", "The embedding provider is unavailable.")
        return _vectors_from_response(response, expected=len(texts), dimensions=self.dimensions)


class LocalEmbeddingProvider:
    """In-process embeddings. The model id comes from configuration."""

    def __init__(self, settings: Settings, *, encoder: Encoder | None = None) -> None:
        self.provider = "local"
        self.model = settings.embedding_model.strip()
        self.dimensions = settings.embedding_dimensions
        self.version = _version(settings)
        self._encoder = encoder

    def embed_documents(self, texts: Sequence[str]) -> list[list[float]]:
        return self._embed(texts, query=False)

    def embed_query(self, text: str) -> list[float]:
        return self._embed([text], query=True)[0]

    def _embed(self, texts: Sequence[str], *, query: bool) -> list[list[float]]:
        if not texts:
            return []
        vectors: list[list[float]] = []
        for start in range(0, len(texts), _BATCH):
            batch = list(texts[start : start + _BATCH])
            produced = self._encode(batch, query=query)
            if len(produced) != len(batch):
                raise KnowledgeError(
                    "embedding_unavailable",
                    "The embedding provider returned an incomplete response.",
                )
            vectors.extend(require_dimensions(vector, self.dimensions) for vector in produced)
        return vectors

    def _encode(self, texts: list[str], *, query: bool) -> list[list[float]]:
        if self._encoder is not None:
            return self._encoder(texts, query=query)
        return _fastembed_vectors(self.model, texts, query=query)


def build_embedding_provider(
    settings: Settings,
    *,
    client: Any | None = None,
    encoder: Encoder | None = None,
) -> EmbeddingProvider:
    provider = _provider_name(settings)
    if provider not in _SUPPORTED_PROVIDERS:
        raise KnowledgeConfigError(
            "embedding_provider_unsupported",
            "The configured embedding provider is not supported.",
        )
    if not settings.embedding_model.strip():
        raise KnowledgeConfigError(
            "embedding_not_configured",
            _missing_config_message(provider),
        )
    if not _version_text(settings):
        raise KnowledgeConfigError(
            "embedding_not_configured",
            "Set RAG_EMBEDDING_VERSION before using the knowledge assistant.",
        )
    if settings.embedding_dimensions not in SUPPORTED_EMBEDDING_DIMENSIONS:
        widths = " and ".join(str(item) for item in sorted(SUPPORTED_EMBEDDING_DIMENSIONS))
        raise KnowledgeConfigError(
            "embedding_dimension_mismatch",
            f"RAG_EMBEDDING_DIMENSIONS is {settings.embedding_dimensions}, "
            f"but registered embedding spaces store {widths} values. "
            "A different width needs its own vector column and a re-embedding migration.",
        )
    if provider == "local":
        return LocalEmbeddingProvider(settings, encoder=encoder)
    if not _api_key(settings, provider):
        raise KnowledgeConfigError(
            "embedding_not_configured",
            _missing_config_message(provider),
        )
    return OpenAIEmbeddingProvider(settings, client=client)


def embedding_request(settings: Settings, texts: Sequence[str]) -> dict[str, Any]:
    """OpenAI-compatible embeddings.create kwargs. Never includes API keys."""

    body: dict[str, Any] = {"model": settings.embedding_model.strip(), "input": list(texts)}
    if "text-embedding-3" in settings.embedding_model:
        body["dimensions"] = settings.embedding_dimensions
    return body


def embedding_client_kwargs(settings: Settings) -> dict[str, Any]:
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


def require_dimensions(vector: Sequence[float], expected: int = EMBEDDING_DIMENSIONS) -> list[float]:
    if len(vector) != expected:
        raise KnowledgeConfigError(
            "embedding_dimension_mismatch",
            f"The embedding provider returned {len(vector)} dimensions, but this embedding space stores {expected}.",
        )
    return [float(item) for item in vector]


def _vectors_from_response(response: Any, *, expected: int, dimensions: int) -> list[list[float]]:
    rows = list(getattr(response, "data", None) or [])
    if len(rows) != expected:
        raise KnowledgeError("embedding_unavailable", "The embedding provider returned an incomplete response.")
    ordered = sorted(rows, key=lambda item: getattr(item, "index", 0))
    vectors: list[list[float]] = []
    for item in ordered:
        raw = getattr(item, "embedding", None)
        if not isinstance(raw, list):
            raise KnowledgeError("embedding_unavailable", "The embedding provider returned an unusable vector.")
        vectors.append(require_dimensions([float(value) for value in raw], dimensions))
    return vectors


def _fastembed_vectors(model_name: str, texts: list[str], *, query: bool) -> list[list[float]]:
    try:
        model = _fastembed_model(model_name)
    except ImportError as exc:
        raise KnowledgeConfigError(
            "embedding_not_configured",
            "Install the local embedding extra before using RAG_EMBEDDING_PROVIDER=local.",
        ) from exc
    except Exception as exc:
        logger.warning("local embedding model failed to load error=%s", type(exc).__name__)
        raise KnowledgeError("embedding_unavailable", "The local embedding model could not be loaded.") from exc
    try:
        produced = model.query_embed(texts) if query else model.embed(texts)
        return [[float(value) for value in vector] for vector in produced]
    except Exception as exc:
        logger.warning("local embedding failed error=%s", type(exc).__name__)
        raise KnowledgeError("embedding_unavailable", "The local embedding model could not embed this text.") from exc


def _fastembed_model(model_name: str) -> Any:
    cached = _LOCAL_MODELS.get(model_name)
    if cached is not None:
        return cached
    from fastembed import TextEmbedding

    model = TextEmbedding(model_name=model_name)
    _LOCAL_MODELS[model_name] = model
    return model


def _live_client(settings: Settings) -> Any:
    from openai import OpenAI

    return OpenAI(**embedding_client_kwargs(settings))


def _provider_name(settings: Settings) -> str:
    return settings.embedding_provider.strip().lower()


def _version_text(settings: Settings) -> str:
    return settings.embedding_version.strip()


def _version(settings: Settings) -> str:
    version = _version_text(settings)
    if not version:
        raise KnowledgeConfigError(
            "embedding_not_configured",
            "Set RAG_EMBEDDING_VERSION before using the knowledge assistant.",
        )
    return version


def _api_key(settings: Settings, provider: str) -> str | None:
    if provider == "openrouter":
        return settings.openrouter_api_key
    return settings.openai_api_key


def _base_url(settings: Settings, provider: str) -> str | None:
    if provider != "openrouter":
        return None
    configured = settings.rag_llm_base_url.strip()
    return configured or _DEFAULT_OPENROUTER_BASE_URL


def _missing_config_message(provider: str) -> str:
    if provider == "local":
        return "Set RAG_EMBEDDING_MODEL and RAG_EMBEDDING_VERSION before using the knowledge assistant."
    if provider == "openrouter":
        return "Set OPENROUTER_API_KEY and RAG_EMBEDDING_MODEL before using the knowledge assistant."
    return "Set OPENAI_API_KEY and EMBEDDING_MODEL before using the knowledge assistant."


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
    logger.warning("embedding provider failed status=%s error=%s", status, type(exc).__name__)
    if "APITimeoutError" in names:
        return KnowledgeError("embedding_unavailable", "The embedding provider timed out.")
    if status in _AUTH_STATUS:
        return KnowledgeConfigError("embedding_unauthorized", "The embedding provider rejected the API key.")
    if status == 402:
        return KnowledgeConfigError(
            "embedding_insufficient_credits",
            "The embedding provider has insufficient credits.",
        )
    if status == 404:
        return KnowledgeError("embedding_unavailable", "The embedding model was not found.")
    if status == 429:
        return KnowledgeError("embedding_unavailable", "The embedding provider rate-limited the request.")
    if status in _RETRYABLE_STATUS or "APIConnectionError" in names:
        return KnowledgeError("embedding_unavailable", "The embedding provider is unavailable.")
    return KnowledgeError("embedding_unavailable", "The embedding provider could not embed this document.")
