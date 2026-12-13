"""Resolve live or fallback providers for evaluation only.

Embeddings and the answer LLM are configured independently. Retrieval
evaluation uses the configured embedding provider. Hash embeddings are
opt-in for deterministic tests. This module never returns API keys.
"""

from relay.core.config import Settings
from relay.knowledge.chat import build_answer_generator
from relay.knowledge.embeddings import EmbeddingProvider, build_embedding_provider
from relay.knowledge.errors import KnowledgeConfigError, KnowledgeError
from relay.knowledge.eval.hashing import HashEmbedder
from relay.knowledge.grounding import AnswerGenerator


def resolve_eval_embedder(
    settings: Settings,
    *,
    requested: str = "auto",
) -> tuple[EmbeddingProvider | None, dict[str, object]]:
    if requested not in {"auto", "openai", "openrouter", "local", "hash"}:
        raise ValueError("Embedder must be auto, openai, openrouter, local, or hash.")
    if requested == "hash":
        embedder = HashEmbedder()
        return embedder, _embedder_info(embedder, status="fallback", reason="hash embedder requested")
    route = settings.embedding_provider.strip().lower() if requested == "auto" else requested
    if route not in {"openai", "openrouter", "local"}:
        return None, {
            "status": "blocked",
            "provider": route,
            "model": settings.embedding_model,
            "dimensions": settings.embedding_dimensions,
            "version": settings.embedding_version,
            "route": route,
            "reason": "The configured embedding provider is not supported.",
        }
    return _live_embedder(settings, route=route)


def resolve_eval_generator(
    settings: Settings,
    *,
    requested: str = "auto",
) -> tuple[AnswerGenerator | None, dict[str, object]]:
    if requested not in {"auto", "openrouter", "openai", "none"}:
        raise ValueError("LLM must be auto, openrouter, openai, or none.")
    if requested == "none":
        return None, {
            "status": "skipped",
            "provider": None,
            "model": None,
            "reason": "answer generation was not requested",
        }
    try:
        generator = build_answer_generator(settings)
    except KnowledgeConfigError as exc:
        return None, {
            "status": "blocked",
            "provider": settings.rag_llm_provider,
            "model": settings.rag_llm_model,
            "reason": exc.message,
        }
    return generator, {
        "status": "live",
        "provider": generator.provider,
        "model": generator.model,
        "reason": None,
    }


def _live_embedder(settings: Settings, *, route: str) -> tuple[EmbeddingProvider | None, dict[str, object]]:
    probe = settings.model_copy(update={"embedding_provider": route})
    if route == "local":
        return _build_embedder(probe, route=route, status="local")
    if route == "openrouter" and not probe.openrouter_api_key:
        return None, {
            "status": "blocked",
            "provider": "openrouter",
            "model": probe.embedding_model,
            "route": "openrouter",
            "reason": (
                "OPENROUTER_API_KEY is not set. Live retrieval evaluation requires "
                "OpenRouter embeddings and does not use OPENAI_API_KEY."
            ),
        }
    if route == "openai" and not probe.openai_api_key:
        return None, {
            "status": "blocked",
            "provider": "openai",
            "model": probe.embedding_model,
            "route": "openai",
            "reason": (
                "OPENAI_API_KEY is not set. Direct OpenAI embeddings were requested "
                "and cannot use the OpenRouter key."
            ),
        }
    return _build_embedder(probe, route=route, status="live")


def _build_embedder(
    settings: Settings,
    *,
    route: str,
    status: str,
) -> tuple[EmbeddingProvider | None, dict[str, object]]:
    try:
        embedder = build_embedding_provider(settings)
    except (KnowledgeConfigError, KnowledgeError) as exc:
        return None, {
            "status": "blocked",
            "provider": route,
            "model": settings.embedding_model,
            "dimensions": settings.embedding_dimensions,
            "version": settings.embedding_version,
            "route": route,
            "reason": exc.message,
        }
    return embedder, _embedder_info(embedder, status=status, route=route)


def _embedder_info(
    embedder: EmbeddingProvider,
    *,
    status: str,
    reason: str | None = None,
    route: str | None = None,
) -> dict[str, object]:
    info: dict[str, object] = {
        "status": status,
        "provider": embedder.provider,
        "model": embedder.model,
        "dimensions": embedder.dimensions,
        "version": getattr(embedder, "version", None),
        "reason": reason,
    }
    if route is not None:
        info["route"] = route
    return info
