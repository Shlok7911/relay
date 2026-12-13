from relay.core.config import Settings


def test_settings_do_not_require_an_api_key_or_database(monkeypatch):
    for name in (
        "OPENAI_API_KEY",
        "OPENROUTER_API_KEY",
        "RAG_EMBEDDING_PROVIDER",
        "RAG_EMBEDDING_MODEL",
        "RAG_EMBEDDING_DIMENSIONS",
        "RAG_EMBEDDING_VERSION",
        "RAG_LLM_PROVIDER",
        "RAG_LLM_MODEL",
        "RAG_LLM_BASE_URL",
        "DATABASE_URL",
        "AUTH_MODE",
        "UPLOAD_MAX_BYTES",
        "TEMP_DIR",
    ):
        monkeypatch.delenv(name, raising=False)

    settings = Settings(_env_file=None)

    assert settings.openai_api_key is None
    assert settings.openrouter_api_key is None
    assert settings.embedding_provider == "openai"
    assert settings.embedding_model == "text-embedding-3-small"
    assert settings.embedding_dimensions == 1536
    assert settings.embedding_version == "1"
    assert settings.rag_llm_provider == "openai"
    assert settings.rag_llm_model == "gpt-4o-mini"
    assert settings.rag_llm_base_url == ""
    assert settings.auth_mode == "dev_header"
    assert settings.rag_debug_retrieval is False
    assert settings.rag_retrieval_mode == "vector"
    assert settings.rag_rerank is False
    assert settings.database_url == "postgresql+psycopg://relay:relay@localhost:5434/relay"
    assert settings.upload_max_bytes == 25 * 1024 * 1024
