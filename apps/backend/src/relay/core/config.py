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
    # Minimum gap between model requests. 0 disables pacing. Not chosen per model.
    llm_min_interval_seconds: float = Field(default=0.0, ge=0, le=120)
    # Total time that may be spent waiting on retries for one model call.
    llm_retry_budget_seconds: float = Field(default=20.0, ge=0, le=300)
    llm_backoff_base_seconds: float = Field(default=0.5, ge=0, le=30)
    llm_backoff_cap_seconds: float = Field(default=8.0, ge=0, le=120)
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
    # Shared with the Vercel BFF. Empty keeps local tests unchanged.
    # When set, every /api request must send the same value.
    # Demo mode with an empty secret fails closed.
    service_secret: str = Field(default="", validation_alias=AliasChoices("RELAY_SERVICE_SECRET"))
    demo_mode: bool = Field(default=False, validation_alias=AliasChoices("RELAY_DEMO_MODE"))
    # When set, X-Workspace-Id must match this workspace. It is not a credential.
    configured_workspace_id: str = Field(default="", validation_alias=AliasChoices("RELAY_WORKSPACE_ID"))
    upload_max_bytes: int = 25 * 1024 * 1024
    temp_dir: str = ""
    fx_preferred_provider: str = "frankfurter"
    fx_allow_fallback: bool = False
    # Cross-dataset joins. High-confidence discovery never approves itself.
    relationship_max_edges: int = Field(default=3, ge=1, le=3)
    relationship_auto_approve: bool = False
    relationship_discovery_row_cap: int = Field(default=50_000, ge=100, le=500_000)
    relationship_min_approval_coverage: float = Field(default=0.5, ge=0, le=1)


@lru_cache
def get_settings() -> Settings:
    return Settings()
