"""Render ingestion-metadata DDL from the SQLAlchemy models.

Alembic revision ``0001`` stores a copy of this output. Fresh databases run
that copy, not this function, so later tables are not created by the first
migration.
"""

from sqlalchemy.dialects import postgresql
from sqlalchemy.schema import CreateIndex, CreateTable
from sqlalchemy.sql.ddl import SetColumnComment, SetTableComment

from relay.models import Base
from relay.models.triggers import (
    SCHEMA_VERSIONS_FUNCTION_DROP,
    SCHEMA_VERSIONS_IMMUTABILITY,
    SCHEMA_VERSIONS_IMMUTABILITY_DROP,
    SCHEMA_VERSIONS_IMMUTABILITY_TRIGGER,
)


def upgrade_statements() -> tuple[str, ...]:
    dialect = postgresql.dialect()
    statements: list[str] = []
    for table in Base.metadata.sorted_tables:
        statements.append(_sql(CreateTable(table), dialect))
        if table.comment:
            statements.append(_sql(SetTableComment(table), dialect))
        for column in table.columns:
            if column.comment:
                statements.append(_sql(SetColumnComment(column), dialect))
        for index in sorted(table.indexes, key=lambda item: item.name or ""):
            statements.append(_sql(CreateIndex(index), dialect))
    statements.append(SCHEMA_VERSIONS_IMMUTABILITY)
    statements.append(SCHEMA_VERSIONS_IMMUTABILITY_TRIGGER)
    return tuple(statements)


def downgrade_statements() -> tuple[str, ...]:
    drops = tuple(
        f"DROP TABLE IF EXISTS {table.name}"
        for table in reversed(tuple(Base.metadata.sorted_tables))
    )
    return (SCHEMA_VERSIONS_IMMUTABILITY_DROP, *drops, SCHEMA_VERSIONS_FUNCTION_DROP)


def _sql(construct, dialect) -> str:
    return str(construct.compile(dialect=dialect)).strip()
