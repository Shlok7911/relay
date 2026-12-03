"""Process settings.

Workspace authorisation does not live here. A later identity adapter will
derive the caller's workspace from membership. Until then, only the workspace
context dependency may read a development workspace header.
"""

from functools import lru_cache
from typing import Literal

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    database_url: str = "postgresql+psycopg://relay:relay@localhost:5434/relay"
    openai_api_key: str | None = None
    llm_mapping_enabled: bool = False
    llm_model: str = ""
    llm_timeout_seconds: float = 20
    llm_max_retries: int = 2
    llm_include_samples: bool = False
    llm_prompt_version: str = "m8.1"
    auth_mode: Literal["dev_header", "identity"] = "dev_header"
    upload_max_bytes: int = 25 * 1024 * 1024
    temp_dir: str = ""


@lru_cache
def get_settings() -> Settings:
    return Settings()
