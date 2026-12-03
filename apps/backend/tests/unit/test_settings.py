from relay.core.config import Settings


def test_settings_do_not_require_an_api_key_or_database(monkeypatch):
    for name in ("OPENAI_API_KEY", "DATABASE_URL", "AUTH_MODE", "UPLOAD_MAX_BYTES", "TEMP_DIR"):
        monkeypatch.delenv(name, raising=False)

    settings = Settings(_env_file=None)

    assert settings.openai_api_key is None
    assert settings.auth_mode == "dev_header"
    assert settings.database_url == "postgresql+psycopg://relay:relay@localhost:5434/relay"
    assert settings.upload_max_bytes == 25 * 1024 * 1024
