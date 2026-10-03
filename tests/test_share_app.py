"""Tests for the public share service ASGI app (:mod:`neura.share.app`).

The share origin serves only ``public`` documents with no auth. Most route
tests drive ``create_share_app()`` with a ``TestClient`` and inject a fake
``db_pool`` + ``storage`` directly onto ``app.state`` without running lifespan.
The lifespan regression test intentionally uses ``TestClient`` as a context
manager with a fake pool.

Key invariants:

* ``/health`` -> 200.
* a public token renders sanitized HTML behind the strict CSP with
  ``frame-ancestors 'none'``.
* a ``project`` (private) token returns the SAME 404 not-found body as an
  unknown token -- the public surface never leaks the existence of a private
  document.
"""

from __future__ import annotations

from typing import Any

import pytest
from fastapi.testclient import TestClient

from neura.share.app import create_share_app


@pytest.fixture(autouse=True)
def _settings_env(monkeypatch: pytest.MonkeyPatch) -> None:
    from neura.config import get_settings

    monkeypatch.setenv("GITHUB_WEBHOOK_SECRET", "test-secret")
    get_settings.cache_clear()


class FakeDbPool:
    """A pool whose ``pool`` attribute is truthy and ``get_by_share_token``
    is served by an in-memory dict keyed by token."""

    pool = object()

    def __init__(self, rows_by_token: dict[str, dict[str, Any]]) -> None:
        self._rows = rows_by_token
        self.calls: list[tuple[str, tuple]] = []

    async def execute(self, query: str, args: tuple = ()) -> list[dict]:
        # DocumentRepository.get_by_share_token issues a single SELECT by token.
        self.calls.append((query, args))
        token = args[0] if args else None
        row = self._rows.get(token)
        return [dict(row)] if row else []


class FakeStorage:
    def __init__(self, payload: bytes) -> None:
        self._payload = payload

    async def download(self, storage_key: str) -> bytes:
        return self._payload


class FailingConnectPool:
    """Fake pool for exercising share lifespan failure handling."""

    instances: list[FailingConnectPool] = []
    pool = None

    def __init__(self, **_kwargs: Any) -> None:
        self.disconnected = False
        self.__class__.instances.append(self)

    async def connect(self) -> None:
        raise RuntimeError("simulated connect failure")

    async def disconnect(self) -> None:
        self.disconnected = True


def _public_row(token: str) -> dict[str, Any]:
    return {
        "id": "doc-1",
        "project_id": "p",
        "name": "Public Doc",
        "doc_type": "markdown",
        "visibility": "public",
        "share_token": token,
        "storage_key": "documents/p/abc/doc.md",
        "metadata": {},
    }


def _private_row(token: str) -> dict[str, Any]:
    row = _public_row(token)
    row["visibility"] = "project"
    return row


def _client(rows: dict[str, dict[str, Any]], payload: bytes = b"# Public\n\ncontent") -> TestClient:
    app = create_share_app()
    # Inject fakes directly; NOT using TestClient as a context manager means
    # the lifespan (which would build a real pool) never runs.
    app.state.db_pool = FakeDbPool(rows)
    app.state.storage = FakeStorage(payload)
    return TestClient(app)


class TestHealth:
    def test_health_ok(self) -> None:
        client = _client({})
        resp = client.get("/health")
        assert resp.status_code == 200
        assert resp.json() == {"status": "ok"}

    def test_missing_github_webhook_secret_does_not_block_share_health(
        self,
        monkeypatch: pytest.MonkeyPatch,
        tmp_path: Any,
    ) -> None:
        from pydantic import ValidationError

        from neura.config import Settings, get_settings

        monkeypatch.chdir(tmp_path)
        monkeypatch.delenv("GITHUB_WEBHOOK_SECRET", raising=False)
        get_settings.cache_clear()

        with pytest.raises(ValidationError):
            Settings()

        app = create_share_app()
        app.state.db_pool = None
        app.state.storage = FakeStorage(b"x")
        resp = TestClient(app).get("/health")

        assert resp.status_code == 200

    def test_healthz_ok(self) -> None:
        client = _client({})
        assert client.get("/healthz").status_code == 200

    def test_landing_is_noindex(self) -> None:
        client = _client({})
        resp = client.get("/")
        assert resp.status_code == 200
        assert resp.headers["x-robots-tag"] == "noindex"


class TestPublicView:
    def test_public_token_renders_html_with_csp(self) -> None:
        client = _client({"pub123": _public_row("pub123")})
        resp = client.get("/pub123")
        assert resp.status_code == 200
        assert resp.headers["content-type"].startswith("text/html")
        csp = resp.headers["content-security-policy"]
        assert "default-src 'none'" in csp
        # The public origin forbids embedding entirely.
        assert "frame-ancestors 'none'" in csp
        assert "<h1>Public</h1>" in resp.text

    def test_public_render_sanitizes(self) -> None:
        client = _client({"pub": _public_row("pub")}, payload=b"<p>ok</p><script>evil()</script>")
        # doc_type markdown -> the raw <script> is escaped, never live.
        resp = client.get("/pub")
        assert "<script>evil()</script>" not in resp.text


class TestNotFoundParity:
    def test_private_token_returns_404_not_found_body(self) -> None:
        client = _client({"priv": _private_row("priv")})
        resp = client.get("/priv")
        assert resp.status_code == 404
        assert "Document not found" in resp.text
        # Even the 404 carries the hardened CSP.
        assert "frame-ancestors 'none'" in resp.headers["content-security-policy"]

    def test_unknown_token_returns_404(self) -> None:
        client = _client({})
        resp = client.get("/does-not-exist")
        assert resp.status_code == 404
        assert "Document not found" in resp.text

    def test_private_and_unknown_bodies_identical(self) -> None:
        # No existence leak: a private token and an unknown token are byte-equal.
        client = _client({"priv": _private_row("priv")})
        private_resp = client.get("/priv")
        unknown_resp = client.get("/nope")
        assert private_resp.status_code == unknown_resp.status_code == 404
        assert private_resp.text == unknown_resp.text


class TestDepsUnavailable:
    def test_missing_pool_returns_503(self) -> None:
        app = create_share_app()
        app.state.db_pool = None
        app.state.storage = FakeStorage(b"x")
        client = TestClient(app)
        resp = client.get("/anytoken")
        assert resp.status_code == 503

    def test_lifespan_connect_failure_still_starts_and_disconnects(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        import neura.db.connection as connection

        FailingConnectPool.instances.clear()
        monkeypatch.setattr(connection, "DatabasePool", FailingConnectPool)

        app = create_share_app()
        with TestClient(app) as client:
            resp = client.get("/health")

        assert resp.status_code == 200
        assert FailingConnectPool.instances
        assert FailingConnectPool.instances[0].disconnected is True


class TestNoRedirects:
    """Pentest 2026-09-11: ``https://share…/<token>/`` answered ``307`` with an
    ``http://`` Location. Share URLs are flat, so the app never redirects."""

    @pytest.mark.parametrize("path", ["/pub/", "/not-a-real-token/", "/health/", "/pub/extra/"])
    def test_trailing_slash_is_404_not_redirect(self, path: str) -> None:
        client = _client({"pub": _public_row("pub")})
        resp = client.get(path, follow_redirects=False)
        assert resp.status_code == 404
        assert "location" not in resp.headers

    @pytest.mark.parametrize(
        "path", ["/", "/health", "/pub", "/pub/", "/nope", "/nope/", "/docs", "/openapi.json"]
    )
    def test_no_response_redirects_to_http(self, path: str) -> None:
        client = _client({"pub": _public_row("pub")})
        resp = client.get(path, follow_redirects=False, headers={"x-forwarded-proto": "http"})
        assert not 300 <= resp.status_code < 400
        assert not resp.headers.get("location", "").startswith("http://")

    @pytest.mark.parametrize("path", ["/docs", "/redoc", "/openapi.json"])
    def test_api_docs_not_served(self, path: str) -> None:
        resp = _client({}).get(path)
        assert resp.status_code == 404
        assert "openapi" not in resp.text.lower()


class TestSecurityHeaders:
    @pytest.mark.parametrize("path", ["/", "/health", "/nope/"])
    def test_baseline_and_frame_deny_headers(self, path: str) -> None:
        resp = _client({}).get(path)
        assert resp.headers["strict-transport-security"] == "max-age=63072000; includeSubDomains"
        assert resp.headers["x-content-type-options"] == "nosniff"
        assert resp.headers["referrer-policy"] == "strict-origin-when-cross-origin"
        assert resp.headers["content-security-policy"] == "frame-ancestors 'none'"
        assert resp.headers["x-frame-options"] == "DENY"

    def test_document_headers_are_not_overwritten(self) -> None:
        resp = _client({"pub123": _public_row("pub123")}).get("/pub123")
        assert resp.status_code == 200
        # The document's own strict CSP and no-referrer policy survive intact.
        assert "default-src 'none'" in resp.headers["content-security-policy"]
        assert resp.headers["referrer-policy"] == "no-referrer"
        assert "x-frame-options" not in resp.headers
        assert resp.headers["strict-transport-security"] == "max-age=63072000; includeSubDomains"
