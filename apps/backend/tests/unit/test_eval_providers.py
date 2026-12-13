"""Live-provider resolution never pretends a hash run is a production embedding run."""

from relay.core.config import Settings
from relay.knowledge.eval.hashing import HashEmbedder
from relay.knowledge.eval.providers import resolve_eval_embedder, resolve_eval_generator
from relay.knowledge.eval.runner import embedding_contract_error
from relay.knowledge.eval.summary import render_summary


def test_openrouter_key_is_enough_for_live_embeddings_without_openai():
    settings = Settings(
        _env_file=None,
        openai_api_key=None,
        openrouter_api_key="sk-or-test",
        embedding_provider="openrouter",
        embedding_model="openai/text-embedding-3-small",
    )

    live_auto, auto_info = resolve_eval_embedder(settings, requested="auto")
    live_or, or_info = resolve_eval_embedder(settings, requested="openrouter")
    blocked_openai, openai_info = resolve_eval_embedder(settings, requested="openai")
    hashed, hashed_info = resolve_eval_embedder(settings, requested="hash")

    assert live_auto is not None
    assert live_auto.provider == "openrouter"
    assert auto_info["status"] == "live"
    assert auto_info["route"] == "openrouter"
    assert "sk-or-test" not in str(auto_info)
    assert live_or is not None
    assert or_info["status"] == "live"
    assert blocked_openai is None
    assert openai_info["status"] == "blocked"
    assert openai_info["route"] == "openai"
    assert "OPENAI_API_KEY" in str(openai_info["reason"])
    assert isinstance(hashed, HashEmbedder)
    assert hashed_info["status"] == "fallback"


def test_missing_openrouter_key_blocks_live_auto_and_does_not_fall_back_to_hash():
    settings = Settings(
        _env_file=None,
        openai_api_key=None,
        openrouter_api_key=None,
        embedding_provider="openrouter",
        embedding_model="openai/text-embedding-3-small",
    )

    blocked_auto, auto_info = resolve_eval_embedder(settings, requested="auto")
    blocked_or, or_info = resolve_eval_embedder(settings, requested="openrouter")

    assert blocked_auto is None
    assert auto_info["status"] == "blocked"
    assert "OPENROUTER_API_KEY" in str(auto_info["reason"])
    assert blocked_or is None
    assert or_info["status"] == "blocked"


def test_configured_openai_embedder_is_labeled_live_without_calling_the_network():
    settings = Settings(
        _env_file=None,
        openai_api_key="sk-test",
        embedding_provider="openai",
        embedding_model="text-embedding-3-small",
    )

    embedder, info = resolve_eval_embedder(settings, requested="openai")

    assert embedder is not None
    assert embedder.provider == "openai"
    assert info["status"] == "live"
    assert info["route"] == "openai"
    assert "sk-test" not in str(info)


def test_missing_llm_is_blocked_and_not_labeled_live():
    settings = Settings(_env_file=None, openai_api_key=None, openrouter_api_key=None, rag_llm_provider="openrouter")

    generator, info = resolve_eval_generator(settings, requested="auto")
    skipped, skipped_info = resolve_eval_generator(settings, requested="none")

    assert generator is None
    assert info["status"] == "blocked"
    assert skipped is None
    assert skipped_info["status"] == "skipped"


def test_mixed_hash_and_live_labels_are_rejected():
    assert embedding_contract_error([("openrouter", "openai/text-embedding-3-small")], "openrouter", "openai/text-embedding-3-small") is None
    assert embedding_contract_error([("hash", "relay-eval-hash-v1")], "hash", "relay-eval-hash-v1") is None
    message = embedding_contract_error(
        [("hash", "relay-eval-hash-v1")],
        "openrouter",
        "openai/text-embedding-3-small",
    )
    assert message is not None
    assert "Hash and live" in message
    mixed_providers = embedding_contract_error(
        [("openai", "text-embedding-3-small")],
        "openrouter",
        "openai/text-embedding-3-small",
    )
    assert mixed_providers is not None
    assert embedding_contract_error([(None, None)], "openrouter", "openai/text-embedding-3-small") is None


def test_summary_does_not_call_a_hash_run_live():
    text = render_summary(
        {
            "kind": "deterministic",
            "stage": "retrieval",
            "dataset": "relay-r2-synthetic-v1.1",
            "case_count": 2,
            "embedder": {"status": "fallback", "provider": "hash", "model": "relay-eval-hash-v1"},
            "llm": {"status": "skipped", "provider": None, "model": None},
            "modes": {},
        }
    )

    assert "Kind: deterministic" in text
    assert "[fallback]" in text
    assert "[live]" not in text


def test_blocked_summary_is_not_labeled_live():
    text = render_summary(
        {
            "kind": "blocked",
            "stage": "retrieval",
            "dataset": "relay-r2-synthetic-v1.1",
            "case_count": 0,
            "embedder": {
                "status": "blocked",
                "provider": "openrouter",
                "model": "openai/text-embedding-3-small",
                "reason": "The embedding provider has insufficient credits.",
            },
            "llm": {"status": "skipped", "provider": None, "model": None},
            "modes": {},
        }
    )

    assert "Kind: blocked" in text
    assert "[blocked]" in text
    assert "[live]" not in text


def test_local_embedder_does_not_need_a_key_or_fall_back_to_hash():
    settings = Settings(
        _env_file=None,
        openai_api_key=None,
        openrouter_api_key=None,
        embedding_provider="local",
        embedding_model="BAAI/bge-small-en-v1.5",
        embedding_dimensions=384,
        embedding_version="1",
    )

    embedder, info = resolve_eval_embedder(settings, requested="auto")
    explicit, explicit_info = resolve_eval_embedder(settings, requested="local")

    assert embedder is not None
    assert embedder.provider == "local"
    assert embedder.model == "BAAI/bge-small-en-v1.5"
    assert embedder.dimensions == 384
    assert info["status"] == "local"
    assert info["dimensions"] == 384
    assert info["version"] == "1"
    assert explicit is not None
    assert explicit_info["model"] == "BAAI/bge-small-en-v1.5"
    assert "hash" not in str(info["provider"])


def test_a_blank_embedding_model_blocks_local_evaluation():
    settings = Settings(
        _env_file=None,
        embedding_provider="local",
        embedding_model=" ",
        embedding_dimensions=384,
    )

    embedder, info = resolve_eval_embedder(settings, requested="local")

    assert embedder is None
    assert info["status"] == "blocked"
    assert "RAG_EMBEDDING_MODEL" in str(info["reason"])


def test_embedding_spaces_with_different_widths_or_versions_are_rejected():
    assert (
        embedding_contract_error(
            [("local", "BAAI/bge-small-en-v1.5", 384, "1")],
            "local",
            "BAAI/bge-small-en-v1.5",
            dimensions=384,
            version="1",
        )
        is None
    )
    mixed = embedding_contract_error(
        [
            ("local", "BAAI/bge-small-en-v1.5", 384, "1"),
            ("openrouter", "openai/text-embedding-3-small", 1536, "legacy"),
        ],
        "local",
        "BAAI/bge-small-en-v1.5",
        dimensions=384,
        version="1",
    )
    changed_version = embedding_contract_error(
        [("local", "BAAI/bge-small-en-v1.5", 384, "legacy")],
        "local",
        "BAAI/bge-small-en-v1.5",
        dimensions=384,
        version="2",
    )

    assert mixed is not None
    assert "Hash and live" in mixed
    assert changed_version is not None


def test_summary_records_the_embedding_and_llm_models():
    text = render_summary(
        {
            "kind": "local-embeddings",
            "stage": "full",
            "dataset": "relay-r2-synthetic-v1.1",
            "case_count": 55,
            "embedder": {
                "status": "local",
                "provider": "local",
                "model": "BAAI/bge-small-en-v1.5",
                "dimensions": 384,
                "version": "1",
            },
            "llm": {"status": "live", "provider": "openrouter", "model": "configured/answer-model"},
            "modes": {},
        }
    )

    assert "local/BAAI/bge-small-en-v1.5 dims=384 version=1 [local]" in text
    assert "openrouter/configured/answer-model [live]" in text
    assert "openrouter/free" not in text
