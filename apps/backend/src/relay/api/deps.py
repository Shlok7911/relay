"""Request-scoped database sessions.

Importing this module does not open a connection.
"""

from collections.abc import Iterator

from sqlalchemy.orm import Session

from relay.core.db import get_engine


def get_embedder() -> None:
    """The request builds the embedding provider when a document or question needs one.

    Tests override this with a deterministic provider. The default does not
    call a provider while the application is imported.
    """

    return None


def get_answer_model() -> None:
    """The request builds the answer model when a question needs one.

    Tests override this with a scripted model. The default does not call a
    provider while the application is imported.
    """

    return None


def get_mapping_model() -> None:
    """The request path builds the OpenAI adapter only when a run needs one.

    Tests override this dependency with a fake. The default does not import
    or call a provider.
    """

    return None


def get_structured_query_planner() -> None:
    """The request builds the structured-query planner only when a query needs one.

    Tests override this with a deterministic planner. The default does not
    call a provider while the application is imported.
    """

    return None


def get_capability_router() -> None:
    """The request builds the capability router only when a unified query needs one.

    Tests override this with a deterministic router. The default does not
    call a provider while the application is imported.
    """

    return None


def get_hybrid_synthesizer() -> None:
    """The request builds the hybrid synthesizer only when a unified query needs one.

    Tests override this with a scripted synthesizer. The default does not
    call a provider while the application is imported.
    """

    return None


def get_structured_query_explainer() -> None:
    """The request builds the structured-query explainer only when needed.

    Tests override this with a scripted explainer or let deterministic
    fallback run.
    """

    return None


def get_session() -> Iterator[Session]:
    session = Session(get_engine(), autoflush=False, expire_on_commit=False)
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()
