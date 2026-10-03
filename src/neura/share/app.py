"""The public share service ASGI app — serves ``public`` documents, no auth.

Routes
------
* ``GET /health`` / ``GET /healthz`` — Railway healthcheck.
* ``GET /`` — bare landing (no listing; documents are link-only).
* ``GET /{share_token}`` — render a ``public`` document to sanitized HTML
  behind a strict CSP, or a 404 page. ``project`` documents are invisible
  here (they're auth-gated and served by the main app).

Run: ``uvicorn neura.share.app:app`` with ``NEURA_SKIP_ALEMBIC=1``. The app
opens its own read pool against the main DB on startup and its own S3 client,
so it carries none of the main app's wiring.
"""

from __future__ import annotations

from contextlib import asynccontextmanager
from typing import TYPE_CHECKING, Any

import structlog
from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, PlainTextResponse
from pydantic import ValidationError

from neura.config import Settings, get_settings
from neura.db.repositories.document_repo import DocumentRepository
from neura.documents.render import build_page, security_headers
from neura.documents.service import load_and_render_response
from neura.security_headers import SecurityHeadersMiddleware

if TYPE_CHECKING:
    from neura.db.connection import DatabasePool

logger = structlog.get_logger(__name__)

_NOT_FOUND_HTML = build_page(
    title="Not found",
    body_html="<h1>Document not found</h1><p>This link is invalid, "
    "private, or no longer shared.</p>",
)


def _build_pool(settings: Any) -> DatabasePool:
    from neura.db.connection import DatabasePool

    return DatabasePool(
        host=settings.POSTGRES_HOST,
        port=settings.POSTGRES_PORT,
        user=settings.POSTGRES_USER,
        password=settings.POSTGRES_PASSWORD,
        db=settings.POSTGRES_DATABASE,
        dialect="postgres",
        ssl=settings.postgres_ssl_mode,
        connect_max_attempts=settings.DB_CONNECT_MAX_ATTEMPTS,
        connect_retry_delay=settings.DB_CONNECT_RETRY_DELAY_SECONDS,
    )


def _build_storage(settings: Any) -> Any:
    from neura.storage.s3 import S3Storage

    return S3Storage(
        endpoint_url=settings.S3_ENDPOINT_URL,
        access_key=settings.S3_ACCESS_KEY,
        secret_key=settings.S3_SECRET_KEY,
        bucket=settings.S3_BUCKET,
        region=settings.S3_REGION,
        public_base_url=settings.s3_public_base,
        force_path_style=settings.S3_FORCE_PATH_STYLE,
        supports_object_acl=settings.S3_SUPPORTS_OBJECT_ACL,
    )


def _validation_error_is_missing_webhook_secret(exc: ValidationError) -> bool:
    errors = exc.errors(include_context=False, include_input=False, include_url=False)
    return (
        len(errors) == 1
        and errors[0].get("type") == "missing"
        and tuple(errors[0].get("loc", ())) == ("GITHUB_WEBHOOK_SECRET",)
    )


def _load_share_settings() -> Settings:
    try:
        return get_settings()
    except ValidationError as exc:
        if not _validation_error_is_missing_webhook_secret(exc):
            raise
        logger.warning("share.webhook_secret_missing_ignored")
        return Settings(GITHUB_WEBHOOK_SECRET="")


def create_share_app() -> FastAPI:
    settings = _load_share_settings()

    @asynccontextmanager
    async def _lifespan(app: FastAPI):
        pool = _build_pool(settings)
        try:
            await pool.connect()
        except Exception as exc:
            logger.warning("share.pool_connect_failed", error_type=type(exc).__name__)
        app.state.db_pool = pool
        app.state.storage = _build_storage(settings)
        try:
            yield
        finally:
            try:
                await pool.disconnect()
            except Exception as exc:  # noqa: BLE001
                logger.warning("share.pool_disconnect_failed", error_type=type(exc).__name__)

    # Share URLs are flat ``/{share_token}``, so trailing-slash redirects are
    # never useful — and a redirect built from a mis-trusted proxy scheme is how
    # an https request got bounced to ``http://`` (pentest 2026-09-11).
    app = FastAPI(
        title="Neura Share",
        lifespan=_lifespan,
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
        redirect_slashes=False,
    )
    app.add_middleware(SecurityHeadersMiddleware)

    @app.get("/health", include_in_schema=False)
    @app.get("/healthz", include_in_schema=False)
    async def health() -> dict:
        return {"status": "ok"}

    @app.get("/", response_class=PlainTextResponse, include_in_schema=False)
    async def landing() -> PlainTextResponse:
        return PlainTextResponse(
            "Neura — shared documents are accessible by direct link only.",
            headers={"X-Robots-Tag": "noindex"},
        )

    @app.get("/{share_token}", include_in_schema=False)
    async def view(share_token: str, request: Request) -> HTMLResponse:
        db_pool = getattr(request.app.state, "db_pool", None)
        storage = getattr(request.app.state, "storage", None)
        if db_pool is None or getattr(db_pool, "pool", None) is None or storage is None:
            return HTMLResponse(_NOT_FOUND_HTML, status_code=503)
        row = await DocumentRepository(db_pool).get_by_share_token(share_token)
        if row is None or row.get("visibility") != "public":
            # Same response for "no such token" and "exists but private" so the
            # public surface never reveals the existence of a private document.
            return HTMLResponse(
                _NOT_FOUND_HTML,
                status_code=404,
                headers=security_headers(frame_ancestors="'none'"),
            )
        # Public docs are always rendered strict (sanitized) regardless of the
        # render path; the share domain never serves the rich/internal variant.
        html, headers = await load_and_render_response(storage, row, frame_ancestors="'none'")
        return HTMLResponse(html, headers=headers)

    logger.info("share.app_created")
    return app


app = create_share_app()
