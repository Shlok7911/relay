"""Database rules that SQLAlchemy metadata does not express."""

SCHEMA_VERSIONS_IMMUTABILITY = """
CREATE FUNCTION relay_reject_schema_version_mutation()
RETURNS trigger
LANGUAGE plpgsql
AS $$
BEGIN
    RAISE EXCEPTION 'schema_versions rows are immutable';
END;
$$
""".strip()

SCHEMA_VERSIONS_IMMUTABILITY_TRIGGER = """
CREATE TRIGGER schema_versions_immutable
BEFORE UPDATE OR DELETE ON schema_versions
FOR EACH ROW
EXECUTE FUNCTION relay_reject_schema_version_mutation()
""".strip()

SCHEMA_VERSIONS_IMMUTABILITY_DROP = """
DROP TRIGGER IF EXISTS schema_versions_immutable ON schema_versions
""".strip()

SCHEMA_VERSIONS_FUNCTION_DROP = """
DROP FUNCTION IF EXISTS relay_reject_schema_version_mutation()
""".strip()

COMMITTED_JOB_FUNCTION = """
CREATE FUNCTION relay_reject_committed_job_mutation()
RETURNS trigger
LANGUAGE plpgsql
AS $$
BEGIN
    IF OLD.status = 'committed' AND TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'committed import jobs cannot be deleted';
    END IF;
    IF OLD.status = 'committed' AND TG_OP = 'UPDATE' AND (
        NEW.status IS DISTINCT FROM OLD.status
        OR NEW.mapping_revision IS DISTINCT FROM OLD.mapping_revision
        OR NEW.mapping_profile_id IS DISTINCT FROM OLD.mapping_profile_id
        OR NEW.workspace_id IS DISTINCT FROM OLD.workspace_id
        OR NEW.allow_partial IS DISTINCT FROM OLD.allow_partial
        OR NEW.sha256 IS DISTINCT FROM OLD.sha256
        OR NEW.filename IS DISTINCT FROM OLD.filename
    ) THEN
        RAISE EXCEPTION 'committed import jobs cannot be modified';
    END IF;
    IF TG_OP = 'DELETE' THEN
        RETURN OLD;
    END IF;
    RETURN NEW;
END;
$$
""".strip()

COMMITTED_JOB_TRIGGER = """
CREATE TRIGGER import_jobs_committed_immutable
BEFORE UPDATE OR DELETE ON import_jobs
FOR EACH ROW
EXECUTE FUNCTION relay_reject_committed_job_mutation()
""".strip()

PROVENANCE_FUNCTION = """
CREATE FUNCTION relay_reject_provenance_mutation()
RETURNS trigger
LANGUAGE plpgsql
AS $$
BEGIN
    RAISE EXCEPTION 'import provenance rows are immutable';
END;
$$
""".strip()

PROVENANCE_TRIGGER = """
CREATE TRIGGER import_provenance_immutable
BEFORE UPDATE OR DELETE ON import_provenance
FOR EACH ROW
EXECUTE FUNCTION relay_reject_provenance_mutation()
""".strip()

PREVIEW_FUNCTION = """
CREATE FUNCTION relay_reject_committed_preview_mutation()
RETURNS trigger
LANGUAGE plpgsql
AS $$
DECLARE
    parent_job uuid;
    parent_status varchar;
BEGIN
    IF TG_TABLE_NAME = 'import_preview_rows' THEN
        SELECT job_id INTO parent_job FROM import_previews WHERE id = OLD.preview_id;
    ELSE
        parent_job := OLD.job_id;
    END IF;
    SELECT status INTO parent_status FROM import_jobs WHERE id = parent_job;
    IF parent_status = 'committed' THEN
        RAISE EXCEPTION 'committed import previews are immutable';
    END IF;
    RETURN OLD;
END;
$$
""".strip()

PREVIEW_HEADER_TRIGGER = """
CREATE TRIGGER import_previews_committed_immutable
BEFORE UPDATE OR DELETE ON import_previews
FOR EACH ROW
EXECUTE FUNCTION relay_reject_committed_preview_mutation()
""".strip()

PREVIEW_ROW_TRIGGER = """
CREATE TRIGGER import_preview_rows_committed_immutable
BEFORE UPDATE OR DELETE ON import_preview_rows
FOR EACH ROW
EXECUTE FUNCTION relay_reject_committed_preview_mutation()
""".strip()

INGESTION_INVALIDATION_FUNCTION = """
CREATE FUNCTION relay_invalidate_ingestion_issues()
RETURNS trigger
LANGUAGE plpgsql
AS $$
BEGIN
    DELETE FROM import_issues
    WHERE job_id = OLD.job_id
      AND origin = 'ingestion'
      AND (
          mapping_revision = OLD.mapping_revision
          OR mapping_revision IS NULL
      );
    RETURN OLD;
END;
$$
""".strip()

RESOLUTION_INVALIDATION_TRIGGER = """
CREATE TRIGGER relationship_resolutions_invalidate_ingestion
AFTER DELETE ON relationship_resolutions
FOR EACH ROW
EXECUTE FUNCTION relay_invalidate_ingestion_issues()
""".strip()

PREVIEW_INVALIDATION_TRIGGER = """
CREATE TRIGGER import_previews_invalidate_ingestion
AFTER DELETE ON import_previews
FOR EACH ROW
EXECUTE FUNCTION relay_invalidate_ingestion_issues()
""".strip()

M7_TRIGGER_FUNCTIONS = (
    COMMITTED_JOB_FUNCTION,
    PROVENANCE_FUNCTION,
    PREVIEW_FUNCTION,
    INGESTION_INVALIDATION_FUNCTION,
)

M7_TRIGGERS = (
    COMMITTED_JOB_TRIGGER,
    PROVENANCE_TRIGGER,
    PREVIEW_HEADER_TRIGGER,
    PREVIEW_ROW_TRIGGER,
    RESOLUTION_INVALIDATION_TRIGGER,
    PREVIEW_INVALIDATION_TRIGGER,
)

M7_TRIGGER_DROPS = (
    "DROP TRIGGER IF EXISTS import_previews_invalidate_ingestion ON import_previews",
    "DROP TRIGGER IF EXISTS relationship_resolutions_invalidate_ingestion ON relationship_resolutions",
    "DROP TRIGGER IF EXISTS import_preview_rows_committed_immutable ON import_preview_rows",
    "DROP TRIGGER IF EXISTS import_previews_committed_immutable ON import_previews",
    "DROP TRIGGER IF EXISTS import_provenance_immutable ON import_provenance",
    "DROP TRIGGER IF EXISTS import_jobs_committed_immutable ON import_jobs",
)

M7_FUNCTION_DROPS = (
    "DROP FUNCTION IF EXISTS relay_invalidate_ingestion_issues()",
    "DROP FUNCTION IF EXISTS relay_reject_committed_preview_mutation()",
    "DROP FUNCTION IF EXISTS relay_reject_provenance_mutation()",
    "DROP FUNCTION IF EXISTS relay_reject_committed_job_mutation()",
)

MAPPING_ASSIST_FUNCTION = """
CREATE FUNCTION relay_reject_mapping_assist_mutation()
RETURNS trigger
LANGUAGE plpgsql
AS $$
BEGIN
    IF TG_OP = 'UPDATE' THEN
        RAISE EXCEPTION 'mapping assist rows are append-only';
    END IF;
    IF TG_OP = 'DELETE' AND pg_trigger_depth() = 1 THEN
        RAISE EXCEPTION 'mapping assist rows cannot be deleted directly';
    END IF;
    IF TG_OP = 'DELETE' THEN
        RETURN OLD;
    END IF;
    RETURN NEW;
END;
$$
""".strip()

MAPPING_ASSIST_RUN_TRIGGER = """
CREATE TRIGGER mapping_assist_runs_append_only
BEFORE UPDATE OR DELETE ON mapping_assist_runs
FOR EACH ROW
EXECUTE FUNCTION relay_reject_mapping_assist_mutation()
""".strip()

MAPPING_ASSIST_SUGGESTION_TRIGGER = """
CREATE TRIGGER mapping_assist_suggestions_append_only
BEFORE UPDATE OR DELETE ON mapping_assist_suggestions
FOR EACH ROW
EXECUTE FUNCTION relay_reject_mapping_assist_mutation()
""".strip()

MAPPING_ASSIST_TRIGGER_DROPS = (
    "DROP TRIGGER IF EXISTS mapping_assist_suggestions_append_only ON mapping_assist_suggestions",
    "DROP TRIGGER IF EXISTS mapping_assist_runs_append_only ON mapping_assist_runs",
)

MAPPING_ASSIST_FUNCTION_DROP = "DROP FUNCTION IF EXISTS relay_reject_mapping_assist_mutation()"
