"""Request id, access log and last-resort error handling.

Pure ASGI rather than BaseHTTPMiddleware, so streaming responses (SSE) are not buffered.
"""

import re
import time
import uuid

import structlog
from starlette.datastructures import Headers, MutableHeaders
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.core.logging import get_logger

REQUEST_ID_HEADER = "X-Request-ID"
_SAFE_REQUEST_ID = re.compile(r"[A-Za-z0-9_-]{1,64}")

# The site is its own only source of scripts, fonts and data, and is never framed. A chat
# link carries its token in the path, so no referrer is sent anywhere.
SECURITY_HEADERS = {
    "Content-Security-Policy": (
        "default-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; "
        "font-src 'self' data:; frame-ancestors 'none'; base-uri 'self'; form-action 'self'"
    ),
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
    # Ignored over plain http, so local runs are unaffected.
    "Strict-Transport-Security": "max-age=31536000",
}
# The API explorer loads its scripts from a CDN. It is off in production.
_NO_CSP = ("/docs", "/redoc")

logger = get_logger(__name__)


def _request_id(scope: Scope) -> str:
    """Reuse the caller's id only if it is safe to put in logs and headers."""
    supplied = Headers(scope=scope).get(REQUEST_ID_HEADER, "")
    return supplied if _SAFE_REQUEST_ID.fullmatch(supplied) else uuid.uuid4().hex


class RequestContextMiddleware:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        request_id = _request_id(scope)
        started = time.perf_counter()
        status: int | None = None

        async def send_with_id(message: Message) -> None:
            nonlocal status
            if message["type"] == "http.response.start":
                status = message["status"]
                headers = MutableHeaders(scope=message)
                headers[REQUEST_ID_HEADER] = request_id
                for name, value in SECURITY_HEADERS.items():
                    if name != "Content-Security-Policy" or scope["path"] not in _NO_CSP:
                        headers[name] = value
            await send(message)

        with structlog.contextvars.bound_contextvars(request_id=request_id):
            try:
                await self.app(scope, receive, send_with_id)
            except Exception:
                logger.exception("request_failed")
                if status is not None:
                    raise  # Headers already sent; the server must drop the connection.
                response = JSONResponse({"detail": "Internal server error"}, status_code=500)
                await response(scope, receive, send_with_id)
            finally:
                # Log the route template, not the raw path, which can hold an AWB or a token.
                route = scope.get("route")
                logger.info(
                    "request",
                    method=scope["method"],
                    route=getattr(route, "path", "unmatched"),
                    status=status,
                    duration_ms=round((time.perf_counter() - started) * 1000, 1),
                )
