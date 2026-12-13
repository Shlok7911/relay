"""Store workspace documents and pgvector chunks.

Revision ID: 0008_knowledge_documents
Revises: 0007_relationship_definitions
Create Date: 2026-12-13

The vector column matches ``EMBEDDING_DIMENSIONS`` in the knowledge model.
Upgrade creates the extension in public so later statements can find the type
when the search path is a temporary schema.
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0008_knowledge_documents"
down_revision: str | Sequence[str] | None = "0007_relationship_definitions"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

UPGRADE_STATEMENTS: tuple[str, ...] = (
    "CREATE EXTENSION IF NOT EXISTS vector WITH SCHEMA public",
    """CREATE TABLE documents (
	id UUID NOT NULL, 
	workspace_id UUID NOT NULL, 
	filename VARCHAR(255) NOT NULL, 
	content_type VARCHAR(128) NOT NULL, 
	file_size BIGINT NOT NULL, 
	checksum VARCHAR(64) NOT NULL, 
	status VARCHAR(32) NOT NULL, 
	error_detail TEXT, 
	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
	updated_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
	CONSTRAINT pk_documents PRIMARY KEY (id), 
	CONSTRAINT ck_documents_status CHECK (status IN ('processing', 'ready', 'failed')), 
	CONSTRAINT ck_documents_file_size_nonnegative CHECK (file_size >= 0), 
	CONSTRAINT ck_documents_checksum_sha256 CHECK (checksum ~ '^[0-9a-f]{64}$'), 
	CONSTRAINT ck_documents_filename_present CHECK (length(btrim(filename)) > 0), 
	CONSTRAINT ck_documents_content_type_present CHECK (length(btrim(content_type)) > 0), 
	CONSTRAINT uq_documents_id_workspace UNIQUE (id, workspace_id), 
	CONSTRAINT fk_documents_workspace_id_workspaces FOREIGN KEY(workspace_id) REFERENCES workspaces (id) ON DELETE RESTRICT
)""",
    "CREATE INDEX ix_documents_workspace_id ON documents (workspace_id)",
    """CREATE TABLE document_chunks (
	id UUID NOT NULL, 
	workspace_id UUID NOT NULL, 
	document_id UUID NOT NULL, 
	chunk_index INTEGER NOT NULL, 
	content TEXT NOT NULL, 
	metadata JSONB DEFAULT jsonb_build_object() NOT NULL, 
	embedding public.vector(1536) NOT NULL, 
	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
	CONSTRAINT pk_document_chunks PRIMARY KEY (id), 
	CONSTRAINT ck_document_chunks_chunk_index_nonnegative CHECK (chunk_index >= 0), 
	CONSTRAINT ck_document_chunks_content_present CHECK (length(btrim(content)) > 0), 
	CONSTRAINT uq_document_chunks_document_chunk UNIQUE (document_id, chunk_index), 
	CONSTRAINT fk_document_chunks_document_workspace_documents FOREIGN KEY(document_id, workspace_id) REFERENCES documents (id, workspace_id) ON DELETE CASCADE
)""",
    "CREATE INDEX ix_document_chunks_workspace_id ON document_chunks (workspace_id)",
    "CREATE INDEX ix_document_chunks_embedding_hnsw ON document_chunks USING hnsw (embedding public.vector_cosine_ops) WITH (m = 16, ef_construction = 64)",
)

DOWNGRADE_STATEMENTS: tuple[str, ...] = (
    "DROP TABLE IF EXISTS document_chunks",
    "DROP TABLE IF EXISTS documents",
    "DROP EXTENSION IF EXISTS vector",
)


def upgrade() -> None:
    for statement in UPGRADE_STATEMENTS:
        op.execute(statement)


def downgrade() -> None:
    for statement in DOWNGRADE_STATEMENTS:
        op.execute(statement)
