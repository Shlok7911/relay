"""Apply the metadata migrations on Postgres, then roll them back.

Tests skip when ``DATABASE_URL`` cannot be opened. Schema tests create a
temporary schema inside a transaction so the Compose database is left
unchanged. The Alembic test uses a disposable database and drops it.
"""

import importlib.util
import os
import subprocess
import sys
import uuid
from pathlib import Path

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.exc import DBAPIError, IntegrityError, OperationalError
from sqlalchemy.pool import NullPool

from relay.core.config import get_settings
from relay.models import Base
from tests.schema.test_metadata_schema import (
    ADDED_CONSTRAINTS,
    ADDED_INDEXES,
    EXCLUDED_TABLES,
    METADATA_TABLES,
    OPERATIONAL_TABLES,
)

REGISTERED_TABLES = METADATA_TABLES | OPERATIONAL_TABLES
MIGRATIONS = (
    "0001_ingestion_metadata.py",
    "0002_workspace_dataset_constraints.py",
    "0003_profile_structure.py",
    "0004_relationship_resolution.py",
    "0005_operational_import.py",
    "0006_mapping_assist.py",
)

SHA = "ab" * 32
FINGERPRINT = "cd" * 32
BACKEND_ROOT = Path(__file__).resolve().parents[2]
VERSIONS = BACKEND_ROOT / "alembic" / "versions"


def _load(filename: str):
    path = VERSIONS / filename
    spec = importlib.util.spec_from_file_location(path.stem, path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _apply(conn, statements: tuple[str, ...]) -> None:
    for statement in statements:
        conn.execute(text(statement))


@pytest.fixture
def migrated():
    engine = create_engine(get_settings().database_url, pool_pre_ping=True, poolclass=NullPool)
    try:
        with engine.connect() as probe:
            probe.execute(text("SELECT 1"))
    except OperationalError as exc:
        engine.dispose()
        pytest.skip(f"database is not reachable: {exc}")

    schema = "relay_m3_" + uuid.uuid4().hex
    with engine.connect() as conn:
        transaction = conn.begin()
        try:
            conn.execute(text(f"CREATE SCHEMA {schema}"))
            conn.execute(text(f"SET LOCAL search_path TO {schema}"))
            for filename in MIGRATIONS:
                _apply(conn, _load(filename).UPGRADE_STATEMENTS)
            yield conn
        finally:
            transaction.rollback()
    engine.dispose()


def test_migration_enforces_the_workspace_lock_and_immutable_registry(migrated):
    present = {
        row[0]
        for row in migrated.execute(
            text(
                "SELECT table_name FROM information_schema.tables "
                "WHERE table_schema = current_schema()"
            )
        )
    }
    assert present == REGISTERED_TABLES
    assert present.isdisjoint(EXCLUDED_TABLES)

    workspace_id = _workspace(migrated, "Acme")
    version_id = _schema_version(migrated)
    _insert_job(migrated, workspace_id, "committing")
    with pytest.raises(IntegrityError):
        with migrated.begin_nested():
            _insert_job(migrated, workspace_id, "committing")
    _insert_job(migrated, workspace_id, "received")
    with pytest.raises(DBAPIError, match="immutable"):
        with migrated.begin_nested():
            migrated.execute(
                text("UPDATE schema_versions SET version = '9.9.9' WHERE id = :id"),
                {"id": version_id},
            )


def test_postgres_rejects_a_profile_from_another_workspace(migrated):
    owner = _workspace(migrated, "Owner")
    other = _workspace(migrated, "Other")
    version_id = _schema_version(migrated)
    profile_id = _profile(migrated, owner, version_id)

    with pytest.raises(IntegrityError):
        with migrated.begin_nested():
            _insert_job(migrated, other, "received", profile_id)

    job_id = _insert_job(migrated, owner, "received", profile_id)
    migrated.execute(text("DELETE FROM mapping_profiles WHERE id = :id"), {"id": profile_id})
    row = migrated.execute(
        text("SELECT workspace_id, mapping_profile_id FROM import_jobs WHERE id = :id"),
        {"id": job_id},
    ).one()
    assert row.workspace_id == owner
    assert row.mapping_profile_id is None


def test_postgres_rejects_a_candidate_that_crosses_datasets(migrated):
    workspace_id = _workspace(migrated, "Sheets")
    first = _dataset(migrated, workspace_id)
    second = _dataset(migrated, workspace_id)
    left = _sheet(migrated, first, "Employees")
    right = _sheet(migrated, first, "Managers")
    outside = _sheet(migrated, second, "Vendors")

    _candidate(migrated, first, left, right, "manager_id", "employee_id")
    with pytest.raises(IntegrityError):
        with migrated.begin_nested():
            _candidate(migrated, first, left, right, "manager_id", "employee_id")
    with pytest.raises(IntegrityError):
        with migrated.begin_nested():
            _candidate(migrated, first, left, outside, "vendor_id", "vendor_id")


def test_profile_statistics_round_trip(migrated):
    workspace_id = _workspace(migrated, "Stats")
    dataset_id = _dataset(migrated, workspace_id)
    sheet_id = _sheet(migrated, dataset_id, "Employees")
    profile_id = uuid.uuid4()
    migrated.execute(
        text(
            "INSERT INTO column_profiles ("
            "id, sheet_id, source_name, ordinal, inferred_type, null_count, null_ratio, "
            "distinct_count, distinct_ratio, min_value, max_value, date_formats, currencies, "
            "sample_values, pattern_tags"
            ") VALUES ("
            ":id, :sheet_id, 'Start Date', 0, 'date', 1, 0.25, 3, 1, "
            "'2026-01-01', '13/01/2026', "
            "CAST(:date_formats AS jsonb), CAST(:currencies AS jsonb), "
            "CAST(:sample_values AS jsonb), CAST(:pattern_tags AS jsonb))"
        ),
        {
            "id": profile_id,
            "sheet_id": sheet_id,
            "date_formats": '{"YYYY-MM-DD": 2, "DD/MM/YYYY": 1}',
            "currencies": "{}",
            "sample_values": '["2026-01-01", "13/01/2026"]',
            "pattern_tags": '["identifier"]',
        },
    )
    row = migrated.execute(
        text(
            "SELECT date_formats, currencies, sample_values, pattern_tags "
            "FROM column_profiles WHERE id = :id"
        ),
        {"id": profile_id},
    ).one()
    assert row.date_formats == {"YYYY-MM-DD": 2, "DD/MM/YYYY": 1}
    assert row.currencies == {}
    assert row.sample_values == ["2026-01-01", "13/01/2026"]
    assert row.pattern_tags == ["identifier"]


def test_revision_0002_backfills_candidate_dataset_id():
    engine = create_engine(get_settings().database_url, pool_pre_ping=True, poolclass=NullPool)
    try:
        with engine.connect() as probe:
            probe.execute(text("SELECT 1"))
    except OperationalError as exc:
        engine.dispose()
        pytest.skip(f"database is not reachable: {exc}")

    revision_0001 = _load("0001_ingestion_metadata.py")
    revision_0002 = _load("0002_workspace_dataset_constraints.py")
    schema = "relay_m3_" + uuid.uuid4().hex
    with engine.connect() as conn:
        transaction = conn.begin()
        try:
            conn.execute(text(f"CREATE SCHEMA {schema}"))
            conn.execute(text(f"SET LOCAL search_path TO {schema}"))
            _apply(conn, revision_0001.UPGRADE_STATEMENTS)
            workspace_id = _workspace(conn, "Legacy")
            dataset_id = _dataset(conn, workspace_id)
            left = _sheet(conn, dataset_id, "Employees")
            right = _sheet(conn, dataset_id, "Managers")
            candidate_id = uuid.uuid4()
            conn.execute(
                text(
                    "INSERT INTO column_relationship_candidates ("
                    "id, left_sheet_id, right_sheet_id, left_column, right_column, "
                    "overlap_count, left_coverage, right_coverage, kind"
                    ") VALUES ("
                    ":id, :left_sheet_id, :right_sheet_id, 'manager_id', 'employee_id', "
                    "3, 0.8, 1, 'identifier_reference')"
                ),
                {"id": candidate_id, "left_sheet_id": left, "right_sheet_id": right},
            )
            _apply(conn, revision_0002.UPGRADE_STATEMENTS)
            stored = conn.execute(
                text(
                    "SELECT dataset_id FROM column_relationship_candidates WHERE id = :id"
                ),
                {"id": candidate_id},
            ).scalar_one()
            assert stored == dataset_id
        finally:
            transaction.rollback()
    engine.dispose()


def test_upgraded_catalog_matches_the_models():
    engine = create_engine(get_settings().database_url, pool_pre_ping=True, poolclass=NullPool)
    try:
        with engine.connect() as probe:
            probe.execute(text("SELECT 1"))
    except OperationalError as exc:
        engine.dispose()
        pytest.skip(f"database is not reachable: {exc}")

    models_schema = "relay_m3_models_" + uuid.uuid4().hex
    migrated_schema = "relay_m3_migrated_" + uuid.uuid4().hex
    try:
        with engine.begin() as conn:
            conn.execute(text(f"CREATE SCHEMA {models_schema}"))
            conn.execute(text(f"CREATE SCHEMA {migrated_schema}"))
        model_engine = create_engine(
            get_settings().database_url,
            pool_pre_ping=True,
            poolclass=NullPool,
        ).execution_options(schema_translate_map={None: models_schema})
        Base.metadata.create_all(model_engine)
        model_engine.dispose()

        with engine.begin() as conn:
            conn.execute(text(f"SET search_path TO {migrated_schema}"))
            for filename in MIGRATIONS:
                _apply(conn, _load(filename).UPGRADE_STATEMENTS)

        assert _catalog(engine, models_schema) == _catalog(engine, migrated_schema)
        catalog = _catalog(engine, migrated_schema)
        for name in (*ADDED_CONSTRAINTS, *ADDED_INDEXES):
            assert name in catalog["constraints"] or name in catalog["indexes"]
    finally:
        with engine.begin() as conn:
            conn.execute(text(f"DROP SCHEMA IF EXISTS {models_schema} CASCADE"))
            conn.execute(text(f"DROP SCHEMA IF EXISTS {migrated_schema} CASCADE"))
        engine.dispose()


def test_alembic_upgrade_and_downgrade_on_a_disposable_database():
    admin_url = get_settings().database_url
    admin = create_engine(admin_url, pool_pre_ping=True, poolclass=NullPool, isolation_level="AUTOCOMMIT")
    try:
        with admin.connect() as probe:
            probe.execute(text("SELECT 1"))
    except OperationalError as exc:
        admin.dispose()
        pytest.skip(f"database is not reachable: {exc}")

    database = "relay_m3_" + uuid.uuid4().hex
    disposable_url = _database_url(admin_url, database)
    try:
        with admin.connect() as conn:
            conn.execute(text(f"CREATE DATABASE {database}"))
        _alembic(disposable_url, "upgrade", "head")
        checker = create_engine(disposable_url, pool_pre_ping=True, poolclass=NullPool)
        with checker.connect() as conn:
            version = conn.execute(text("SELECT version_num FROM alembic_version")).scalar_one()
            tables = {
                row[0]
                for row in conn.execute(
                    text(
                        "SELECT table_name FROM information_schema.tables "
                        "WHERE table_schema = 'public' AND table_name <> 'alembic_version'"
                    )
                )
            }
            constraints = {
                row[0]
                for row in conn.execute(
                    text(
                        "SELECT conname FROM pg_constraint "
                        "WHERE connamespace = CAST('public' AS regnamespace)"
                    )
                )
            }
        checker.dispose()
        assert version == "0006_mapping_assist"
        assert "mapping_assist_runs" in tables
        assert "mapping_assist_suggestions" in tables
        assert "uq_mapping_assist_runs_job_attempt" in constraints
        assert "fk_mapping_assist_suggestions_run_ownership" in constraints

        _alembic(disposable_url, "downgrade", "0005_operational_import")
        checker = create_engine(disposable_url, pool_pre_ping=True, poolclass=NullPool)
        with checker.connect() as conn:
            downgraded_version = conn.execute(text("SELECT version_num FROM alembic_version")).scalar_one()
            downgraded_tables = {
                row[0]
                for row in conn.execute(
                    text(
                        "SELECT table_name FROM information_schema.tables "
                        "WHERE table_schema = 'public' AND table_type = 'BASE TABLE'"
                    )
                )
            }
        checker.dispose()
        assert downgraded_version == "0005_operational_import"
        assert "mapping_assist_runs" not in downgraded_tables
        assert "mapping_assist_suggestions" not in downgraded_tables
        assert "field_mappings" in downgraded_tables

        _alembic(disposable_url, "upgrade", "head")
        assert "uq_relationship_resolutions_identity" in constraints
        assert "fk_import_issues_resolution_ownership" in constraints
        assert tables == REGISTERED_TABLES
        assert set(ADDED_CONSTRAINTS) <= constraints

        _alembic(disposable_url, "downgrade", "base")
        checker = create_engine(disposable_url, pool_pre_ping=True, poolclass=NullPool)
        with checker.connect() as conn:
            remaining = {
                row[0]
                for row in conn.execute(
                    text(
                        "SELECT table_name FROM information_schema.tables "
                        "WHERE table_schema = 'public' AND table_type = 'BASE TABLE'"
                    )
                )
            }
            version_rows = conn.execute(text("SELECT count(*) FROM alembic_version")).scalar_one()
        checker.dispose()
        assert remaining == {"alembic_version"}
        assert version_rows == 0
    finally:
        with admin.connect() as conn:
            conn.execute(
                text(
                    "SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
                    "WHERE datname = :database AND pid <> pg_backend_pid()"
                ),
                {"database": database},
            )
            conn.execute(text(f"DROP DATABASE IF EXISTS {database}"))
        admin.dispose()


def test_relationship_issue_ownership_follows_the_snapshot(migrated):
    workspace_id = _workspace(migrated, "Owner")
    other_workspace = _workspace(migrated, "Other")
    version_id = _schema_version(migrated)
    profile_id = _profile(migrated, workspace_id, version_id)
    other_profile = _profile(migrated, other_workspace, version_id)
    job_id = _insert_job(migrated, workspace_id, "confirmed", profile_id)
    other_job = _insert_job(migrated, workspace_id, "confirmed", profile_id)
    foreign_job = _insert_job(migrated, other_workspace, "confirmed", other_profile)
    resolution_id = _resolution(migrated, job_id, workspace_id, profile_id, version_id, 1)
    second_id = _resolution(migrated, job_id, workspace_id, profile_id, version_id, 2)
    foreign_id = _resolution(migrated, foreign_job, other_workspace, other_profile, version_id, 1)

    owned = _issue(
        migrated,
        job_id,
        resolution_id=resolution_id,
        revision=1,
        workspace_id=workspace_id,
    )
    second_issue = _issue(
        migrated,
        job_id,
        resolution_id=second_id,
        revision=2,
        workspace_id=workspace_id,
    )
    ingestion = _issue(
        migrated,
        job_id,
        origin="ingestion",
        workspace_id=workspace_id,
        revision=2,
    )

    with pytest.raises(IntegrityError):
        with migrated.begin_nested():
            _issue(
                migrated,
                other_job,
                resolution_id=resolution_id,
                revision=1,
                workspace_id=workspace_id,
            )
    with pytest.raises(IntegrityError):
        with migrated.begin_nested():
            _issue(
                migrated,
                job_id,
                resolution_id=resolution_id,
                revision=1,
                workspace_id=other_workspace,
            )
    with pytest.raises(IntegrityError):
        with migrated.begin_nested():
            _issue(
                migrated,
                foreign_job,
                resolution_id=foreign_id,
                revision=1,
                workspace_id=workspace_id,
                origin="relationship_resolution",
            )
    with pytest.raises(IntegrityError):
        with migrated.begin_nested():
            _issue(migrated, job_id, origin="relationship_resolution")

    migrated.execute(
        text("DELETE FROM relationship_resolutions WHERE id = :id"),
        {"id": resolution_id},
    )
    remaining = {
        row[0]
        for row in migrated.execute(text("SELECT id FROM import_issues")).all()
    }
    assert owned not in remaining
    assert remaining == {second_issue, ingestion}
    del foreign_id


def _resolution(conn, job_id, workspace_id, profile_id, version_id, revision: int):
    resolution_id = uuid.uuid4()
    conn.execute(
        text(
            "INSERT INTO relationship_resolutions ("
            "id, job_id, workspace_id, mapping_revision, mapping_profile_id, schema_version_id"
            ") VALUES ("
            ":id, :job_id, :workspace_id, :revision, :profile_id, :version_id)"
        ),
        {
            "id": resolution_id,
            "job_id": job_id,
            "workspace_id": workspace_id,
            "revision": revision,
            "profile_id": profile_id,
            "version_id": version_id,
        },
    )
    return resolution_id


def _issue(
    conn,
    job_id,
    *,
    origin: str = "relationship_resolution",
    resolution_id=None,
    revision: int | None = None,
    workspace_id=None,
):
    issue_id = uuid.uuid4()
    conn.execute(
        text(
            "INSERT INTO import_issues ("
            "id, job_id, severity, code, message, origin, resolution_id, mapping_revision, workspace_id"
            ") VALUES ("
            ":id, :job_id, 'warning', 'note', 'Stored for the ownership check.', "
            ":origin, :resolution_id, :revision, :workspace_id)"
        ),
        {
            "id": issue_id,
            "job_id": job_id,
            "origin": origin,
            "resolution_id": resolution_id,
            "revision": revision,
            "workspace_id": workspace_id,
        },
    )
    return issue_id


def _catalog(engine, schema: str) -> dict[str, set[str]]:
    with engine.connect() as conn:
        columns = {
            (row.table_name, row.column_name, row.is_nullable)
            for row in conn.execute(
                text(
                    "SELECT table_name, column_name, is_nullable "
                    "FROM information_schema.columns WHERE table_schema = :schema"
                ),
                {"schema": schema},
            )
        }
        constraints = {
            row[0]
            for row in conn.execute(
                text(
                    "SELECT conname FROM pg_constraint "
                    "WHERE connamespace = CAST(:schema AS regnamespace)"
                ),
                {"schema": schema},
            )
        }
        indexes = {
            row[0]
            for row in conn.execute(
                text("SELECT indexname FROM pg_indexes WHERE schemaname = :schema"),
                {"schema": schema},
            )
        }
    return {"columns": columns, "constraints": constraints, "indexes": indexes}


def _database_url(url: str, database: str) -> str:
    head, current = url.rsplit("/", 1)
    query = ""
    if "?" in current:
        _name, query = current.split("?", 1)
        query = "?" + query
    return f"{head}/{database}{query}"


def _alembic(url: str, *args: str) -> None:
    env = os.environ.copy()
    env["DATABASE_URL"] = url
    env["PYTHONPATH"] = str(BACKEND_ROOT / "src") + os.pathsep + env.get("PYTHONPATH", "")
    completed = subprocess.run(
        [sys.executable, "-m", "alembic", *args],
        cwd=BACKEND_ROOT,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    if completed.returncode != 0:
        raise AssertionError(completed.stderr or completed.stdout)


def _workspace(conn, name: str) -> uuid.UUID:
    workspace_id = uuid.uuid4()
    conn.execute(
        text("INSERT INTO workspaces (id, name, slug) VALUES (:id, :name, :slug)"),
        {"id": workspace_id, "name": name, "slug": f"{name.lower()}-{workspace_id.hex[:8]}"},
    )
    return workspace_id


def _schema_version(conn) -> uuid.UUID:
    version_id = uuid.uuid4()
    conn.execute(
        text(
            "INSERT INTO schema_versions (id, version, document) "
            "VALUES (:id, :version, CAST(:document AS jsonb))"
        ),
        {"id": version_id, "version": version_id.hex[:8], "document": "{}"},
    )
    return version_id


def _profile(conn, workspace_id: uuid.UUID, version_id: uuid.UUID) -> uuid.UUID:
    profile_id = uuid.uuid4()
    conn.execute(
        text(
            "INSERT INTO mapping_profiles ("
            "id, workspace_id, name, version, status, schema_version_id, structural_fingerprint"
            ") VALUES ("
            ":id, :workspace_id, 'Staff', 1, 'active', :version_id, :fingerprint)"
        ),
        {
            "id": profile_id,
            "workspace_id": workspace_id,
            "version_id": version_id,
            "fingerprint": FINGERPRINT,
        },
    )
    return profile_id


def _insert_job(conn, workspace_id: uuid.UUID, status: str, profile_id: uuid.UUID | None = None) -> uuid.UUID:
    job_id = uuid.uuid4()
    conn.execute(
        text(
            "INSERT INTO import_jobs (id, workspace_id, status, filename, sha256, mapping_profile_id) "
            "VALUES (:id, :workspace_id, :status, 'staff.csv', :sha256, :profile_id)"
        ),
        {
            "id": job_id,
            "workspace_id": workspace_id,
            "status": status,
            "sha256": SHA,
            "profile_id": profile_id,
        },
    )
    return job_id


def _dataset(conn, workspace_id: uuid.UUID) -> uuid.UUID:
    job_id = _insert_job(conn, workspace_id, "received")
    dataset_id = uuid.uuid4()
    conn.execute(
        text(
            "INSERT INTO uploaded_datasets (id, job_id, storage_key, media_type, size, checksum) "
            "VALUES (:id, :job_id, :storage_key, 'text/csv', 12, :checksum)"
        ),
        {
            "id": dataset_id,
            "job_id": job_id,
            "storage_key": f"{workspace_id}/{job_id}/upload.csv",
            "checksum": SHA,
        },
    )
    return dataset_id


def _sheet(conn, dataset_id: uuid.UUID, name: str) -> uuid.UUID:
    sheet_id = uuid.uuid4()
    conn.execute(
        text(
            "INSERT INTO dataset_sheets ("
            "id, dataset_id, name, row_count, column_count, header_row, classification_rank"
            ") VALUES (:id, :dataset_id, :name, 3, 2, 0, 0.9)"
        ),
        {"id": sheet_id, "dataset_id": dataset_id, "name": name},
    )
    return sheet_id


def test_issue_workspace_is_backfilled_and_must_match_the_job():
    engine = create_engine(get_settings().database_url, pool_pre_ping=True, poolclass=NullPool)
    try:
        with engine.connect() as probe:
            probe.execute(text("SELECT 1"))
    except OperationalError as exc:
        engine.dispose()
        pytest.skip(f"database is not reachable: {exc}")

    with engine.connect() as conn:
        transaction = conn.begin()
        try:
            schema = "relay_m7_" + uuid.uuid4().hex
            conn.execute(text(f"CREATE SCHEMA {schema}"))
            conn.execute(text(f"SET LOCAL search_path TO {schema}"))
            for filename in MIGRATIONS[:4]:
                _apply(conn, _load(filename).UPGRADE_STATEMENTS)
            workspace_id = _workspace(conn, "Legacy")
            job_id = _insert_job(conn, workspace_id, "confirmed")
            issue_id = uuid.uuid4()
            conn.execute(
                text(
                    "INSERT INTO import_issues (id, job_id, severity, code, message, origin) "
                    "VALUES (:id, :job_id, 'warning', 'legacy', 'Legacy ingestion issue.', 'ingestion')"
                ),
                {"id": issue_id, "job_id": job_id},
            )
            _apply(conn, _load(MIGRATIONS[4]).UPGRADE_STATEMENTS)
            stored = conn.execute(
                text("SELECT workspace_id FROM import_issues WHERE id = :id"),
                {"id": issue_id},
            ).scalar_one()
            assert stored == workspace_id
            with pytest.raises(DBAPIError):
                with conn.begin_nested():
                    other = _workspace(conn, "Mismatch")
                    conn.execute(
                        text(
                            "INSERT INTO import_issues ("
                            "id, job_id, severity, code, message, origin, workspace_id"
                            ") VALUES (:id, :job_id, 'error', 'bad', 'Wrong workspace.', "
                            "'ingestion', :workspace_id)"
                        ),
                        {"id": uuid.uuid4(), "job_id": job_id, "workspace_id": other},
                    )
        finally:
            transaction.rollback()
    engine.dispose()


def test_committed_audit_is_retained_and_uncommitted_resolution_clears_preview(migrated):
    workspace_id = _workspace(migrated, "Audit")
    other_workspace = _workspace(migrated, "Elsewhere")
    version_id = _schema_version(migrated)
    other_version = _schema_version(migrated)
    profile_id = _profile(migrated, workspace_id, version_id)
    other_profile = _profile(migrated, other_workspace, version_id)
    job_id = _insert_job(migrated, workspace_id, "confirmed", profile_id)
    resolution_id = _resolution(migrated, job_id, workspace_id, profile_id, version_id, 1)
    second_id = _resolution(migrated, job_id, workspace_id, profile_id, version_id, 2)
    preview_id = _preview(migrated, job_id, workspace_id, profile_id, version_id, resolution_id, 1)
    kept_issue = _issue(
        migrated,
        job_id,
        origin="ingestion",
        workspace_id=workspace_id,
        revision=2,
    )
    dropped_issue = _issue(
        migrated,
        job_id,
        origin="ingestion",
        workspace_id=workspace_id,
        revision=1,
    )
    with pytest.raises(IntegrityError):
        with migrated.begin_nested():
            _issue(migrated, job_id, origin="ingestion", resolution_id=resolution_id, revision=1, workspace_id=workspace_id)

    migrated.execute(text("DELETE FROM relationship_resolutions WHERE id = :id"), {"id": resolution_id})
    remaining_issues = {row[0] for row in migrated.execute(text("SELECT id FROM import_issues"))}
    remaining_previews = migrated.execute(text("SELECT count(*) FROM import_previews")).scalar_one()
    assert dropped_issue not in remaining_issues
    assert kept_issue in remaining_issues
    assert remaining_previews == 0

    preview_id = _preview(migrated, job_id, workspace_id, profile_id, version_id, second_id, 2)
    migrated.execute(
        text("UPDATE import_jobs SET status = 'committed' WHERE id = :id"),
        {"id": job_id},
    )
    provenance_id = _provenance(
        migrated,
        job_id,
        workspace_id,
        profile_id,
        version_id,
        second_id,
        preview_id,
        2,
    )
    with pytest.raises(DBAPIError):
        with migrated.begin_nested():
            migrated.execute(
                text("UPDATE import_jobs SET mapping_revision = 3 WHERE id = :id"),
                {"id": job_id},
            )
    with pytest.raises(DBAPIError):
        with migrated.begin_nested():
            migrated.execute(text("DELETE FROM import_previews WHERE id = :id"), {"id": preview_id})
    with pytest.raises(DBAPIError):
        with migrated.begin_nested():
            migrated.execute(text("DELETE FROM relationship_resolutions WHERE id = :id"), {"id": second_id})
    with pytest.raises(DBAPIError):
        with migrated.begin_nested():
            migrated.execute(text("DELETE FROM import_provenance WHERE id = :id"), {"id": provenance_id})
    with pytest.raises(DBAPIError):
        with migrated.begin_nested():
            migrated.execute(text("DELETE FROM import_jobs WHERE id = :id"), {"id": job_id})
    with pytest.raises(IntegrityError):
        with migrated.begin_nested():
            _provenance(
                migrated,
                job_id,
                other_workspace,
                other_profile,
                version_id,
                second_id,
                preview_id,
                2,
            )
    with pytest.raises(IntegrityError):
        with migrated.begin_nested():
            _provenance(
                migrated,
                job_id,
                workspace_id,
                profile_id,
                other_version,
                second_id,
                preview_id,
                2,
            )
    assert migrated.execute(text("SELECT count(*) FROM import_provenance")).scalar_one() == 1
    assert migrated.execute(text("SELECT id FROM import_previews")).scalar_one() == preview_id


def _preview(conn, job_id, workspace_id, profile_id, version_id, resolution_id, revision: int) -> uuid.UUID:
    preview_id = uuid.uuid4()
    conn.execute(
        text(
            "INSERT INTO import_previews ("
            "id, job_id, workspace_id, mapping_revision, resolution_id, mapping_profile_id, "
            "schema_version_id, source_sha256, content_hash"
            ") VALUES ("
            ":id, :job_id, :workspace_id, :revision, :resolution_id, :profile_id, "
            ":version_id, :sha, :sha)"
        ),
        {
            "id": preview_id,
            "job_id": job_id,
            "workspace_id": workspace_id,
            "revision": revision,
            "resolution_id": resolution_id,
            "profile_id": profile_id,
            "version_id": version_id,
            "sha": SHA,
        },
    )
    return preview_id


def _provenance(
    conn,
    job_id,
    workspace_id,
    profile_id,
    version_id,
    resolution_id,
    preview_id,
    revision: int,
) -> uuid.UUID:
    provenance_id = uuid.uuid4()
    conn.execute(
        text(
            "INSERT INTO import_provenance ("
            "id, job_id, workspace_id, entity_type, canonical_row_id, source_sheet, source_row, "
            "source_identifier, action, mapping_profile_id, mapping_revision, schema_version_id, "
            "resolution_id, preview_id, field_sources"
            ") VALUES ("
            ":id, :job_id, :workspace_id, 'employee', :row_id, 'Employees', 1, 'EMP-1', 'insert', "
            ":profile_id, :revision, :version_id, :resolution_id, :preview_id, CAST('[]' AS jsonb))"
        ),
        {
            "id": provenance_id,
            "job_id": job_id,
            "workspace_id": workspace_id,
            "row_id": uuid.uuid4(),
            "profile_id": profile_id,
            "revision": revision,
            "version_id": version_id,
            "resolution_id": resolution_id,
            "preview_id": preview_id,
        },
    )
    return provenance_id


def test_mapping_assist_is_append_only_and_workspace_owned(migrated):
    workspace_id = _workspace(migrated, "Assist")
    other_workspace = _workspace(migrated, "Other")
    job_id = _insert_job(migrated, workspace_id, "received")
    other_job = _insert_job(migrated, other_workspace, "received")
    committed = _insert_job(migrated, workspace_id, "committed")
    run_id = _assist_run(migrated, workspace_id, job_id, 1)
    _assist_suggestion(migrated, run_id, job_id, workspace_id, "Badge")

    with pytest.raises(DBAPIError):
        with migrated.begin_nested():
            _assist_run(migrated, other_workspace, job_id, 2)
    with pytest.raises(DBAPIError):
        with migrated.begin_nested():
            _assist_suggestion(migrated, run_id, other_job, other_workspace, "Badge")
    with pytest.raises(DBAPIError):
        with migrated.begin_nested():
            _assist_run(migrated, workspace_id, job_id, 1)
    with pytest.raises(DBAPIError):
        with migrated.begin_nested():
            _assist_suggestion(migrated, run_id, job_id, workspace_id, "Badge")
    with pytest.raises(DBAPIError):
        with migrated.begin_nested():
            migrated.execute(
                text(
                    "INSERT INTO mapping_assist_suggestions ("
                    "id, run_id, job_id, workspace_id, sheet_name, source_field, canonical_entity, "
                    "canonical_field, suggestion_kind, disposition, relay_rank, model_confidence, "
                    "review_required, type_fit, explanation, alternatives, column_context_sha256"
                    ") VALUES ("
                    ":id, :run_id, :job_id, :workspace_id, 'Employees', 'Notes', 'employee', NULL, "
                    "'map', 'map', 0.72, 0.8, true, 'compatible', CAST('[]' AS jsonb), "
                    "CAST('[]' AS jsonb), :digest)"
                ),
                {
                    "id": uuid.uuid4(),
                    "run_id": run_id,
                    "job_id": job_id,
                    "workspace_id": workspace_id,
                    "digest": SHA,
                },
            )
    with pytest.raises(DBAPIError):
        with migrated.begin_nested():
            migrated.execute(
                text("UPDATE mapping_assist_runs SET eligible_count = 0 WHERE id = :id"),
                {"id": run_id},
            )
    with pytest.raises(DBAPIError):
        with migrated.begin_nested():
            migrated.execute(text("DELETE FROM mapping_assist_suggestions WHERE run_id = :id"), {"id": run_id})
    with pytest.raises(DBAPIError):
        with migrated.begin_nested():
            migrated.execute(text("DELETE FROM mapping_assist_runs WHERE id = :id"), {"id": run_id})

    kept = _assist_run(migrated, workspace_id, committed, 1)
    with pytest.raises(DBAPIError):
        with migrated.begin_nested():
            migrated.execute(text("DELETE FROM import_jobs WHERE id = :id"), {"id": committed})
    assert migrated.execute(
        text("SELECT count(*) FROM mapping_assist_runs WHERE id = :id"),
        {"id": kept},
    ).scalar_one() == 1

    migrated.execute(text("DELETE FROM import_jobs WHERE id = :id"), {"id": job_id})
    assert migrated.execute(
        text("SELECT count(*) FROM mapping_assist_runs WHERE job_id = :id"),
        {"id": job_id},
    ).scalar_one() == 0
    assert migrated.execute(
        text("SELECT count(*) FROM mapping_assist_suggestions WHERE job_id = :id"),
        {"id": job_id},
    ).scalar_one() == 0


def _assist_run(conn, workspace_id, job_id, attempt: int) -> uuid.UUID:
    run_id = uuid.uuid4()
    conn.execute(
        text(
            "INSERT INTO mapping_assist_runs ("
            "id, workspace_id, job_id, attempt_number, context_document, context_sha256, "
            "schema_version, structural_fingerprint, provider, model, prompt_version, status, "
            "eligible_count, suggestion_count, dropped_count"
            ") VALUES ("
            ":id, :workspace_id, :job_id, :attempt, CAST('{\"v\": 1, \"columns\": []}' AS jsonb), "
            ":digest, '1.0.0', :fingerprint, 'openai', 'gpt-test', 'm8.1', 'completed', 1, 0, 0)"
        ),
        {
            "id": run_id,
            "workspace_id": workspace_id,
            "job_id": job_id,
            "attempt": attempt,
            "digest": SHA,
            "fingerprint": FINGERPRINT,
        },
    )
    return run_id


def _assist_suggestion(conn, run_id, job_id, workspace_id, source_field: str) -> None:
    conn.execute(
        text(
            "INSERT INTO mapping_assist_suggestions ("
            "id, run_id, job_id, workspace_id, sheet_name, source_field, canonical_entity, "
            "canonical_field, suggestion_kind, disposition, relay_rank, model_confidence, "
            "review_required, type_fit, explanation, alternatives, column_context_sha256"
            ") VALUES ("
            ":id, :run_id, :job_id, :workspace_id, 'Employees', :source_field, 'employee', "
            "'job_title', 'map', 'map', 0.72, 0.8, true, 'compatible', "
            "CAST('[\"title\"]' AS jsonb), CAST('[]' AS jsonb), :digest)"
        ),
        {
            "id": uuid.uuid4(),
            "run_id": run_id,
            "job_id": job_id,
            "workspace_id": workspace_id,
            "source_field": source_field,
            "digest": SHA,
        },
    )


def _candidate(conn, dataset_id, left_sheet_id, right_sheet_id, left_column, right_column) -> None:
    conn.execute(
        text(
            "INSERT INTO column_relationship_candidates ("
            "id, dataset_id, left_sheet_id, right_sheet_id, left_column, right_column, "
            "overlap_count, left_coverage, right_coverage, kind"
            ") VALUES ("
            ":id, :dataset_id, :left_sheet_id, :right_sheet_id, :left_column, :right_column, "
            "3, 0.8, 1, 'identifier_reference')"
        ),
        {
            "id": uuid.uuid4(),
            "dataset_id": dataset_id,
            "left_sheet_id": left_sheet_id,
            "right_sheet_id": right_sheet_id,
            "left_column": left_column,
            "right_column": right_column,
        },
    )
