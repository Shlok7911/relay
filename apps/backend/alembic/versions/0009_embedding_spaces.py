"""Add a 384-dimensional embedding space beside the existing 1536-dimensional column.

Revision ID: 0009_embedding_spaces
Revises: 0008_knowledge_documents
Create Date: 2026-12-13

The ``embedding`` column stays ``public.vector(1536)``. Its type is not
changed and its values are not rewritten. Nullability is relaxed so a chunk
can live only in the new 384-dimensional column. Existing rows keep their
1536-dimensional vectors and gain a ``chunk_embedding_spaces`` row with
configuration version ``legacy``.

Downgrade drops the 384-dimensional column and the space registry, then
restores the NOT NULL constraint. It refuses to run when any chunk has no
1536-dimensional vector, so those documents are not deleted.

Procedure:
1. Upgrade to this revision.
2. Set RAG_EMBEDDING_PROVIDER, RAG_EMBEDDING_MODEL, RAG_EMBEDDING_DIMENSIONS,
   and RAG_EMBEDDING_VERSION to the target space.
3. Re-embed the workspace. Re-embedding keeps document rows, chunk text, and
   the other width's vectors.
4. Retrieve only after the target space is recorded. Do not search two models
   in one width.
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0009_embedding_spaces"
down_revision: str | Sequence[str] | None = "0008_knowledge_documents"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

UPGRADE_STATEMENTS: tuple[str, ...] = (
    "ALTER TABLE document_chunks ADD CONSTRAINT uq_document_chunks_id_workspace UNIQUE (id, workspace_id)",
    "ALTER TABLE document_chunks ALTER COLUMN embedding DROP NOT NULL",
    "ALTER TABLE document_chunks ADD COLUMN embedding_384 public.vector(384)",
    "ALTER TABLE document_chunks ADD CONSTRAINT ck_document_chunks_embedding_present CHECK (embedding IS NOT NULL OR embedding_384 IS NOT NULL)",
    """CREATE TABLE chunk_embedding_spaces (
	chunk_id UUID NOT NULL,
	dimensions INTEGER NOT NULL,
	workspace_id UUID NOT NULL,
	provider VARCHAR(64) NOT NULL,
	model VARCHAR(256) NOT NULL,
	config_version VARCHAR(64) NOT NULL,
	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
	CONSTRAINT pk_chunk_embedding_spaces PRIMARY KEY (chunk_id, dimensions),
	CONSTRAINT ck_chunk_embedding_spaces_dimensions_supported CHECK (dimensions IN (384, 1536)),
	CONSTRAINT ck_chunk_embedding_spaces_provider_present CHECK (length(btrim(provider)) > 0),
	CONSTRAINT ck_chunk_embedding_spaces_model_present CHECK (length(btrim(model)) > 0),
	CONSTRAINT ck_chunk_embedding_spaces_version_present CHECK (length(btrim(config_version)) > 0),
	CONSTRAINT fk_chunk_embedding_spaces_chunk_workspace FOREIGN KEY(chunk_id, workspace_id) REFERENCES document_chunks (id, workspace_id) ON DELETE CASCADE
)""",
    "CREATE INDEX ix_chunk_embedding_spaces_workspace_identity ON chunk_embedding_spaces (workspace_id, provider, model, dimensions, config_version)",
    """INSERT INTO chunk_embedding_spaces (chunk_id, dimensions, workspace_id, provider, model, config_version)
SELECT
	id,
	1536,
	workspace_id,
	left(COALESCE(NULLIF(btrim(metadata->>'embedding_provider'), ''), 'legacy'), 64),
	left(COALESCE(NULLIF(btrim(metadata->>'embedding_model'), ''), 'legacy-1536'), 256),
	'legacy'
FROM document_chunks
WHERE embedding IS NOT NULL""",
    "CREATE INDEX ix_document_chunks_embedding_384_hnsw ON document_chunks USING hnsw (embedding_384 public.vector_cosine_ops) WITH (m = 16, ef_construction = 64) WHERE embedding_384 IS NOT NULL",
)

DOWNGRADE_STATEMENTS: tuple[str, ...] = (
    """DO $$
BEGIN
	IF EXISTS (SELECT 1 FROM document_chunks WHERE embedding IS NULL) THEN
		RAISE EXCEPTION 'cannot downgrade while chunks exist only in the 384-dimensional embedding space';
	END IF;
END $$""",
    "DROP INDEX IF EXISTS ix_document_chunks_embedding_384_hnsw",
    "DROP TABLE IF EXISTS chunk_embedding_spaces",
    "ALTER TABLE document_chunks DROP CONSTRAINT IF EXISTS ck_document_chunks_embedding_present",
    "ALTER TABLE document_chunks DROP COLUMN IF EXISTS embedding_384",
    "ALTER TABLE document_chunks ALTER COLUMN embedding SET NOT NULL",
    "ALTER TABLE document_chunks DROP CONSTRAINT IF EXISTS uq_document_chunks_id_workspace",
)


def upgrade() -> None:
    for statement in UPGRADE_STATEMENTS:
        op.execute(statement)


def downgrade() -> None:
    for statement in DOWNGRADE_STATEMENTS:
        op.execute(statement)
