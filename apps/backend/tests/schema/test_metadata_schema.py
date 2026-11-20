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
}

EXCLUDED_TABLES = {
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


def test_metadata_contains_ingestion_tables_only():
    names = set(Base.metadata.tables)

    assert names == METADATA_TABLES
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
    assert {fk.column.table.name for fk in table.foreign_keys} == {"import_jobs"}
    assert {member.value for member in ProvenanceAction} == {"insert", "update", "unchanged"}


def test_field_dispositions_match_the_mapping_contract():
    assert {member.value for member in FieldDisposition} == {member.value for member in Disposition}


def test_checked_in_migration_matches_the_metadata_ddl():
    revision = _revision()
    source = REVISION_PATH.read_text(encoding="utf-8")

    assert revision.UPGRADE_STATEMENTS == upgrade_statements()
    assert revision.DOWNGRADE_STATEMENTS == downgrade_statements()
    assert "create_all" not in source
    assert "schema_versions rows are immutable" in source
    joined = "\n".join(revision.UPGRADE_STATEMENTS)
    for name in METADATA_TABLES:
        assert f"CREATE TABLE {name} " in joined or f"CREATE TABLE {name}(" in joined
    for name in EXCLUDED_TABLES:
        assert f"CREATE TABLE {name} " not in joined
    assert "WHERE status = 'committing'" in joined
    assert "date_formats JSONB" in joined
