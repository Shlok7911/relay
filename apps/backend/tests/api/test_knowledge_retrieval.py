"""The retrieval statement is workspace-scoped before it reaches the database."""

from uuid import uuid4

from sqlalchemy.dialects import postgresql

from relay.knowledge.retrieve import retrieval_statement


def test_retrieval_sql_is_limited_to_the_requested_workspace():
    workspace_id = uuid4()
    statement = retrieval_statement(workspace_id, [0.0, 1.0], limit=4)
    sql = str(statement.compile(dialect=postgresql.dialect()))

    assert "workspace_id" in sql
    assert "<=>" in sql
    assert "documents.status" in sql
    assert str(workspace_id) not in sql
