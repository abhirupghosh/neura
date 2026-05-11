"""Security middleware for the webhook server.

Provides:
- HMAC signature verification (GitHub and Linear webhooks)
- IP allowlisting (GitHub webhook source IPs)
- Basic rate limiting per IP
- Tenant context resolution (Phase 0a RLS scaffolding)
"""

from __future__ import annotations

import hashlib
import hmac
import ipaddress
import logging
import time
from collections import defaultdict

from fastapi import Request, Response
from starlette.middleware.base import BaseHTTPMiddleware, RequestResponseEndpoint

from neura.db.tenant_context import DEFAULT_TENANT_ID

logger = logging.getLogger(__name__)

# GitHub's webhook source IP ranges (from https://api.github.com/meta)
# These are updated periodically — fetch at startup for production use.
GITHUB_WEBHOOK_CIDRS = [
    "192.30.252.0/22",
    "185.199.108.0/22",
    "140.82.112.0/20",
    "143.55.64.0/20",
    "2a0a:a440::/29",
    "2606:50c0::/32",
]


def _parse_cidrs(cidrs: list[str]) -> list[ipaddress.IPv4Network | ipaddress.IPv6Network]:
    nets = []
    for cidr in cidrs:
        cidr = cidr.strip()
        if cidr:
            nets.append(ipaddress.ip_network(cidr, strict=False))
    return nets


GITHUB_NETWORKS = _parse_cidrs(GITHUB_WEBHOOK_CIDRS)


def _is_global_ip(value: str) -> bool:
    try:
        return ipaddress.ip_address(value).is_global
    except ValueError:
        return False


def _forwarded_global_client_ip(request: Request) -> str | None:
    x_forwarded_for = request.headers.get("x-forwarded-for", "")
    for candidate in reversed(x_forwarded_for.split(",")):
        candidate = candidate.strip()
        if candidate and _is_global_ip(candidate):
            return candidate

    for header_name in ("x-real-ip", "cf-connecting-ip", "fly-client-ip"):
        candidate = request.headers.get(header_name, "").strip()
        if candidate and _is_global_ip(candidate):
            return candidate
    return None


class IPAllowlistMiddleware(BaseHTTPMiddleware):
    """Restrict GitHub webhook endpoints to known IP ranges + custom allowlist.

    Non-webhook routes and non-GitHub webhooks (e.g. /webhook/linear) are not restricted.
    If *allowed_ips* is empty, falls through to HMAC verification only.
    """

    def __init__(self, app, allowed_ips: str = "") -> None:  # noqa: ANN001
        super().__init__(app)
        custom = [c.strip() for c in allowed_ips.split(",") if c.strip()]
        self.networks = GITHUB_NETWORKS + _parse_cidrs(custom)

    async def dispatch(self, request: Request, call_next: RequestResponseEndpoint) -> Response:
        # Only apply IP allowlist to GitHub webhooks
        if not request.url.path.startswith("/webhook/github"):
            return await call_next(request)

        if not self.networks:
            return await call_next(request)

        client_ip = request.client.host if request.client else "0.0.0.0"
        if not _is_global_ip(client_ip):
            client_ip = _forwarded_global_client_ip(request) or client_ip

        # Allow local fan-out requests from the webhook fan-out system.
        # Safe because: (1) request is from localhost, (2) HMAC still runs.
        if (
            client_ip == "127.0.0.1"
            and request.headers.get("x-forwarded-by") == "neura-webhook-fanout"
        ):
            return await call_next(request)

        try:
            addr = ipaddress.ip_address(client_ip)
        except ValueError:
            # TestClient and some proxies send non-IP hostnames — allow through
            # and rely on HMAC verification as the security layer.
            return await call_next(request)

        if not any(addr in net for net in self.networks):
            logger.warning("Blocked webhook from non-GitHub IP: %s", client_ip)
            return Response(content="Forbidden", status_code=403)

        return await call_next(request)


class RateLimitMiddleware(BaseHTTPMiddleware):
    """Simple in-memory rate limiter per client IP.

    Limits webhook requests to *max_requests* per *window_seconds*.
    Non-webhook routes are not rate-limited.
    """

    def __init__(
        self,
        app,
        max_requests: int = 60,
        window_seconds: int = 60,  # noqa: ANN001
    ) -> None:
        super().__init__(app)
        self.max_requests = max_requests
        self.window = window_seconds
        self._hits: dict[str, list[float]] = defaultdict(list)

    async def dispatch(self, request: Request, call_next: RequestResponseEndpoint) -> Response:
        if not request.url.path.startswith("/webhook/"):
            return await call_next(request)

        client_ip = request.client.host if request.client else "0.0.0.0"
        now = time.monotonic()
        cutoff = now - self.window

        # Prune old entries
        self._hits[client_ip] = [t for t in self._hits[client_ip] if t > cutoff]

        if len(self._hits[client_ip]) >= self.max_requests:
            logger.warning("Rate limit exceeded for %s", client_ip)
            return Response(content="Rate limit exceeded", status_code=429)

        self._hits[client_ip].append(now)
        return await call_next(request)


class HMACMiddleware(BaseHTTPMiddleware):
    """Verify webhook signatures for GitHub and Linear.

    Supports:
    - GitHub: ``X-Hub-Signature-256`` header (sha256 HMAC)
    - Linear: ``Linear-Signature`` header (sha256 HMAC)

    If the relevant secret is empty/None, verification is skipped for that
    provider (dev mode).
    """

    def __init__(
        self,
        app,  # noqa: ANN001
        secret: str | None = None,
        linear_secret: str | None = None,
    ) -> None:
        super().__init__(app)
        self.github_secret = secret
        self.linear_secret = linear_secret

    def _get_signature_info(self, request: Request) -> tuple[str | None, str | None, bool]:
        """Return (secret, signature_header, use_sha256_prefix) for the webhook provider.

        GitHub uses the ``sha256=<hex>`` format in ``X-Hub-Signature-256``.
        Linear sends the raw hex digest in ``Linear-Signature``.
        """
        path = request.url.path
        if path.startswith("/webhook/github"):
            return self.github_secret, request.headers.get("x-hub-signature-256"), True
        if path.startswith("/webhook/linear"):
            return self.linear_secret, request.headers.get("linear-signature"), False
        return None, None, False

    async def _get_db_linear_secret(self, request: Request) -> str | None:
        """Fall back to the DB-stored webhook_secret from admin config."""
        ctx = getattr(request.app.state, "ctx", None)
        repo = getattr(ctx, "linear_oauth_config_repo", None) if ctx else None
        if not repo:
            return None
        try:
            config = await repo.get()
            encrypted = config.get("webhook_secret") if config else None
            if not encrypted:
                return None
            from neura.linear.crypto import decrypt_token

            return decrypt_token(encrypted)
        except Exception:
            return None

    async def _get_db_github_app_secret(self, request: Request) -> str | None:
        """Fall back to the DB-stored webhook_secret on the GitHub App config row."""
        ctx = getattr(request.app.state, "ctx", None)
        repo = getattr(ctx, "github_app_config_repo", None) if ctx else None
        if not repo:
            return None
        try:
            config = await repo.get()
            encrypted = config.get("webhook_secret") if config else None
            if not encrypted:
                return None
            from neura.github.crypto import decrypt_token

            return decrypt_token(encrypted)
        except Exception:
            return None

    async def dispatch(self, request: Request, call_next: RequestResponseEndpoint) -> Response:
        if not request.url.path.startswith("/webhook/"):
            return await call_next(request)

        secret, signature_header, use_prefix = self._get_signature_info(request)

        # DB-stored secrets win over env-var bootstrap secrets when the integration's
        # admin config has been registered (manifest flow / OAuth setup wizard).
        path = request.url.path
        if path.startswith("/webhook/github"):
            db_secret = await self._get_db_github_app_secret(request)
            if db_secret:
                secret = db_secret
        elif path.startswith("/webhook/linear"):
            db_secret = await self._get_db_linear_secret(request)
            if db_secret:
                secret = db_secret
                signature_header = request.headers.get("linear-signature")
                use_prefix = False

        # No secret configured for this provider — skip verification
        if not secret:
            return await call_next(request)

        if not signature_header:
            return Response(content="Missing signature", status_code=401)

        body = await request.body()

        hex_digest = hmac.new(
            secret.encode(),
            body,
            hashlib.sha256,
        ).hexdigest()

        # GitHub uses "sha256=<hex>" format; Linear sends raw hex.
        expected = f"sha256={hex_digest}" if use_prefix else hex_digest

        if not hmac.compare_digest(expected, signature_header):
            logger.warning("HMAC signature mismatch on %s", request.url.path)
            return Response(content="Invalid signature", status_code=401)

        # Signal to downstream handlers that HMAC was verified
        request.state.hmac_verified = True

        return await call_next(request)


class TenantContextMiddleware(BaseHTTPMiddleware):
    """Resolve and stash the current tenant id on ``request.state``.

    v1 is single-tenant: every request uses :data:`DEFAULT_TENANT_ID`. When
    multi-tenant lands the resolution will read the session/JWT, but the
    request-state contract (``request.state.tenant_id``) stays the same so
    downstream code (repositories, RLS scope helpers) doesn't need updates.

    Repositories don't currently consume this — the value is set so Phase 0b
    entity tables can wire in ``tenant_scope`` via FastAPI dependencies
    without retrofitting middleware again.
    """

    def __init__(self, app, default_tenant_id: str = DEFAULT_TENANT_ID) -> None:  # noqa: ANN001
        super().__init__(app)
        self._default_tenant_id = default_tenant_id

    async def dispatch(self, request: Request, call_next: RequestResponseEndpoint) -> Response:
        request.state.tenant_id = self._default_tenant_id
        return await call_next(request)
