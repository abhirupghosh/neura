"""HMAC signature verification middleware for GitHub webhooks."""

from __future__ import annotations

import hashlib
import hmac
import logging

from fastapi import Request, Response
from starlette.middleware.base import BaseHTTPMiddleware, RequestResponseEndpoint

logger = logging.getLogger(__name__)


class HMACMiddleware(BaseHTTPMiddleware):
    """Verify GitHub X-Hub-Signature-256 on webhook routes.

    If *secret* is empty or ``None`` the middleware is a no-op (dev mode).
    """

    def __init__(self, app, secret: str | None = None) -> None:  # noqa: ANN001
        super().__init__(app)
        self.secret = secret

    async def dispatch(self, request: Request, call_next: RequestResponseEndpoint) -> Response:
        if not self.secret:
            return await call_next(request)

        # Only verify webhook paths
        if not request.url.path.startswith("/webhook/"):
            return await call_next(request)

        signature_header = request.headers.get("x-hub-signature-256")
        if not signature_header:
            return Response(content="Missing signature", status_code=401)

        body = await request.body()

        expected = "sha256=" + hmac.new(
            self.secret.encode(),
            body,
            hashlib.sha256,
        ).hexdigest()

        if not hmac.compare_digest(expected, signature_header):
            logger.warning("HMAC signature mismatch on %s", request.url.path)
            return Response(content="Invalid signature", status_code=401)

        return await call_next(request)
