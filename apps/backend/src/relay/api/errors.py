"""HTTP errors raised by the API layer.

Storage failures stay free of status codes until they reach this module.
"""

from fastapi.responses import JSONResponse
from starlette.requests import Request

from relay.ingestion.storage import StorageError


class APIError(Exception):
    def __init__(self, status_code: int, code: str, message: str) -> None:
        self.status_code = status_code
        self.code = code
        self.message = message
        super().__init__(message)


def from_storage(error: StorageError) -> APIError:
    if error.code == "too_large":
        status = 413
    elif error.code == "profile_not_found":
        status = 404
    else:
        status = 400
    return APIError(status, error.code, error.message)


def api_error_response(request: Request, error: APIError) -> JSONResponse:
    return JSONResponse(
        status_code=error.status_code,
        content={"detail": {"code": error.code, "message": error.message}},
    )
