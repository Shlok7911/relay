"""Metadata schema contract. These tests do not open a database connection."""

import importlib.util
from pathlib import Path

from sqlalchemy.dialects import postgresql
from sqlalchemy.schema import CreateIndex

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
    "import_relationship_detections",
    "import_relationship_definitions",
    "documents",
    "document_chunks",
    "chunk_embedding_spaces",
    "structured_datasets",
    "structured_dataset_versions",
    "structured_tables",
    "structured_columns",
    "structured_records",
    "structured_issues",
    "workspace_headcount_configs",
    "structured_column_corrections",
    "dataset_currency_metadata",
    "exchange_rates",
    "exchange_rate_revisions",
    "workspace_reporting_currencies",
    "fx_ingestion_runs",
    "workspace_fx_policies",
    "governed_relationships",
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


def test_relationship_definitions_declare_ownership_constraints():
    table = Base.metadata.tables["import_relationship_definitions"]
    detections = Base.metadata.tables["import_relationship_detections"]
    names = {item.name for item in table.constraints}
    detection_names = {item.name for item in detections.constraints}

    assert "uq_import_relationship_definitions_id_workspace" in names
    assert "uq_import_relationship_detections_job_revision" in detection_names
    assert "uq_import_relationship_detections_job_workspace_revision" in detection_names
    parent = next(
        item
        for item in table.foreign_key_constraints
        if item.name == "fk_import_relationship_definitions_parent_workspace"
    )
    assert parent.ondelete == "NO ACTION"
    assert parent.deferrable is True
    assert parent.initially == "DEFERRED"
    assert [(element.parent.name, element.column.name) for element in parent.elements] == [
        ("parent_definition_id", "id"),
        ("workspace_id", "workspace_id"),
    ]
    assert parent.referred_table is table
    detection_fk = next(
        item
        for item in table.foreign_key_constraints
        if item.name == "fk_import_relationship_definitions_detection_revision"
    )
    assert detection_fk.ondelete == "CASCADE"
    assert [(element.parent.name, element.column.name) for element in detection_fk.elements] == [
        ("job_id", "job_id"),
        ("workspace_id", "workspace_id"),
        ("mapping_revision", "mapping_revision"),
    ]
    job_fk = next(
        item
        for item in table.foreign_key_constraints
        if item.name == "fk_import_relationship_definitions_job_workspace_import_jobs"
    )
    assert job_fk.ondelete == "CASCADE"
    assert job_fk.elements[0].column.table.name == "import_jobs"
    indexes = {index.name: index for index in table.indexes}
    assert indexes["uq_import_relationship_definitions_fk"].unique
    assert "fk_entity IS NOT NULL" in str(
        indexes["uq_import_relationship_definitions_fk"].dialect_options["postgresql"]["where"]
    )
    undirected = indexes["uq_import_relationship_definitions_nm_undirected"]
    assert undirected.unique
    assert "role = 'many_to_many'" in str(undirected.dialect_options["postgresql"]["where"])
    rendered_index = " ".join(str(expression) for expression in undirected.expressions)
    assert "CHR(31)" not in rendered_index
    assert "LEAST(source_entity, target_entity)" in rendered_index
    assert "GREATEST(source_entity, target_entity)" in rendered_index
    assert "WHEN source_entity < target_entity THEN source_field" in rendered_index
    assert "ELSE LEAST(source_field, target_field)" in rendered_index
    assert "ELSE GREATEST(source_field, target_field)" in rendered_index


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


REVISION_0007_PATH = BACKEND_ROOT / "alembic" / "versions" / "0007_relationship_definitions.py"


REVISION_0008_PATH = BACKEND_ROOT / "alembic" / "versions" / "0008_knowledge_documents.py"


REVISION_0009_PATH = BACKEND_ROOT / "alembic" / "versions" / "0009_embedding_spaces.py"


REVISION_0010_PATH = BACKEND_ROOT / "alembic" / "versions" / "0010_structured_datasets.py"


STRUCTURED_TABLES = {
    "structured_datasets",
    "structured_dataset_versions",
    "structured_tables",
    "structured_columns",
    "structured_records",
    "structured_issues",
}


def test_structured_datasets_are_workspace_scoped():
    datasets = Base.metadata.tables["structured_datasets"]
    versions = Base.metadata.tables["structured_dataset_versions"]
    records = Base.metadata.tables["structured_records"]
    issues = Base.metadata.tables["structured_issues"]

    assert "uq_structured_datasets_id_workspace" in {item.name for item in datasets.constraints}
    dataset_fk = next(
        item
        for item in versions.foreign_key_constraints
        if item.name == "fk_structured_dataset_versions_dataset"
    )
    assert dataset_fk.ondelete == "CASCADE"
    assert [(element.parent.name, element.column.name) for element in dataset_fk.elements] == [
        ("dataset_id", "id"),
        ("workspace_id", "workspace_id"),
    ]
    record_fk = next(
        item for item in records.foreign_key_constraints if item.name == "fk_structured_records_table"
    )
    assert record_fk.ondelete == "CASCADE"
    assert "workspace_id" in records.c
    assert "source_values" in records.c
    assert records.c.source_values.type.__class__.__name__ == "JSONB"
    version_fk = next(
        item for item in issues.foreign_key_constraints if item.name == "fk_structured_issues_version"
    )
    assert [(element.parent.name, element.column.name) for element in version_fk.elements] == [
        ("version_id", "id"),
        ("workspace_id", "workspace_id"),
    ]


def _revision_0010():
    spec = importlib.util.spec_from_file_location("revision_0010", REVISION_0010_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _revision_0009():
    spec = importlib.util.spec_from_file_location("revision_0009", REVISION_0009_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _revision_0008():
    spec = importlib.util.spec_from_file_location("revision_0008", REVISION_0008_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _revision_0007():
    spec = importlib.util.spec_from_file_location("revision_0007", REVISION_0007_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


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
        "import_relationship_detections",
        "import_relationship_definitions",
        "documents",
        "document_chunks",
        "chunk_embedding_spaces",
        *STRUCTURED_TABLES,
        "workspace_headcount_configs",
        "structured_column_corrections",
        "dataset_currency_metadata",
        "exchange_rates",
        "exchange_rate_revisions",
        "workspace_reporting_currencies",
        "fx_ingestion_runs",
        "workspace_fx_policies",
        "governed_relationships",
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
    revision_0007 = _revision_0007()
    upgrade_0007 = "\n".join(revision_0007.UPGRADE_STATEMENTS)
    downgrade_0007 = "\n".join(revision_0007.DOWNGRADE_STATEMENTS)
    assert revision_0007.revision == "0007_relationship_definitions"
    assert len(revision_0007.revision) <= 32
    assert revision_0007.down_revision == "0006_mapping_assist"
    assert "CREATE TABLE import_relationship_detections" in upgrade_0007
    assert "CREATE TABLE import_relationship_definitions" in upgrade_0007
    assert upgrade_0007.index("uq_import_relationship_definitions_id_workspace") < upgrade_0007.index(
        "fk_import_relationship_definitions_parent_workspace"
    )
    assert "ON DELETE NO ACTION DEFERRABLE INITIALLY DEFERRED" in upgrade_0007
    assert "ON DELETE CASCADE" not in upgrade_0007.split("fk_import_relationship_definitions_parent_workspace")[1][:80]
    assert "uq_import_relationship_definitions_fk" in upgrade_0007
    assert "uq_import_relationship_definitions_nm_undirected" in upgrade_0007
    compiled_undirected = str(
        CreateIndex(
            next(
                index
                for index in Base.metadata.tables["import_relationship_definitions"].indexes
                if index.name == "uq_import_relationship_definitions_nm_undirected"
            )
        ).compile(dialect=postgresql.dialect())
    ).strip()
    assert compiled_undirected in upgrade_0007
    assert "CHR(31)" not in upgrade_0007
    assert "LEAST(source_entity, target_entity)" in upgrade_0007
    assert "GREATEST(source_entity, target_entity)" in upgrade_0007
    assert "ELSE LEAST(source_field, target_field)" in upgrade_0007
    assert "ELSE GREATEST(source_field, target_field)" in upgrade_0007
    assert "import_relationship_detections" in rendered
    assert "import_relationship_definitions" in rendered
    assert "DROP TABLE IF EXISTS import_relationship_definitions" in downgrade_0007
    assert "DROP TABLE IF EXISTS import_relationship_detections" in downgrade_0007
    assert "relationship_links" not in downgrade_0007
    assert "relationship_resolutions" not in downgrade_0007
    revision_0008 = _revision_0008()
    upgrade_0008 = "\n".join(revision_0008.UPGRADE_STATEMENTS)
    downgrade_0008 = "\n".join(revision_0008.DOWNGRADE_STATEMENTS)
    assert revision_0008.revision == "0008_knowledge_documents"
    assert len(revision_0008.revision) <= 32
    assert revision_0008.down_revision == "0007_relationship_definitions"
    assert "CREATE EXTENSION IF NOT EXISTS vector" in upgrade_0008
    assert "CREATE TABLE documents" in upgrade_0008
    assert "CREATE TABLE document_chunks" in upgrade_0008
    assert "public.vector(1536)" in upgrade_0008
    assert "documents" in rendered
    assert "document_chunks" in rendered
    assert "DROP TABLE IF EXISTS document_chunks" in downgrade_0008
    assert "DROP TABLE IF EXISTS documents" in downgrade_0008
    assert "import_jobs" not in downgrade_0008
    revision_0009 = _revision_0009()
    upgrade_0009 = "\n".join(revision_0009.UPGRADE_STATEMENTS)
    downgrade_0009 = "\n".join(revision_0009.DOWNGRADE_STATEMENTS)
    assert revision_0009.revision == "0009_embedding_spaces"
    assert len(revision_0009.revision) <= 32
    assert revision_0009.down_revision == "0008_knowledge_documents"
    assert "ALTER COLUMN embedding DROP NOT NULL" in upgrade_0009
    assert "ADD COLUMN embedding_384 public.vector(384)" in upgrade_0009
    assert "public.vector(1536)" not in upgrade_0009
    assert "CREATE TABLE chunk_embedding_spaces" in upgrade_0009
    assert "WHERE embedding IS NOT NULL" in upgrade_0009
    assert "DROP TABLE document_chunks" not in upgrade_0009
    assert "DROP TABLE documents" not in upgrade_0009
    assert "cannot downgrade while chunks exist only in the 384-dimensional embedding space" in downgrade_0009
    assert "DROP COLUMN IF EXISTS embedding_384" in downgrade_0009
    assert "DROP TABLE IF EXISTS documents" not in downgrade_0009
    assert "DROP TABLE IF EXISTS document_chunks" not in downgrade_0009
    assert "chunk_embedding_spaces" in rendered
    assert "embedding_384" in rendered
    revision_0010 = _revision_0010()
    upgrade_0010 = "\n".join(revision_0010.UPGRADE_STATEMENTS)
    downgrade_0010 = "\n".join(revision_0010.DOWNGRADE_STATEMENTS)
    assert revision_0010.revision == "0010_structured_datasets"
    assert len(revision_0010.revision) <= 32
    assert revision_0010.down_revision == "0009_embedding_spaces"
    for name in STRUCTURED_TABLES:
        assert f"CREATE TABLE {name}" in upgrade_0010
        assert name in rendered
        assert f"DROP TABLE IF EXISTS {name}" in downgrade_0010
    assert "documents" not in downgrade_0010
    assert "import_jobs" not in downgrade_0010
    assert "JSONB" in upgrade_0010
    assert "uq_structured_dataset_versions_current" in upgrade_0010
    assert "fk_structured_dataset_versions_dataset" in upgrade_0010


REVISION_0011_PATH = BACKEND_ROOT / "alembic" / "versions" / "0011_workspace_governance.py"

GOVERNANCE_TABLES = {
    "workspace_headcount_configs",
    "structured_column_corrections",
    "dataset_currency_metadata",
}


def _revision_0011():
    spec = importlib.util.spec_from_file_location("revision_0011", REVISION_0011_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_revision_0011_governance_tables_are_workspace_scoped():
    revision_0011 = _revision_0011()
    upgrade_0011 = "\n".join(revision_0011.UPGRADE_STATEMENTS)
    downgrade_0011 = "\n".join(revision_0011.DOWNGRADE_STATEMENTS)
    assert revision_0011.revision == "0011_workspace_governance"
    assert len(revision_0011.revision) <= 32
    assert revision_0011.down_revision == "0010_structured_datasets"
    rendered = "\n".join(upgrade_statements())
    for name in GOVERNANCE_TABLES:
        assert f"CREATE TABLE {name}" in upgrade_0011
        assert name in rendered
        assert f"DROP TABLE IF EXISTS {name}" in downgrade_0011
        table = Base.metadata.tables[name]
        assert "workspace_id" in table.c
    assert "structured_datasets" not in downgrade_0011
    assert "ON DELETE SET NULL (headcount_dataset_id)" in upgrade_0011


REVISION_0012_PATH = BACKEND_ROOT / "alembic" / "versions" / "0012_fx_reporting.py"

FX_TABLES = {
    "exchange_rates",
    "exchange_rate_revisions",
    "workspace_reporting_currencies",
}


def _revision_0012():
    spec = importlib.util.spec_from_file_location("revision_0012", REVISION_0012_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_revision_0012_fx_tables():
    revision_0012 = _revision_0012()
    upgrade_0012 = "\n".join(revision_0012.UPGRADE_STATEMENTS)
    downgrade_0012 = "\n".join(revision_0012.DOWNGRADE_STATEMENTS)
    assert revision_0012.revision == "0012_fx_reporting"
    assert len(revision_0012.revision) <= 32
    assert revision_0012.down_revision == "0011_workspace_governance"
    rendered = "\n".join(upgrade_statements())
    for name in FX_TABLES:
        assert f"CREATE TABLE {name}" in upgrade_0012
        assert name in rendered
        assert f"DROP TABLE IF EXISTS {name}" in downgrade_0012
    assert "uq_exchange_rates_pair_date_provider" in upgrade_0012
    assert "ck_exchange_rates_rate_positive" in upgrade_0012
    assert "workspace_headcount_configs" not in downgrade_0012
    assert "workspace_id" in Base.metadata.tables["workspace_reporting_currencies"].c


REVISION_0013_PATH = BACKEND_ROOT / "alembic" / "versions" / "0013_fx_provider_gov.py"


def _revision_0013():
    spec = importlib.util.spec_from_file_location("revision_0013", REVISION_0013_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_revision_0013_fx_governance_tables():
    revision_0013 = _revision_0013()
    upgrade_0013 = "\n".join(revision_0013.UPGRADE_STATEMENTS)
    downgrade_0013 = "\n".join(revision_0013.DOWNGRADE_STATEMENTS)
    assert revision_0013.revision == "0013_fx_provider_gov"
    assert len(revision_0013.revision) <= 32
    assert revision_0013.down_revision == "0012_fx_reporting"
    for name in ("fx_ingestion_runs", "workspace_fx_policies"):
        assert f"CREATE TABLE {name}" in upgrade_0013
        assert f"DROP TABLE IF EXISTS {name}" in downgrade_0013
        assert name in Base.metadata.tables
    assert "ck_fx_ingestion_runs_status_known" in upgrade_0013
    assert "workspace_id" in Base.metadata.tables["workspace_fx_policies"].c
    assert "exchange_rates" not in downgrade_0013


REVISION_0014_PATH = BACKEND_ROOT / "alembic" / "versions" / "0014_fx_valuation.py"


def _revision_0014():
    spec = importlib.util.spec_from_file_location("revision_0014", REVISION_0014_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_revision_0014_fx_valuation_is_additive():
    revision_0014 = _revision_0014()
    upgrade_0014 = "\n".join(revision_0014.UPGRADE_STATEMENTS)
    downgrade_0014 = "\n".join(revision_0014.DOWNGRADE_STATEMENTS)
    assert revision_0014.revision == "0014_fx_valuation"
    assert len(revision_0014.revision) <= 32
    assert revision_0014.down_revision == "0013_fx_provider_gov"
    assert "ADD COLUMN default_valuation_purpose" in upgrade_0014
    assert "ck_exchange_rates_rate_type_known" in upgrade_0014
    assert "ck_workspace_fx_policies_valuation_purpose_known" in upgrade_0014
    assert "DROP TABLE" not in upgrade_0014
    assert "exchange_rates" not in downgrade_0014.lower() or "DROP TABLE" not in downgrade_0014
    assert "DROP COLUMN IF EXISTS default_valuation_purpose" in downgrade_0014
    assert "default_valuation_purpose" in Base.metadata.tables["workspace_fx_policies"].c
    assert "accounting_configured" in Base.metadata.tables["workspace_fx_policies"].c


REVISION_0015_PATH = BACKEND_ROOT / "alembic" / "versions" / "0015_governed_relationships.py"


def _revision_0015():
    spec = importlib.util.spec_from_file_location("revision_0015", REVISION_0015_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_revision_0015_relationships_are_additive():
    revision_0015 = _revision_0015()
    upgrade_0015 = "\n".join(revision_0015.UPGRADE_STATEMENTS)
    downgrade_0015 = "\n".join(revision_0015.DOWNGRADE_STATEMENTS)
    assert revision_0015.revision == "0015_governed_relationships"
    assert len(revision_0015.revision) <= 32
    assert revision_0015.down_revision == "0014_fx_valuation"
    assert "CREATE TABLE governed_relationships" in upgrade_0015
    assert "DROP TABLE IF EXISTS governed_relationships" in downgrade_0015
    assert "structured_datasets" not in downgrade_0015
    assert "approval_status" in upgrade_0015
    table = Base.metadata.tables["governed_relationships"]
    assert "workspace_id" in table.c
    assert "safe_for_execution" in table.c
