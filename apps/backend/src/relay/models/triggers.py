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
