"""Postgres schema used by the upload API tests.

Each test gets its own schema and drops it afterward. The test skips when
the configured database cannot be opened.
"""

import os
from collections.abc import Iterator
from pathlib import Path
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.exc import DBAPIError, OperationalError
from sqlalchemy.orm import Session
from sqlalchemy.pool import NullPool

from relay.api.deps import get_session
from relay.core.config import get_settings
from relay.core.db import register_vector_adapters
from relay.main import create_app
from relay.models import Base

BACKEND_ROOT = Path(__file__).resolve().parents[2]


def _load_backend_env() -> None:
    env_path = BACKEND_ROOT / ".env"
    if not env_path.is_file():
        return
    for line in env_path.read_text(encoding="utf-8").splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or "=" not in stripped:
            continue
        key, value = stripped.split("=", 1)
        parsed = value.strip()
        if len(parsed) >= 2 and parsed[0] == parsed[-1] and parsed[0] in {'"', "'"}:
            parsed = parsed[1:-1]
        os.environ.setdefault(key.strip(), parsed)
    get_settings.cache_clear()


@pytest.fixture
def database():
    _load_backend_env()
    url = get_settings().database_url
    if url.startswith("postgresql://"):
        url = "postgresql+psycopg://" + url.removeprefix("postgresql://")
    admin = create_engine(url, pool_pre_ping=True, poolclass=NullPool)
    try:
        with admin.connect() as probe:
            probe.execute(text("SELECT 1"))
    except OperationalError as exc:
        admin.dispose()
        pytest.skip(f"database is not reachable: {exc}")

    try:
        with admin.begin() as conn:
            conn.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
    except (OperationalError, DBAPIError) as exc:
        admin.dispose()
        pytest.skip(f"pgvector is not available: {exc}")

    schema = "relay_m4_" + uuid4().hex
    with admin.begin() as conn:
        conn.execute(text(f"CREATE SCHEMA {schema}"))
    engine = create_engine(
        url,
        pool_pre_ping=True,
        poolclass=NullPool,
    ).execution_options(schema_translate_map={None: schema})
    register_vector_adapters(engine)
    try:
        Base.metadata.create_all(engine)
        yield engine
    finally:
        engine.dispose()
        with admin.begin() as conn:
            conn.execute(text(f"DROP SCHEMA IF EXISTS {schema} CASCADE"))
        admin.dispose()


@pytest.fixture
def session(database) -> Iterator[Session]:
    db_session = Session(database, autoflush=False, expire_on_commit=False)
    try:
        yield db_session
    finally:
        db_session.close()


@pytest.fixture
def temp_dir(tmp_path, monkeypatch):
    monkeypatch.setenv("TEMP_DIR", str(tmp_path))
    monkeypatch.setenv("AUTH_MODE", "dev_header")
    get_settings.cache_clear()
    yield tmp_path
    get_settings.cache_clear()


@pytest.fixture
def client(session: Session, temp_dir) -> Iterator[TestClient]:
    def override() -> Iterator[Session]:
        try:
            yield session
            session.commit()
        except Exception:
            session.rollback()
            raise

    application = create_app()
    application.dependency_overrides[get_session] = override
    with TestClient(application) as test_client:
        yield test_client
    application.dependency_overrides.clear()
