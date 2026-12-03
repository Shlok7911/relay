"""Metadata schema contract. These tests do not open a database connection."""

import importlib.util
from pathlib import Path

from relay.models import Base
from relay.models.ddl import downgrade_statements, upgrade_statements
from relay.models.enums import (
    CandidateKind,
    FieldDisposition,
    ImportJobStatus,
    ProvenanceAction,
)
from relay.schemas.mapping import Disposition

BACKEND_ROOT = Path(__file__).resolve().parents[2]
REVISION_PATH = BACKEND_ROOT / "alembic" / "versions" / "0001_ingestion_metadata.py"

METADATA_TABLES = {
    "workspaces",
    "import_jobs",
    "uploaded_datasets",
    "dataset_sheets",
    "column_profiles",
    "column_relationship_candidates",
    "schema_versions",
    "mapping_profiles",
    "field_mappings",
    "import_previews",
    "import_preview_rows",
    "import_issues",
    "import_provenance",
    "relationship_resolutions",
    "relationship_links",
    "mapping_assist_runs",
    "mapping_assist_suggestions",
}

OPERATIONAL_TABLES = {
    "employees",
    "hr_requests",
    "vendors",
    "vendor_tickets",
    "expense_claims",
    "approvals",
    "clients",
    "client_tickets",
    "meetings",
    "feedback",
    "invoices",
    "payments",
}

EXCLUDED_TABLES = {
    "departments",
    "principals",
    "workspace_memberships",
}


def _revision():
    spec = importlib.util.spec_from_file_location("revision_0001", REVISION_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_metadata_contains_the_registered_tables():
    names = set(Base.metadata.tables)

    assert names == METADATA_TABLES | OPERATIONAL_TABLES
    assert names.isdisjoint(EXCLUDED_TABLES)


def test_column_profiles_store_the_profiler_stats():
    columns = set(Base.metadata.tables["column_profiles"].columns.keys())

    assert {
        "source_name",
        "ordinal",
        "inferred_type",
        "null_count",
        "null_ratio",
        "distinct_count",
        "distinct_ratio",
        "min_value",
        "max_value",
        "date_formats",
        "currencies",
        "sample_values",
        "pattern_tags",
    } <= columns
    table = Base.metadata.tables["column_profiles"]
    assert table.c.date_formats.type.__class__.__name__ == "JSONB"
    assert table.c.currencies.type.__class__.__name__ == "JSONB"


def test_relationship_candidates_are_hints_between_sheets():
    table = Base.metadata.tables["column_relationship_candidates"]
    referred = {fk.column.table.name for fk in table.foreign_keys}

    assert referred == {"dataset_sheets"}
    assert {member.value for member in CandidateKind} == {"identifier_reference"}
    assert "not foreign keys" in (table.comment or "")


def test_one_committing_job_is_allowed_per_workspace():
    table = Base.metadata.tables["import_jobs"]
    partial = next(
        index
        for index in table.indexes
        if index.name == "uq_import_jobs_one_committing_per_workspace"
    )

    assert partial.unique
    assert "committing" in str(partial.dialect_options["postgresql"]["where"])
    assert ImportJobStatus.COMMITTING.value == "committing"
    assert ImportJobStatus.NEEDS_REVIEW.value == "needs_review"
    assert table.c.allow_partial.nullable is False


def test_provenance_records_an_operational_id_without_a_foreign_key():
    table = Base.metadata.tables["import_provenance"]

    assert not table.c.canonical_row_id.foreign_keys
    assert {fk.column.table.name for fk in table.foreign_keys} == {
        "import_jobs",
        "import_previews",
        "mapping_profiles",
        "relationship_resolutions",
    }
    assert {member.value for member in ProvenanceAction} == {"insert", "update", "unchanged"}


def test_field_dispositions_match_the_mapping_contract():
    assert {member.value for member in FieldDisposition} == {member.value for member in Disposition}


ADDED_CONSTRAINTS = (
    "uq_mapping_profiles_id_workspace",
    "fk_import_jobs_profile_workspace_mapping_profiles",
    "uq_dataset_sheets_id_dataset",
    "fk_column_relationship_candidates_left_sheet_dataset",
    "fk_column_relationship_candidates_right_sheet_dataset",
    "uq_column_relationship_candidates_columns",
)

ADDED_INDEXES = (
    "ix_column_relationship_candidates_dataset_id",
    "ix_import_issues_job_severity",
)

REPLACED_BY_0005 = ("ix_import_preview_rows_preview_sheet_row",)

REVISION_0002_PATH = BACKEND_ROOT / "alembic" / "versions" / "0002_workspace_dataset_constraints.py"


REVISION_0004_PATH = BACKEND_ROOT / "alembic" / "versions" / "0004_relationship_resolution.py"


REVISION_0005_PATH = BACKEND_ROOT / "alembic" / "versions" / "0005_operational_import.py"


REVISION_0006_PATH = BACKEND_ROOT / "alembic" / "versions" / "0006_mapping_assist.py"


def _revision_0006():
    spec = importlib.util.spec_from_file_location("revision_0006", REVISION_0006_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _revision_0005():
    spec = importlib.util.spec_from_file_location("revision_0005", REVISION_0005_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _revision_0004():
    spec = importlib.util.spec_from_file_location("revision_0004", REVISION_0004_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _revision_0002():
    spec = importlib.util.spec_from_file_location("revision_0002", REVISION_0002_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_models_declare_workspace_and_dataset_constraints():
    rendered = "\n".join(upgrade_statements())
    profiles = Base.metadata.tables["mapping_profiles"]
    jobs = Base.metadata.tables["import_jobs"]
    sheets = Base.metadata.tables["dataset_sheets"]
    candidates = Base.metadata.tables["column_relationship_candidates"]

    assert "uq_mapping_profiles_id_workspace" in {item.name for item in profiles.constraints}
    assert "uq_dataset_sheets_id_dataset" in {item.name for item in sheets.constraints}
    assert "fk_import_jobs_profile_workspace_mapping_profiles" in {
        item.name for item in jobs.foreign_key_constraints
    }
    assert {item.name for item in candidates.foreign_key_constraints} >= {
        "fk_column_relationship_candidates_left_sheet_dataset",
        "fk_column_relationship_candidates_right_sheet_dataset",
    }
    assert candidates.c.dataset_id.nullable is False
    for name in (*ADDED_CONSTRAINTS, *ADDED_INDEXES):
        assert name in rendered


def test_checked_in_migration_matches_the_metadata_ddl():
    revision = _revision()
    follow_up = _revision_0002()
    source = REVISION_PATH.read_text(encoding="utf-8")
    rendered = "\n".join(upgrade_statements())
    downgraded = "\n".join(downgrade_statements())

    assert "create_all" not in source
    assert "schema_versions rows are immutable" in source
    joined = "\n".join(revision.UPGRADE_STATEMENTS)
    baseline_tables = METADATA_TABLES - {
        "relationship_resolutions",
        "relationship_links",
        "mapping_assist_runs",
        "mapping_assist_suggestions",
    }
    for name in baseline_tables:
        assert f"CREATE TABLE {name} " in joined or f"CREATE TABLE {name}(" in joined
    follow_up_0004 = _revision_0004()
    revision_0004_sql = "\n".join(follow_up_0004.UPGRADE_STATEMENTS)
    assert follow_up_0004.revision == "0004_relationship_resolution"
    assert len(follow_up_0004.revision) <= 32
    assert follow_up_0004.down_revision == "0003_profile_structure"
    for name in ("relationship_resolutions", "relationship_links"):
        assert f"CREATE TABLE {name} " in revision_0004_sql or f"CREATE TABLE {name}(" in revision_0004_sql
        assert name in rendered
    assert "uq_relationship_resolutions_identity" in revision_0004_sql
    assert "fk_import_issues_resolution_ownership" in revision_0004_sql
    for name in EXCLUDED_TABLES:
        assert name not in joined
        assert name not in rendered
        assert name not in downgraded
    follow_up_0005 = _revision_0005()
    revision_0005_sql = "\n".join(follow_up_0005.UPGRADE_STATEMENTS)
    assert follow_up_0005.revision == "0005_operational_import"
    assert len(follow_up_0005.revision) <= 32
    assert follow_up_0005.down_revision == "0004_relationship_resolution"
    for name in OPERATIONAL_TABLES:
        assert name not in joined
        assert f"CREATE TABLE {name}" in revision_0005_sql
        assert name in rendered
    assert "WHERE status = 'committing'" in joined
    assert "date_formats JSONB" in joined
    assert follow_up.revision == "0002_isolation_constraints"
    assert len(follow_up.revision) <= 32
    assert follow_up.down_revision == "0001_ingestion_metadata"
    follow_up_sql = "\n".join(follow_up.UPGRADE_STATEMENTS)
    for name in (*ADDED_CONSTRAINTS, *ADDED_INDEXES, *REPLACED_BY_0005):
        assert name not in source
        assert name in follow_up_sql
    for name in (*ADDED_CONSTRAINTS, *ADDED_INDEXES):
        assert name in rendered
    assert "uq_import_preview_rows_preview_sheet_row" in rendered
    assert "ix_import_preview_rows_preview_sheet_row" not in rendered
    revision_0006 = _revision_0006()
    upgrade_0006 = "\n".join(revision_0006.UPGRADE_STATEMENTS)
    downgrade_0006 = "\n".join(revision_0006.DOWNGRADE_STATEMENTS)
    assert revision_0006.revision == "0006_mapping_assist"
    assert len(revision_0006.revision) <= 32
    assert revision_0006.down_revision == "0005_operational_import"
    assert "CREATE TABLE mapping_assist_runs" in upgrade_0006
    assert "CREATE TABLE mapping_assist_suggestions" in upgrade_0006
    assert "pg_trigger_depth()" in upgrade_0006
    assert "UPDATE field_mappings" not in upgrade_0006
    assert "UPDATE mapping_assist_runs SET" not in upgrade_0006
    assert "DROP TABLE IF EXISTS mapping_assist_runs" in downgrade_0006
    assert "DROP TABLE IF EXISTS mapping_assist_suggestions" in downgrade_0006
    assert "field_mappings" not in downgrade_0006
