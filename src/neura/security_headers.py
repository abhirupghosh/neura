"""Baseline HTTP security headers for the Neura API and the public share service.

Shared by :mod:`neura.main` and :mod:`neura.share.app`, so it depends on
Starlette only (the share image installs ``requirements-share.txt``, not the
main app's dependency set).

Pure ASGI (not ``BaseHTTPMiddleware``) because the main app streams SSE and
Streamable-HTTP MCP responses: only the ``http.response.start`` message is
touched, and body chunks are forwarded as they arrive, never buffered.
"""

from __future__ import annotations

from typing import Any

from starlette.datastructures import MutableHeaders

# Added to every HTTP response unless the route already set the header.
_BASELINE_HEADERS: tuple[tuple[str, str], ...] = (
    ("Strict-Transport-Security", "max-age=63072000; includeSubDomains"),
    ("X-Content-Type-Options", "nosniff"),
    ("Referrer-Policy", "strict-origin-when-cross-origin"),
)

# Added only when the response carries no Content-Security-Policy of its own.
# Document routes deliberately send ``frame-ancestors 'self'`` so the dashboard
# can frame them (neura.documents.render); a blanket ``X-Frame-Options: DENY``
# would break that in any browser that still honours XFO over CSP.
_FRAME_DENY_HEADERS: tuple[tuple[str, str], ...] = (
    ("Content-Security-Policy", "frame-ancestors 'none'"),
    ("X-Frame-Options", "DENY"),
)


class SecurityHeadersMiddleware:
    """Add HSTS, nosniff, Referrer-Policy and default frame protection.

    Never overwrites a header the route (or an inner middleware) already set.
    Register it last so it is the outermost user middleware and also decorates
    rejections produced by the other middleware (401/403/429).
    """

    def __init__(self, app: Any) -> None:
        self.app = app

    async def __call__(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
        if scope.get("type") != "http":
            await self.app(scope, receive, send)
            return

        async def send_with_security_headers(message: dict[str, Any]) -> None:
            if message["type"] == "http.response.start":
                message.setdefault("headers", [])
                headers = MutableHeaders(scope=message)
                for name, value in _BASELINE_HEADERS:
                    headers.setdefault(name, value)
                if "content-security-policy" not in headers:
                    for name, value in _FRAME_DENY_HEADERS:
                        headers.setdefault(name, value)
            await send(message)

        await self.app(scope, receive, send_with_security_headers)
