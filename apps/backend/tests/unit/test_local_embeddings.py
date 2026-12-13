"""Local embedding provider selection without loading a model."""

import pytest

from relay.core.config import Settings
from relay.knowledge.embeddings import LocalEmbeddingProvider, build_embedding_provider
from relay.knowledge.errors import KnowledgeConfigError
from relay.knowledge.spaces import EmbeddingSpace, merge_embedding_metadata, spaces_conflict


def _settings(**overrides) -> Settings:
    base = {
        "_env_file": None,
        "openai_api_key": None,
        "openrouter_api_key": None,
        "embedding_provider": "local",
        "embedding_model": "BAAI/bge-small-en-v1.5",
        "embedding_dimensions": 384,
        "embedding_version": "1",
    }
    base.update(overrides)
    return Settings(**base)


def _encoder(texts, *, query: bool):
    width = 384
    return [[(1.0 if query else 0.5)] * width for _ in texts]


def test_local_provider_embeds_one_text_and_a_batch_at_the_configured_width():
    provider = build_embedding_provider(_settings(), encoder=_encoder)

    assert isinstance(provider, LocalEmbeddingProvider)
    assert provider.provider == "local"
    assert provider.model == "BAAI/bge-small-en-v1.5"
    assert provider.dimensions == 384
    assert provider.version == "1"
    query = provider.embed_query("When are expenses due?")
    batch = provider.embed_documents(["one", "two"])

    assert len(query) == 384
    assert query[0] == 1.0
    assert [item[0] for item in batch] == [0.5, 0.5]
    assert provider.embed_documents([]) == []


def test_local_provider_rejects_a_vector_of_the_wrong_width():
    def short(_texts, *, query: bool):
        return [[0.0, 1.0]]

    provider = build_embedding_provider(_settings(), encoder=short)

    with pytest.raises(KnowledgeConfigError) as exc:
        provider.embed_documents(["policy"])

    assert exc.value.code == "embedding_dimension_mismatch"


def test_a_missing_model_or_version_is_a_configuration_error():
    with pytest.raises(KnowledgeConfigError) as missing_model:
        build_embedding_provider(_settings(embedding_model=" "))
    with pytest.raises(KnowledgeConfigError) as missing_version:
        build_embedding_provider(_settings(embedding_version=" "))

    assert missing_model.value.code == "embedding_not_configured"
    assert "RAG_EMBEDDING_MODEL" in missing_model.value.message
    assert missing_version.value.code == "embedding_not_configured"
    assert "RAG_EMBEDDING_VERSION" in missing_version.value.message


def test_an_unregistered_width_is_rejected_before_a_provider_call():
    with pytest.raises(KnowledgeConfigError) as exc:
        build_embedding_provider(_settings(embedding_dimensions=768))

    assert exc.value.code == "embedding_dimension_mismatch"
    assert "768" in exc.value.message


def test_llm_and_embedding_providers_are_selected_independently():
    settings = _settings(
        embedding_provider="openrouter",
        embedding_model="openai/text-embedding-3-small",
        embedding_dimensions=1536,
        openrouter_api_key="sk-or-test",
        rag_llm_provider="openrouter",
        rag_llm_model="configured/answer-model",
    )

    provider = build_embedding_provider(settings, client=object())

    assert provider.provider == "openrouter"
    assert provider.model == "openai/text-embedding-3-small"
    assert provider.dimensions == 1536
    assert settings.rag_llm_model == "configured/answer-model"


def test_same_width_and_a_different_model_conflict():
    stored = [EmbeddingSpace("local", "BAAI/bge-small-en-v1.5", 384, "1")]
    other = EmbeddingSpace("local", "BAAI/bge-base-en-v1.5", 384, "1")
    paid = EmbeddingSpace("openrouter", "openai/text-embedding-3-small", 1536, "1")

    assert spaces_conflict(stored, stored[0]) is None
    assert spaces_conflict(stored, paid) is None
    conflict = spaces_conflict(stored, other)

    assert conflict is not None
    assert "does not make the stored vectors compatible" in conflict


def test_reembedding_metadata_keeps_document_fields():
    merged = merge_embedding_metadata(
        {
            "filename": "hr-policy.txt",
            "page": 2,
            "section": "Expenses",
            "version": "2024.1",
            "effective_date": "2024-01-01",
            "embedding_provider": "openrouter",
            "embedding_model": "openai/text-embedding-3-small",
            "embedding_dimensions": 1536,
            "embedding_version": "legacy",
            "embedding_spaces": [
                {
                    "provider": "openrouter",
                    "model": "openai/text-embedding-3-small",
                    "dimensions": 1536,
                    "version": "legacy",
                }
            ],
        },
        EmbeddingSpace("local", "BAAI/bge-small-en-v1.5", 384, "1"),
    )

    assert merged["filename"] == "hr-policy.txt"
    assert merged["page"] == 2
    assert merged["section"] == "Expenses"
    assert merged["version"] == "2024.1"
    assert merged["effective_date"] == "2024-01-01"
    assert merged["embedding_model"] == "BAAI/bge-small-en-v1.5"
    assert merged["embedding_dimensions"] == 384
    assert {item["dimensions"] for item in merged["embedding_spaces"]} == {384, 1536}
