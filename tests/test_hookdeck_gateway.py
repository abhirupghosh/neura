"""Tests for the Hookdeck event-gateway trust path (project 028)."""

from __future__ import annotations

import base64
import hashlib
import hmac

from fastapi import FastAPI, Request
from fastapi.testclient import TestClient

from neura.server.hookdeck import verify_hookdeck_signature
from neura.server.middleware import HMACMiddleware, IPAllowlistMiddleware

GITHUB_SECRET = "github-test-secret"
HOOKDECK_SECRET = "hookdeck-test-secret"


def _hookdeck_sign(body: bytes, secret: str = HOOKDECK_SECRET) -> str:
    digest = hmac.new(secret.encode(), body, hashlib.sha256).digest()
    return base64.b64encode(digest).decode()


def _github_sign(body: bytes, secret: str = GITHUB_SECRET) -> str:
    return "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()


class TestVerifyHookdeckSignature:
    def test_valid_signature(self) -> None:
        body = b'{"action":"opened"}'
        assert verify_hookdeck_signature(HOOKDECK_SECRET, body, _hookdeck_sign(body))

    def test_invalid_signature(self) -> None:
        assert not verify_hookdeck_signature(HOOKDECK_SECRET, b"{}", "bogus")

    def test_no_secret_never_verifies(self) -> None:
        body = b"{}"
        assert not verify_hookdeck_signature("", body, _hookdeck_sign(body))

    def test_secret_roll_second_header_matches(self) -> None:
        # During a secret roll our secret may match the second header only.
        body = b'{"action":"closed"}'
        assert verify_hookdeck_signature(
            HOOKDECK_SECRET, body, "stale-primary", _hookdeck_sign(body)
        )

    def test_none_signatures(self) -> None:
        assert not verify_hookdeck_signature(HOOKDECK_SECRET, b"{}", None, None)


def _make_hmac_app(
    secret: str | None = GITHUB_SECRET,
    hookdeck_secret: str = HOOKDECK_SECRET,
) -> FastAPI:
    test_app = FastAPI()
    test_app.add_middleware(HMACMiddleware, secret=secret, hookdeck_secret=hookdeck_secret)

    @test_app.post("/webhook/github")
    async def webhook(request: Request):  # noqa: ANN202
        return {
            "ok": True,
            "hmac_verified": getattr(request.state, "hmac_verified", False),
            "hookdeck_verified": getattr(request.state, "hookdeck_verified", False),
        }

    return test_app


class TestHMACMiddlewareHookdeckTrust:
    def test_hookdeck_signature_without_provider_signature_passes(self) -> None:
        """Preview-env case: gateway signature present, no re-verifiable provider sig."""
        client = TestClient(_make_hmac_app())
        body = b'{"action":"opened"}'
        resp = client.post(
            "/webhook/github",
            content=body,
            headers={"x-hookdeck-signature": _hookdeck_sign(body)},
        )
        assert resp.status_code == 200
        assert resp.json()["hmac_verified"] is True
        assert resp.json()["hookdeck_verified"] is True

    def test_hookdeck_signature_with_mismatched_provider_signature_passes(self) -> None:
        """Preview-env case: prod's DB-stored App secret signed the payload."""
        client = TestClient(_make_hmac_app())
        body = b'{"action":"opened"}'
        resp = client.post(
            "/webhook/github",
            content=body,
            headers={
                "x-hookdeck-signature": _hookdeck_sign(body),
                "x-hub-signature-256": _github_sign(body, secret="prod-app-secret"),
            },
        )
        assert resp.status_code == 200
        assert resp.json()["hmac_verified"] is True

    def test_invalid_hookdeck_signature_rejected_even_with_valid_provider_sig(
        self,
    ) -> None:
        client = TestClient(_make_hmac_app())
        body = b'{"action":"opened"}'
        resp = client.post(
            "/webhook/github",
            content=body,
            headers={
                "x-hookdeck-signature": "bogus",
                "x-hub-signature-256": _github_sign(body),
            },
        )
        assert resp.status_code == 401
        assert "gateway" in resp.text.lower()

    def test_direct_delivery_unaffected(self) -> None:
        """No Hookdeck header — existing direct verification path unchanged."""
        client = TestClient(_make_hmac_app())
        body = b'{"action":"opened"}'
        resp = client.post(
            "/webhook/github",
            content=body,
            headers={"x-hub-signature-256": _github_sign(body)},
        )
        assert resp.status_code == 200
        assert resp.json()["hmac_verified"] is True
        assert resp.json()["hookdeck_verified"] is False

    def test_direct_delivery_missing_signature_still_401(self) -> None:
        client = TestClient(_make_hmac_app())
        resp = client.post("/webhook/github", content=b"{}")
        assert resp.status_code == 401

    def test_feature_off_ignores_hookdeck_headers(self) -> None:
        """Without HOOKDECK_SIGNATURE_SECRET the headers grant nothing."""
        client = TestClient(_make_hmac_app(hookdeck_secret=""))
        body = b'{"action":"opened"}'
        resp = client.post(
            "/webhook/github",
            content=body,
            headers={"x-hookdeck-signature": _hookdeck_sign(body)},
        )
        assert resp.status_code == 401

    def test_secret_roll_second_header(self) -> None:
        client = TestClient(_make_hmac_app())
        body = b'{"action":"opened"}'
        resp = client.post(
            "/webhook/github",
            content=body,
            headers={
                "x-hookdeck-signature": "rolled-away",
                "x-hookdeck-signature-2": _hookdeck_sign(body),
            },
        )
        assert resp.status_code == 200
        assert resp.json()["hmac_verified"] is True


def _make_allowlist_app(hookdeck_secret: str = HOOKDECK_SECRET) -> FastAPI:
    test_app = FastAPI()
    test_app.add_middleware(
        IPAllowlistMiddleware,
        # Allowlist a range that TestClient's fake client IP is not in, so
        # the CIDR check would reject if the Hookdeck bypass didn't fire.
        allowed_ips="203.0.113.0/24",
        hookdeck_secret=hookdeck_secret,
    )

    @test_app.post("/webhook/github")
    async def webhook(request: Request):  # noqa: ANN202
        return {
            "ok": True,
            "hookdeck_verified": getattr(request.state, "hookdeck_verified", False),
        }

    return test_app


class TestIPAllowlistHookdeckBypass:
    def test_valid_hookdeck_signature_bypasses_allowlist(self) -> None:
        client = TestClient(_make_allowlist_app(), client=("8.8.8.8", 12345))
        body = b'{"action":"opened"}'
        resp = client.post(
            "/webhook/github",
            content=body,
            headers={"x-hookdeck-signature": _hookdeck_sign(body)},
        )
        assert resp.status_code == 200
        assert resp.json()["hookdeck_verified"] is True

    def test_invalid_hookdeck_signature_falls_through_to_403(self) -> None:
        client = TestClient(_make_allowlist_app(), client=("8.8.8.8", 12345))
        resp = client.post(
            "/webhook/github",
            content=b"{}",
            headers={"x-hookdeck-signature": "bogus"},
        )
        assert resp.status_code == 403

    def test_no_header_keeps_existing_behavior(self) -> None:
        client = TestClient(_make_allowlist_app(), client=("8.8.8.8", 12345))
        resp = client.post("/webhook/github", content=b"{}")
        assert resp.status_code == 403

    def test_feature_off_keeps_existing_behavior(self) -> None:
        client = TestClient(_make_allowlist_app(hookdeck_secret=""), client=("8.8.8.8", 12345))
        body = b"{}"
        resp = client.post(
            "/webhook/github",
            content=body,
            headers={"x-hookdeck-signature": _hookdeck_sign(body)},
        )
        assert resp.status_code == 403
