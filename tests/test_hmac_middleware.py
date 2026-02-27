"""Tests for HMAC signature verification middleware."""

from __future__ import annotations

import hashlib
import hmac

from fastapi import FastAPI
from fastapi.testclient import TestClient

from neura.server.middleware import HMACMiddleware

SECRET = "test-secret-key"
LINEAR_SECRET = "linear-test-secret"


def _make_app(
    secret: str | None = SECRET,
    linear_secret: str | None = None,
) -> FastAPI:
    """Create a minimal FastAPI app with HMAC middleware for testing."""
    test_app = FastAPI()
    test_app.add_middleware(HMACMiddleware, secret=secret, linear_secret=linear_secret)

    @test_app.post("/webhook/github")
    async def webhook():  # noqa: ANN202
        return {"ok": True}

    @test_app.post("/webhook/linear")
    async def linear_webhook():  # noqa: ANN202
        return {"ok": True}

    @test_app.get("/health")
    async def health():  # noqa: ANN202
        return {"status": "ok"}

    return test_app


def _sign(body: bytes, secret: str = SECRET) -> str:
    return "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()


class TestHMACVerification:
    def test_valid_signature_passes(self) -> None:
        client = TestClient(_make_app())
        body = b'{"action":"opened"}'
        resp = client.post(
            "/webhook/github",
            content=body,
            headers={"x-hub-signature-256": _sign(body)},
        )
        assert resp.status_code == 200
        assert resp.json() == {"ok": True}

    def test_missing_signature_returns_401(self) -> None:
        client = TestClient(_make_app())
        resp = client.post("/webhook/github", content=b'{"action":"opened"}')
        assert resp.status_code == 401
        assert "Missing signature" in resp.text

    def test_wrong_signature_returns_401(self) -> None:
        client = TestClient(_make_app())
        resp = client.post(
            "/webhook/github",
            content=b'{"action":"opened"}',
            headers={"x-hub-signature-256": "sha256=bad"},
        )
        assert resp.status_code == 401
        assert "Invalid signature" in resp.text

    def test_wrong_secret_returns_401(self) -> None:
        client = TestClient(_make_app())
        body = b'{"action":"opened"}'
        sig = _sign(body, secret="wrong-secret")
        resp = client.post(
            "/webhook/github",
            content=body,
            headers={"x-hub-signature-256": sig},
        )
        assert resp.status_code == 401


class TestHMACDevMode:
    def test_no_secret_skips_verification(self) -> None:
        client = TestClient(_make_app(secret=None))
        resp = client.post("/webhook/github", content=b'{"action":"opened"}')
        assert resp.status_code == 200

    def test_empty_secret_skips_verification(self) -> None:
        client = TestClient(_make_app(secret=""))
        resp = client.post("/webhook/github", content=b'{"action":"opened"}')
        assert resp.status_code == 200


class TestHMACNonWebhookRoutes:
    def test_health_not_verified(self) -> None:
        client = TestClient(_make_app())
        resp = client.get("/health")
        assert resp.status_code == 200
        assert resp.json() == {"status": "ok"}


class TestLinearHMACVerification:
    def _sign_linear(self, body: bytes, secret: str = LINEAR_SECRET) -> str:
        # Linear sends raw hex digest (no "sha256=" prefix, unlike GitHub).
        return hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()

    def test_valid_linear_signature_passes(self) -> None:
        client = TestClient(_make_app(linear_secret=LINEAR_SECRET))
        body = b'{"type":"Issue","action":"create"}'
        resp = client.post(
            "/webhook/linear",
            content=body,
            headers={"linear-signature": self._sign_linear(body)},
        )
        assert resp.status_code == 200
        assert resp.json() == {"ok": True}

    def test_missing_linear_signature_returns_401(self) -> None:
        client = TestClient(_make_app(linear_secret=LINEAR_SECRET))
        resp = client.post("/webhook/linear", content=b'{"type":"Issue"}')
        assert resp.status_code == 401

    def test_wrong_linear_signature_returns_401(self) -> None:
        client = TestClient(_make_app(linear_secret=LINEAR_SECRET))
        resp = client.post(
            "/webhook/linear",
            content=b'{"type":"Issue"}',
            headers={"linear-signature": "bad"},
        )
        assert resp.status_code == 401

    def test_no_linear_secret_skips_verification(self) -> None:
        client = TestClient(_make_app(linear_secret=None))
        resp = client.post("/webhook/linear", content=b'{"type":"Issue"}')
        assert resp.status_code == 200

    def test_linear_and_github_independent(self) -> None:
        """GitHub and Linear secrets are verified independently."""
        client = TestClient(_make_app(secret=SECRET, linear_secret=LINEAR_SECRET))
        # GitHub webhook without signature still fails
        resp = client.post("/webhook/github", content=b"{}")
        assert resp.status_code == 401
        # Linear webhook with valid signature passes
        body = b'{"type":"Issue"}'
        resp = client.post(
            "/webhook/linear",
            content=body,
            headers={"linear-signature": self._sign_linear(body)},
        )
        assert resp.status_code == 200
