"""The retrieval statement is workspace-scoped before it reaches the database."""

from uuid import uuid4

from sqlalchemy.dialects import postgresql

from relay.knowledge.retrieve import RetrievalFilter, lexical_statement, retrieval_statement


def test_retrieval_sql_is_limited_to_the_requested_workspace():
    workspace_id = uuid4()
    statement = retrieval_statement(workspace_id, [0.0, 1.0], limit=4)
    sql = str(statement.compile(dialect=postgresql.dialect()))

    assert "workspace_id" in sql
    assert "<=>" in sql
    assert "documents.status" in sql
    assert str(workspace_id) not in sql


def test_metadata_filters_do_not_replace_the_workspace_predicate():
    workspace_id = uuid4()
    document_id = uuid4()
    statement = retrieval_statement(
        workspace_id,
        [0.0, 1.0],
        limit=4,
        filters=RetrievalFilter(document_ids=(document_id,), content_types=("text/markdown",), section="Expenses", page=2),
    )
    sql = str(statement.compile(dialect=postgresql.dialect(), compile_kwargs={"literal_binds": False}))

    assert "workspace_id" in sql
    assert "documents.status" in sql
    assert str(workspace_id) not in sql
    assert str(document_id) not in sql


def test_keyword_sql_keeps_the_workspace_predicate():
    workspace_id = uuid4()
    statement = lexical_statement(workspace_id, "notice | deadline", limit=5)
    sql = str(statement.compile(dialect=postgresql.dialect()))

    assert "workspace_id" in sql
    assert "documents.status" in sql
    assert "to_tsvector" in sql
    assert str(workspace_id) not in sql
