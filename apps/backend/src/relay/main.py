"""Relay HTTP application."""

from fastapi import FastAPI

from relay import __version__
from relay.api.errors import APIError, api_error_response
from relay.api.routes.assistant import router as assistant_router
from relay.api.routes.datasets import router as datasets_router
from relay.api.routes.documents import router as documents_router
from relay.api.routes.imports import router as imports_router
from relay.api.routes.profiles import router as profiles_router
from relay.api.routes.relationships import router as relationships_router
from relay.api.routes.workspaces import router as workspaces_router
from relay.api.service_gate import ServiceGateMiddleware, schema_disabled
from relay.core.config import get_settings


def create_app() -> FastAPI:
    settings = get_settings()
    public_docs = not schema_disabled(settings)
    app = FastAPI(
        title="Relay",
        version=__version__,
        docs_url="/docs" if public_docs else None,
        redoc_url="/redoc" if public_docs else None,
        openapi_url="/openapi.json" if public_docs else None,
    )
    app.add_middleware(ServiceGateMiddleware)
    app.add_exception_handler(APIError, api_error_response)
    app.include_router(workspaces_router, prefix="/api/v1")
    app.include_router(imports_router, prefix="/api/v1")
    app.include_router(profiles_router, prefix="/api/v1")
    app.include_router(documents_router, prefix="/api/v1")
    app.include_router(datasets_router, prefix="/api/v1")
    app.include_router(relationships_router, prefix="/api/v1")
    app.include_router(assistant_router, prefix="/api/v1")
    return app


app = create_app()
