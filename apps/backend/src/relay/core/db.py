"""Engine and sessions for the ingestion metadata database.

Importing this module does not open a connection. Callers that do not have a
database should keep using the in-memory ingestion stages.
"""

from collections.abc import Iterator
from contextlib import contextmanager
from functools import lru_cache

from sqlalchemy import Engine, create_engine
from sqlalchemy.orm import Session

from relay.core.config import get_settings


def create_db_engine(url: str | None = None) -> Engine:
    engine = create_engine(url or get_settings().database_url, pool_pre_ping=True)
    register_vector_adapters(engine)
    return engine


def register_vector_adapters(engine: Engine) -> None:
    """Teach psycopg the vector type when a connection opens.

    Registration looks up the extension in the database, so the first
    connection must happen after ``CREATE EXTENSION vector``.
    """

    from sqlalchemy import event
    from pgvector.psycopg import register_vector

    @event.listens_for(engine, "connect")
    def _register(dbapi_connection, _connection_record) -> None:
        register_vector(dbapi_connection)


@lru_cache
def get_engine() -> Engine:
    return create_db_engine()


@contextmanager
def session_scope(engine: Engine | None = None) -> Iterator[Session]:
    """Yield a session. The caller commits."""

    session = Session(engine or get_engine(), autoflush=False, expire_on_commit=False)
    try:
        yield session
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()
