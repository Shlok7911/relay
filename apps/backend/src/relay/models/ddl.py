"""Render the current ingestion-metadata DDL from the SQLAlchemy models.

Revision ``0001`` is the applied baseline and is not rewritten. Later
revisions alter that baseline. This render is the full current shape, used
to check that an upgraded database matches the models.
"""

from sqlalchemy.dialects import postgresql
from sqlalchemy.schema import CreateIndex, CreateTable
from sqlalchemy.sql.ddl import SetColumnComment, SetTableComment

from relay.models import Base
from relay.models.triggers import (
    M7_FUNCTION_DROPS,
    M7_TRIGGER_DROPS,
    M7_TRIGGER_FUNCTIONS,
    M7_TRIGGERS,
    MAPPING_ASSIST_FUNCTION,
    MAPPING_ASSIST_FUNCTION_DROP,
    MAPPING_ASSIST_RUN_TRIGGER,
    MAPPING_ASSIST_SUGGESTION_TRIGGER,
    MAPPING_ASSIST_TRIGGER_DROPS,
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
    statements.extend(M7_TRIGGER_FUNCTIONS)
    statements.extend(M7_TRIGGERS)
    statements.append(MAPPING_ASSIST_FUNCTION)
    statements.append(MAPPING_ASSIST_RUN_TRIGGER)
    statements.append(MAPPING_ASSIST_SUGGESTION_TRIGGER)
    return tuple(statements)


def downgrade_statements() -> tuple[str, ...]:
    drops = tuple(
        f"DROP TABLE IF EXISTS {table.name}"
        for table in reversed(tuple(Base.metadata.sorted_tables))
    )
    return (
        *MAPPING_ASSIST_TRIGGER_DROPS,
        *M7_TRIGGER_DROPS,
        SCHEMA_VERSIONS_IMMUTABILITY_DROP,
        *drops,
        MAPPING_ASSIST_FUNCTION_DROP,
        *M7_FUNCTION_DROPS,
        SCHEMA_VERSIONS_FUNCTION_DROP,
    )


def _sql(construct, dialect) -> str:
    return str(construct.compile(dialect=dialect)).strip()
