"""Server-to-server credential and public-demo write gate.

``X-Workspace-Id`` is workspace context. It is not a credential.
The shared secret is compared in constant time and is never logged.
"""

import hmac
import json
from collections.abc import Callable

from relay.core.config import Settings

SERVICE_HEADER = "x-relay-service-token"

_READ_POSTS = frozenset(
    {
        "/api/v1/assistant/questions",
        "/api/v1/assistant/query",
        "/api/v1/datasets/query",
    }
)


def authorize_service(presented: str, expected: str, *, demo_mode: bool) -> bool:
    """Accept a matching secret. An empty secret is local-only, and demo mode rejects it."""

    expected = expected.strip()
    if not expected:
        return not demo_mode
    try:
        return hmac.compare_digest(presented.encode("utf-8"), expected.encode("utf-8"))
    except (UnicodeError, TypeError):
        return False


def demo_allows(method: str, path: str) -> bool:
    """Reads and read-only assistant queries stay available. Writes do not."""

    normalized = path.rstrip("/") or "/"
    if method in {"GET", "HEAD", "OPTIONS"}:
        return True
    return method == "POST" and normalized in _READ_POSTS


def schema_disabled(settings: Settings) -> bool:
    return bool(settings.demo_mode or settings.service_secret)


def _is_schema_path(path: str) -> bool:
    return path in {"/docs", "/redoc", "/openapi.json"} or path.startswith("/docs/") or path.startswith("/redoc/")


def _header(scope: dict, name: str) -> str:
    target = name.lower().encode("latin1")
    for key, value in scope.get("headers") or []:
        if key.lower() == target:
            try:
                return value.decode("utf-8")
            except UnicodeDecodeError:
                return ""
    return ""


class ServiceGateMiddleware:
    """Reject missing credentials and demo writes before a route runs."""

    def __init__(self, app: Callable) -> None:
        self.app = app

    async def __call__(self, scope, receive, send) -> None:
        if scope.get("type") != "http":
            await self.app(scope, receive, send)
            return
        path = scope.get("path") or ""
        method = scope.get("method") or "GET"
        if path.startswith("/api/") or _is_schema_path(path):
            from relay.core.config import get_settings

            settings = get_settings()
            if _is_schema_path(path) and schema_disabled(settings):
                await _reject(send, 404, "not_found", "Not found.")
                return
            if path.startswith("/api/"):
                presented = _header(scope, SERVICE_HEADER)
                if not authorize_service(presented, settings.service_secret, demo_mode=settings.demo_mode):
                    await _reject(send, 401, "service_unauthorized", "A valid service credential is required.")
                    return
                if settings.demo_mode and not demo_allows(method, path):
                    await _reject(send, 403, "demo_read_only", "This demo workspace is read-only.")
                    return
        await self.app(scope, receive, send)


async def _reject(send, status: int, code: str, message: str) -> None:
    body = json.dumps({"detail": {"code": code, "message": message}}).encode("utf-8")
    await send(
        {
            "type": "http.response.start",
            "status": status,
            "headers": [
                (b"content-type", b"application/json"),
                (b"content-length", str(len(body)).encode("ascii")),
            ],
        }
    )
    await send({"type": "http.response.body", "body": body})
