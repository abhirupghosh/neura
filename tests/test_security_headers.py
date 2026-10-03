"""Security headers + API docs gating on the main Neura API (pentest 2026-09-11).

* :class:`neura.security_headers.SecurityHeadersMiddleware` adds HSTS,
  nosniff and Referrer-Policy to every response, and frame protection only when
  the route sent no CSP of its own (document routes send ``frame-ancestors
  'self'`` so the dashboard can frame them).
* It is pure ASGI: streamed bodies (SSE / MCP) pass through unbuffered.
* ``/docs``, ``/redoc`` and ``/openapi.json`` are 404 unless
  ``NEURA_API_DOCS_ENABLED`` is set.

Share-service coverage lives in ``tests/test_share_app.py``.
"""

from __future__ import annotations

from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.responses import HTMLResponse, PlainTextResponse, StreamingResponse
from fastapi.testclient import TestClient

from neura.config import Settings, get_settings
from neura.security_headers import SecurityHeadersMiddleware

_HSTS = "max-age=63072000; includeSubDomains"
_ROUTE_CSP = "sandbox allow-scripts; frame-ancestors 'self'"


def _assert_baseline(headers: Any) -> None:
    assert headers["strict-transport-security"] == _HSTS
    assert headers["x-content-type-options"] == "nosniff"
    assert headers["referrer-policy"] == "strict-origin-when-cross-origin"


def _assert_frame_deny(headers: Any) -> None:
    assert headers["content-security-policy"] == "frame-ancestors 'none'"
    assert headers["x-frame-options"] == "DENY"


def _app() -> FastAPI:
    app = FastAPI()
    app.add_middleware(SecurityHeadersMiddleware)

    @app.get("/plain")
    async def plain() -> dict:
        return {"ok": True}

    @app.get("/framed")
    async def framed() -> HTMLResponse:
        return HTMLResponse("<p>doc</p>", headers={"Content-Security-Policy": _ROUTE_CSP})

    @app.get("/own-headers")
    async def own_headers() -> PlainTextResponse:
        return PlainTextResponse(
            "x",
            headers={"Referrer-Policy": "no-referrer", "X-Frame-Options": "SAMEORIGIN"},
        )

    @app.get("/stream")
    async def stream() -> StreamingResponse:
        async def chunks():
            yield b"data: 1\n\n"
            yield b"data: 2\n\n"

        return StreamingResponse(chunks(), media_type="text/event-stream")

    return app


class TestSecurityHeadersMiddleware:
    def test_adds_baseline_and_frame_deny_headers(self) -> None:
        resp = TestClient(_app()).get("/plain")
        assert resp.status_code == 200
        _assert_baseline(resp.headers)
        _assert_frame_deny(resp.headers)

    def test_route_csp_is_not_overwritten_and_gets_no_frame_deny(self) -> None:
        resp = TestClient(_app()).get("/framed")
        assert resp.headers["content-security-policy"] == _ROUTE_CSP
        assert resp.headers.get_list("content-security-policy") == [_ROUTE_CSP]
        assert "x-frame-options" not in resp.headers
        _assert_baseline(resp.headers)

    def test_route_supplied_values_win(self) -> None:
        resp = TestClient(_app()).get("/own-headers")
        assert resp.headers["referrer-policy"] == "no-referrer"
        assert resp.headers["x-frame-options"] == "SAMEORIGIN"
        assert resp.headers.get_list("x-frame-options") == ["SAMEORIGIN"]

    def test_router_404_is_decorated(self) -> None:
        resp = TestClient(_app()).get("/missing")
        assert resp.status_code == 404
        _assert_baseline(resp.headers)
        _assert_frame_deny(resp.headers)

    def test_streaming_response_keeps_headers_and_body(self) -> None:
        resp = TestClient(_app()).get("/stream")
        assert resp.text == "data: 1\n\ndata: 2\n\n"
        _assert_baseline(resp.headers)

    async def test_body_chunks_are_forwarded_unbuffered(self) -> None:
        received: list[dict[str, Any]] = []

        async def inner(scope: dict, receive: Any, send: Any) -> None:
            await send(
                {
                    "type": "http.response.start",
                    "status": 200,
                    "headers": [(b"content-type", b"text/event-stream")],
                }
            )
            await send({"type": "http.response.body", "body": b"one", "more_body": True})
            # The first chunk must already be on the wire before the next exists.
            assert [m["type"] for m in received] == ["http.response.start", "http.response.body"]
            await send({"type": "http.response.body", "body": b"two", "more_body": False})

        async def send(message: dict[str, Any]) -> None:
            received.append(message)

        async def receive() -> dict[str, Any]:
            return {"type": "http.request", "body": b"", "more_body": False}

        scope = {"type": "http", "method": "GET", "path": "/", "headers": []}
        await SecurityHeadersMiddleware(inner)(scope, receive, send)

        assert [m.get("body") for m in received[1:]] == [b"one", b"two"]
        start_headers = dict(received[0]["headers"])
        assert start_headers[b"strict-transport-security"] == _HSTS.encode()

    async def test_non_http_scopes_pass_through_untouched(self) -> None:
        seen: list[Any] = []

        async def send(message: dict[str, Any]) -> None:
            return None

        async def inner(scope: dict, receive: Any, inner_send: Any) -> None:
            seen.append(inner_send)

        await SecurityHeadersMiddleware(inner)({"type": "lifespan"}, None, send)
        assert seen == [send]


@pytest.fixture
def main_env(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("GITHUB_WEBHOOK_SECRET", "test-secret")
    monkeypatch.delenv("NEURA_API_DOCS_ENABLED", raising=False)
    get_settings.cache_clear()
    yield monkeypatch
    get_settings.cache_clear()


def _main_client() -> tuple[FastAPI, TestClient]:
    from neura.main import create_app

    app = create_app()
    # No context manager: the lifespan (DB pools, MCP, Slack) never runs.
    return app, TestClient(app)


class TestMainAppDocs:
    def test_flag_defaults_off(self) -> None:
        assert Settings(_env_file=None, GITHUB_WEBHOOK_SECRET="x").NEURA_API_DOCS_ENABLED is False

    @pytest.mark.parametrize("path", ["/docs", "/redoc", "/openapi.json"])
    def test_docs_are_404_by_default(self, main_env: pytest.MonkeyPatch, path: str) -> None:
        _, client = _main_client()
        assert client.get(path).status_code == 404

    @pytest.mark.parametrize("path", ["/docs", "/redoc", "/openapi.json"])
    def test_docs_served_when_enabled(self, main_env: pytest.MonkeyPatch, path: str) -> None:
        main_env.setenv("NEURA_API_DOCS_ENABLED", "true")
        get_settings.cache_clear()
        _, client = _main_client()
        assert client.get(path).status_code == 200


class TestMainAppSecurityHeaders:
    def test_security_headers_is_outermost_user_middleware(self, main_env: Any) -> None:
        app, _ = _main_client()
        assert app.user_middleware[0].cls is SecurityHeadersMiddleware

    def test_health_is_decorated(self, main_env: Any) -> None:
        _, client = _main_client()
        resp = client.get("/health")
        assert resp.status_code == 200
        _assert_baseline(resp.headers)
        _assert_frame_deny(resp.headers)

    def test_middleware_rejection_is_decorated(self, main_env: Any) -> None:
        # IPAllowlistMiddleware answers 403 itself for a non-GitHub source IP;
        # that response never reaches a route, so only an outer layer can add
        # the headers.
        _, client = _main_client()
        resp = client.post(
            "/webhook/github",
            content=b"{}",
            headers={"x-forwarded-for": "8.8.8.8", "x-github-event": "ping"},
        )
        assert resp.status_code == 403
        _assert_baseline(resp.headers)
        _assert_frame_deny(resp.headers)

    def test_route_csp_survives_on_the_assembled_app(self, main_env: Any) -> None:
        app, client = _main_client()

        @app.get("/__test__/framed-doc")
        async def framed_doc() -> HTMLResponse:
            return HTMLResponse("<p>doc</p>", headers={"Content-Security-Policy": _ROUTE_CSP})

        resp = client.get("/__test__/framed-doc")
        assert resp.headers.get_list("content-security-policy") == [_ROUTE_CSP]
        assert "x-frame-options" not in resp.headers
        _assert_baseline(resp.headers)
