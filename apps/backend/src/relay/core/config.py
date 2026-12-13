"""Process settings.

Workspace authorisation does not live here. A later identity adapter will
derive the caller's workspace from membership. Until then, only the workspace
context dependency may read a development workspace header.
"""

from functools import lru_cache
from typing import Literal

from pydantic import AliasChoices, Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        populate_by_name=True,
    )

    database_url: str = "postgresql+psycopg://relay:relay@localhost:5434/relay"
    openai_api_key: str | None = None
    openrouter_api_key: str | None = None
    llm_mapping_enabled: bool = False
    llm_model: str = ""
    llm_timeout_seconds: float = 20
    llm_max_retries: int = 2
    llm_include_samples: bool = False
    llm_prompt_version: str = "m8.1"
    embedding_provider: str = Field(
        default="openai",
        validation_alias=AliasChoices("RAG_EMBEDDING_PROVIDER", "EMBEDDING_PROVIDER"),
    )
    embedding_model: str = Field(
        default="text-embedding-3-small",
        validation_alias=AliasChoices("RAG_EMBEDDING_MODEL", "EMBEDDING_MODEL"),
    )
    embedding_dimensions: int = Field(
        default=1536,
        validation_alias=AliasChoices("RAG_EMBEDDING_DIMENSIONS", "EMBEDDING_DIMENSIONS"),
    )
    embedding_version: str = Field(
        default="1",
        validation_alias=AliasChoices("RAG_EMBEDDING_VERSION", "EMBEDDING_VERSION"),
    )
    rag_llm_provider: Literal["openai", "openrouter"] = "openai"
    rag_llm_model: str = "gpt-4o-mini"
    rag_llm_base_url: str = ""
    rag_top_k: int = Field(default=5, ge=1, le=20)
    rag_min_similarity: float = Field(default=0.25, ge=0, le=1)
    rag_chunk_size: int = Field(default=800, ge=1, le=8000)
    rag_chunk_overlap: int = Field(default=120, ge=0, le=2000)
    # Operator settings. The assistant request body cannot change these.
    rag_retrieval_mode: Literal["vector", "hybrid"] = "vector"
    rag_rerank: bool = False
    rag_candidate_pool: int = Field(default=20, ge=1, le=50)
    rag_rrf_k: int = Field(default=60, ge=1, le=200)
    rag_hybrid_vector_weight: float = Field(default=1.0, ge=0, le=10)
    rag_hybrid_lexical_weight: float = Field(default=1.0, ge=0, le=10)
    rag_debug_retrieval: bool = False
    auth_mode: Literal["dev_header", "identity"] = "dev_header"
    upload_max_bytes: int = 25 * 1024 * 1024
    temp_dir: str = ""


@lru_cache
def get_settings() -> Settings:
    return Settings()
