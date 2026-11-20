"""Apply the metadata migration on Postgres, then roll it back.

The test skips when ``DATABASE_URL`` cannot be opened. It creates a temporary
schema inside a transaction so a reachable database is left unchanged.
"""

import uuid

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.exc import DBAPIError, IntegrityError, OperationalError

from relay.core.config import get_settings
from tests.schema.test_metadata_schema import EXCLUDED_TABLES, METADATA_TABLES, _revision

SHA = "ab" * 32


def test_migration_enforces_the_workspace_lock_and_immutable_registry():
    engine = create_engine(get_settings().database_url, pool_pre_ping=True)
    try:
        with engine.connect() as probe:
            probe.execute(text("SELECT 1"))
    except OperationalError as exc:
        pytest.skip(f"database is not reachable: {exc}")

    revision = _revision()
    schema = "relay_m3_" + uuid.uuid4().hex
    workspace_id = uuid.uuid4()
    version_id = uuid.uuid4()
    with engine.connect() as conn:
        transaction = conn.begin()
        try:
            conn.execute(text(f"CREATE SCHEMA {schema}"))
            conn.execute(text(f"SET LOCAL search_path TO {schema}"))
            for statement in revision.UPGRADE_STATEMENTS:
                conn.execute(text(statement))
            present = {
                row[0]
                for row in conn.execute(
                    text(
                        "SELECT table_name FROM information_schema.tables "
                        "WHERE table_schema = :schema"
                    ),
                    {"schema": schema},
                )
            }
            assert present == METADATA_TABLES
            assert present.isdisjoint(EXCLUDED_TABLES)

            conn.execute(
                text("INSERT INTO workspaces (id, name, slug) VALUES (:id, 'Acme', :slug)"),
                {"id": workspace_id, "slug": f"acme-{workspace_id.hex[:8]}"},
            )
            conn.execute(
                text(
                    "INSERT INTO schema_versions (id, version, document) "
                    "VALUES (:id, '1.0.0', CAST(:document AS jsonb))"
                ),
                {"id": version_id, "document": "{}"},
            )
            _insert_job(conn, workspace_id, "committing")
            with pytest.raises(IntegrityError):
                with conn.begin_nested():
                    _insert_job(conn, workspace_id, "committing")
            _insert_job(conn, workspace_id, "received")
            with pytest.raises(DBAPIError, match="immutable"):
                with conn.begin_nested():
                    conn.execute(
                        text("UPDATE schema_versions SET version = '9.9.9' WHERE id = :id"),
                        {"id": version_id},
                    )
        finally:
            transaction.rollback()
    engine.dispose()


def _insert_job(conn, workspace_id: uuid.UUID, status: str) -> None:
    conn.execute(
        text(
            "INSERT INTO import_jobs (id, workspace_id, status, filename, sha256) "
            "VALUES (:id, :workspace_id, :status, 'staff.csv', :sha256)"
        ),
        {
            "id": uuid.uuid4(),
            "workspace_id": workspace_id,
            "status": status,
            "sha256": SHA,
        },
    )
