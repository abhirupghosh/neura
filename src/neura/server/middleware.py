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
import zlib
from collections import defaultdict
from typing import Any

from fastapi import Request, Response
from starlette.middleware.base import BaseHTTPMiddleware, RequestResponseEndpoint
from starlette.types import Message

from neura.db.tenant_context import DEFAULT_TENANT_ID
from neura.server.hookdeck import request_hookdeck_signatures, verify_hookdeck_signature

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


class _InvalidHookdeckSignatureError(Exception):
    """A Hookdeck signature header was present but did not verify."""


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


# Output slice size for incremental inflation. Small enough that the cap
# check runs often, large enough that a real batch inflates in a few passes.
_INFLATE_CHUNK_BYTES = 64 * 1024


class _DecompressedBodyTooLargeError(Exception):
    """Inflating the request body crossed the decompressed-size cap."""


def _inflate_bounded(raw: bytes, *, max_bytes: int) -> bytes:
    """Gunzip *raw*, aborting as soon as the output crosses *max_bytes*.

    ``zlib.decompressobj(16 + MAX_WBITS)`` is the gzip-wrapper form of a
    streaming inflater. Asking for at most ``_INFLATE_CHUNK_BYTES`` per
    call parks the still-compressed remainder in ``unconsumed_tail``, so
    a zip bomb is detected after one chunk of work instead of after a
    gigabyte of allocation.

    Multi-member streams are handled explicitly. A ``decompressobj``
    stops at the end of the FIRST gzip member and parks everything after
    it in ``unused_data``; the member-restart loop below is what makes
    this equivalent to the ``gzip.decompress`` it replaced. Concatenated
    members are ordinary output from Go's ``gzip.Writer`` when a pooled
    writer is ``Reset`` per chunk, and from any intermediary that
    re-frames the stream — dropping the tail would 422 a batch the
    daemon then replays from the same JSONL offset forever
    (docs/telemetry-analytics.md §7.2).
    """
    out = bytearray()
    data = raw
    while data:
        decomp = zlib.decompressobj(16 + zlib.MAX_WBITS)
        while True:
            piece = decomp.decompress(data, max_length=_INFLATE_CHUNK_BYTES)
            out.extend(piece)
            if len(out) > max_bytes:
                raise _DecompressedBodyTooLargeError
            if decomp.eof:
                # Member complete. ``unconsumed_tail`` is NOT empty here
                # — it still holds the following members — so this check
                # has to come before the tail check, or the loop would
                # re-feed a finished decompressor and stall.
                break
            tail = decomp.unconsumed_tail
            if not tail or tail == data:
                # Input exhausted before the member trailer, or no
                # progress possible: a truncated body. ``gzip.decompress``
                # raised here too, so the caller still 400s.
                raise zlib.error("incomplete gzip stream")
            data = tail
        # Anything past this member's trailer is the next member; a
        # non-gzip remainder raises on the next header read, matching
        # ``gzip.decompress``'s BadGzipFile. NUL bytes between members
        # are stripped rather than parsed: block-oriented writers pad a
        # member out to a boundary, and ``gzip.decompress`` skips that
        # padding too (CPython ``gzip.decompress``:
        # ``data = do.unused_data[8:].lstrip(b"\x00")``). Without the
        # strip a padded-but-valid body 400s, and per
        # docs/telemetry-analytics.md §7.2 a conforming client does not
        # replay a 4xx — the batch would be lost outright.
        data = decomp.unused_data.lstrip(b"\x00")
    return bytes(out)


class RequestBodyLimitMiddleware:
    """Cap the wire bytes of a request body on selected path prefixes.

    Pure ASGI (not BaseHTTPMiddleware) for the same reason as
    :class:`GzipRequestMiddleware`: TestClient and uvicorn then agree on
    what the downstream app receives.

    Scoped to *path_prefixes* on purpose — document and S3 upload routes
    stream large bodies and must not be buffered here. A declared
    ``content-length`` over the cap is rejected without reading anything;
    a small or absent declared length is never trusted, so a lying header
    or a chunked body still hits the running counter. Worst-case buffered
    size is ``max_bytes`` plus one ASGI chunk — which is what Starlette
    would have buffered anyway before any handler could look.
    """

    def __init__(
        self,
        app: Any,
        *,
        max_bytes: int,
        path_prefixes: tuple[str, ...] = ("/api/telemetry/",),
    ) -> None:
        self.app = app
        self.max_bytes = max_bytes
        self.path_prefixes = path_prefixes

    async def __call__(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
        if scope.get("type") != "http":
            await self.app(scope, receive, send)
            return
        path = scope.get("path") or ""
        if not path.startswith(self.path_prefixes):
            await self.app(scope, receive, send)
            return

        too_large = Response(
            f"request body exceeds {self.max_bytes} bytes",
            status_code=413,
            media_type="text/plain",
        )

        for key, value in scope.get("headers") or []:
            if key == b"content-length":
                declared = value.decode("latin-1").strip()
                if declared.isdigit() and int(declared) > self.max_bytes:
                    await too_large(scope, receive, send)
                    return
                break

        raw = bytearray()
        while True:
            message = await receive()
            raw.extend(message.get("body") or b"")
            if len(raw) > self.max_bytes:
                await too_large(scope, receive, send)
                return
            if not message.get("more_body"):
                break

        body = bytes(raw)
        # Drop the bytearray immediately. ``bytes(raw)`` is a full copy,
        # and holding both across the downstream ``await`` doubles this
        # middleware's peak request-body footprint for no reason. It
        # matters because the caps are per request and nothing throttles
        # concurrency on this path — the router-level
        # ``rate_limit_dependency`` runs after routing, i.e. after this.
        # See docs/telemetry-analytics.md §7.2, "what the caps do not do".
        del raw
        sent = False

        async def new_receive() -> Message:
            nonlocal sent
            if sent:
                return {"type": "http.request", "body": b"", "more_body": False}
            sent = True
            return {"type": "http.request", "body": body, "more_body": False}

        await self.app(scope, new_receive, send)


class GzipRequestMiddleware:
    """Inflate ``Content-Encoding: gzip`` request bodies before routing.

    Pure ASGI (not BaseHTTPMiddleware) so TestClient and uvicorn both see
    the inflated body. The code-telemetry daemon gzips event batches.

    Only ``gzip`` is handled — a ``deflate`` (raw zlib) or ``br`` body is
    passed through untouched, exactly as before, because no client we
    speak to sends one. An absent or empty ``content-encoding`` is a
    no-op short-circuit.

    Inflation is incremental and bounded by
    ``TELEMETRY_MAX_DECOMPRESSED_BYTES``: a one-shot
    ``gzip.decompress`` would materialise a ~1 GB zip bomb from a ~1 MB
    body long before Pydantic's batch limit was ever consulted. The
    *compressed* side is bounded by :class:`RequestBodyLimitMiddleware`,
    which must be registered outside this one.
    """

    def __init__(self, app: Any) -> None:
        self.app = app

    async def __call__(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
        if scope.get("type") != "http":
            await self.app(scope, receive, send)
            return
        encoding = b""
        for key, value in scope.get("headers") or []:
            if key == b"content-encoding":
                encoding = value.lower()
                break
        if b"gzip" not in encoding:
            await self.app(scope, receive, send)
            return

        # Lazy import: ``get_settings`` is lru-cached, and importing at call
        # time keeps this module importable without a configured environment
        # (and lets tests monkeypatch the caps).
        from neura.config import get_settings

        max_decompressed = get_settings().TELEMETRY_MAX_DECOMPRESSED_BYTES

        raw = bytearray()
        while True:
            message = await receive()
            raw.extend(message.get("body") or b"")
            if not message.get("more_body"):
                break
        compressed = bytes(raw)
        # Same reason as in RequestBodyLimitMiddleware: never hold the
        # bytearray and its immutable copy at the same time. The wire
        # bytes themselves are released below, once the inflate is done
        # with them — holding them across the downstream ``await`` would
        # add a whole wire-cap's worth to every in-flight request for no
        # reason.
        del raw
        try:
            inflated = _inflate_bounded(compressed, max_bytes=max_decompressed)
        except _DecompressedBodyTooLargeError:
            await Response(
                f"decompressed request body exceeds {max_decompressed} bytes",
                status_code=413,
                media_type="text/plain",
            )(scope, receive, send)
            return
        except (OSError, zlib.error):
            await Response("invalid gzip body", status_code=400, media_type="text/plain")(
                scope, receive, send
            )
            return
        del compressed
        headers = [
            (key, value)
            for key, value in scope.get("headers") or []
            if key not in {b"content-encoding", b"content-length"}
        ]
        headers.append((b"content-length", str(len(inflated)).encode()))
        new_scope = dict(scope)
        new_scope["headers"] = headers
        sent = False

        async def new_receive() -> Message:
            nonlocal sent
            if sent:
                return {"type": "http.request", "body": b"", "more_body": False}
            sent = True
            return {"type": "http.request", "body": inflated, "more_body": False}

        await self.app(new_scope, new_receive, send)


class IPAllowlistMiddleware(BaseHTTPMiddleware):
    """Restrict GitHub webhook endpoints to known IP ranges + custom allowlist.

    Non-webhook routes and non-GitHub webhooks (e.g. /webhook/linear) are not restricted.
    If *allowed_ips* is empty, falls through to HMAC verification only.
    """

    def __init__(self, app, allowed_ips: str = "", hookdeck_secret: str = "") -> None:  # noqa: ANN001
        super().__init__(app)
        custom = [c.strip() for c in allowed_ips.split(",") if c.strip()]
        self.networks = GITHUB_NETWORKS + _parse_cidrs(custom)
        self.hookdeck_secret = hookdeck_secret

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

        # Hookdeck deliveries arrive from Hookdeck's IPs, not GitHub's. A
        # valid gateway signature over the raw body is a stronger check than
        # source IP, so it bypasses the allowlist; an invalid signature falls
        # through to the normal IP check (and the HMAC gate downstream).
        if self.hookdeck_secret:
            sig, sig2 = request_hookdeck_signatures(request)
            if sig or sig2:
                body = await request.body()
                if verify_hookdeck_signature(self.hookdeck_secret, body, sig, sig2):
                    request.state.hookdeck_verified = True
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
    """Verify webhook signatures for GitHub.

    Supports:
    - GitHub: ``X-Hub-Signature-256`` header (sha256 HMAC)

    If the relevant secret is empty/None, verification is skipped for that
    provider (dev mode). Linear webhooks were removed in Phase D.
    """

    def __init__(
        self,
        app,  # noqa: ANN001
        secret: str | None = None,
        hookdeck_secret: str = "",
        **_deprecated: object,
    ) -> None:
        super().__init__(app)
        self.github_secret = secret
        self.hookdeck_secret = hookdeck_secret

    async def _resolve_hookdeck_verified(self, request: Request) -> bool:
        """Verify the Hookdeck gateway signature, rejecting invalid ones.

        Returns True when the delivery is gateway-verified (either upstream
        by IPAllowlistMiddleware via ``request.state.hookdeck_verified`` or
        here), False when no gateway signature is present or the feature is
        off. Raises nothing — an *invalid* signature is surfaced by the
        caller as a 401.
        """
        if getattr(request.state, "hookdeck_verified", False):
            return True
        if not self.hookdeck_secret:
            return False
        sig, sig2 = request_hookdeck_signatures(request)
        if not (sig or sig2):
            return False
        body = await request.body()
        if not verify_hookdeck_signature(self.hookdeck_secret, body, sig, sig2):
            raise _InvalidHookdeckSignatureError
        request.state.hookdeck_verified = True
        return True

    def _get_signature_info(self, request: Request) -> tuple[str | None, str | None, bool]:
        """Return (secret, signature_header, use_sha256_prefix) for the webhook provider.

        GitHub uses the ``sha256=<hex>`` format in ``X-Hub-Signature-256``.
        """
        path = request.url.path
        if path.startswith("/webhook/github"):
            return self.github_secret, request.headers.get("x-hub-signature-256"), True
        return None, None, False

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

        # A Hookdeck gateway signature, when configured and present, must be
        # valid — and then acts as the trust root for deliveries whose
        # original provider signature we cannot re-verify locally (preview
        # envs lack the DB-stored GitHub App secret).
        try:
            hookdeck_verified = await self._resolve_hookdeck_verified(request)
        except _InvalidHookdeckSignatureError:
            logger.warning("Hookdeck signature mismatch on %s", request.url.path)
            return Response(content="Invalid gateway signature", status_code=401)

        secret, signature_header, use_prefix = self._get_signature_info(request)

        # DB-stored GitHub App secret wins over env-var bootstrap when the manifest
        # flow has registered it.
        path = request.url.path
        if path.startswith("/webhook/github"):
            db_secret = await self._get_db_github_app_secret(request)
            if db_secret:
                secret = db_secret

        # No secret configured for this provider — skip verification
        if not secret:
            if hookdeck_verified:
                request.state.hmac_verified = True
            return await call_next(request)

        if not signature_header:
            if hookdeck_verified:
                request.state.hmac_verified = True
                return await call_next(request)
            return Response(content="Missing signature", status_code=401)

        body = await request.body()

        hex_digest = hmac.new(
            secret.encode(),
            body,
            hashlib.sha256,
        ).hexdigest()

        # GitHub uses "sha256=<hex>" format.
        expected = f"sha256={hex_digest}" if use_prefix else hex_digest

        if not hmac.compare_digest(expected, signature_header):
            if hookdeck_verified:
                logger.info(
                    "Hookdeck trust root used for %s (provider signature "
                    "did not match the locally-known secret)",
                    request.url.path,
                )
                request.state.hmac_verified = True
                return await call_next(request)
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
