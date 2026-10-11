"""Tests for the webhook server endpoints."""

from __future__ import annotations

import hashlib
import hmac
import json

from fastapi.testclient import TestClient

from neura.config import get_settings
from neura.main import app
from neura.server.middleware import HMACMiddleware

# Use the actual configured secret so signatures match the running app
SECRET = get_settings().GITHUB_WEBHOOK_SECRET


def _disable_github_pr_processor(app_) -> None:
    """Clear the GitHub PR cache repos on the bootstrap ctx.

    These tests assert HTTP-layer behavior (signed payload accepted, returns
    200 quickly). After phase 4 the route schedules a background task that
    upserts into ``github_prs`` via the live DB pool, which isn't connected
    in the unit-test process. Clearing the repos makes the route's
    ``if pr_repo and comment_repo and int_repo`` guard short-circuit so no
    background task is scheduled — the processor itself has its own tests
    (`test_github_webhook_processor.py`, `test_github_webhook_e2e.py`).
    """
    ctx = getattr(app_.state, "ctx", None)
    if ctx is None:
        return
    for attr in ("github_pr_repo", "github_pr_comment_repo"):
        if hasattr(ctx, attr):
            setattr(ctx, attr, None)


def _sign(body: bytes, secret: str = SECRET) -> str:
    return "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()


def _post_webhook(client: TestClient, payload: dict, event: str = "pull_request") -> ...:
    """Helper to post a signed webhook request."""
    body = json.dumps(payload).encode()
    return client.post(
        "/webhook/github",
        content=body,
        headers={
            "content-type": "application/json",
            "x-github-event": event,
            "x-hub-signature-256": _sign(body),
        },
    )


class TestHealthEndpoint:
    # Bootstrap only reports native-session readiness when a database is configured
    # (CI has one, a bare local run does not), so each test pins the ctx attribute.
    def test_health(self, monkeypatch) -> None:
        monkeypatch.setattr(app.state.ctx, "native_session_readiness", None)
        client = TestClient(app)
        resp = client.get("/health")
        assert resp.status_code == 200
        assert resp.json() == {"status": "ok"}

    def test_health_reports_native_session_readiness_without_failing(self, monkeypatch) -> None:
        class _Degraded:
            def health(self) -> dict:
                return {"status": "degraded", "problems": ["encryption_key_missing"]}

        monkeypatch.setattr(app.state.ctx, "native_session_readiness", _Degraded())
        client = TestClient(app)
        resp = client.get("/health")
        assert resp.status_code == 200
        assert resp.json() == {
            "status": "ok",
            "components": {
                "native_sessions": {"status": "degraded", "problems": ["encryption_key_missing"]}
            },
        }


class TestGitHubWebhookEndpoint:
    def test_pull_request_event(self) -> None:
        _disable_github_pr_processor(app)
        client = TestClient(app)
        payload = {
            "action": "opened",
            "repository": {"full_name": "owner/repo"},
            "sender": {"login": "alice"},
            "pull_request": {"number": 1},
        }
        resp = _post_webhook(client, payload, "pull_request")
        assert resp.status_code == 200
        data = resp.json()
        assert data["status"] == "accepted"
        assert data["event_type"] == "pull_request"
        assert data["action"] == "opened"

    def test_issue_comment_event(self) -> None:
        _disable_github_pr_processor(app)
        client = TestClient(app)
        payload = {
            "action": "created",
            "repository": {"full_name": "owner/repo"},
            "sender": {"login": "bob"},
            "issue": {"number": 5, "pull_request": {"url": "..."}},
            "comment": {"body": "/review"},
        }
        resp = _post_webhook(client, payload, "issue_comment")
        assert resp.status_code == 200
        data = resp.json()
        assert data["event_type"] == "issue_comment"
        assert data["action"] == "created"

    def test_review_comment_event(self) -> None:
        _disable_github_pr_processor(app)
        client = TestClient(app)
        payload = {
            "action": "created",
            "repository": {"full_name": "owner/repo"},
            "sender": {"login": "carol"},
            "pull_request": {"number": 10},
            "comment": {"body": "Nice work!"},
        }
        resp = _post_webhook(client, payload, "pull_request_review_comment")
        assert resp.status_code == 200
        data = resp.json()
        assert data["event_type"] == "pull_request_review_comment"

    def test_returns_200_quickly(self) -> None:
        """Endpoint returns 200 without blocking on downstream processing."""
        _disable_github_pr_processor(app)
        client = TestClient(app)
        payload = {
            "action": "opened",
            "repository": {"full_name": "o/r"},
            "sender": {"login": "x"},
            "pull_request": {"number": 1},
        }
        resp = _post_webhook(client, payload, "pull_request")
        assert resp.status_code == 200

    def test_missing_signature_rejected(self) -> None:
        """Webhook without HMAC signature is rejected."""
        client = TestClient(app)
        payload = {"repository": {"full_name": "o/r"}, "sender": {"login": "x"}}
        resp = client.post(
            "/webhook/github",
            json=payload,
            headers={"x-github-event": "push"},
        )
        assert resp.status_code == 401

    def test_invalid_signature_rejected(self) -> None:
        """Webhook with wrong HMAC signature is rejected."""
        client = TestClient(app)
        payload = {"repository": {"full_name": "o/r"}, "sender": {"login": "x"}}
        body = json.dumps(payload).encode()
        resp = client.post(
            "/webhook/github",
            content=body,
            headers={
                "content-type": "application/json",
                "x-github-event": "push",
                "x-hub-signature-256": (
                    "sha256=0000000000000000000000000000000000000000000000000000000000000000"
                ),
            },
        )
        assert resp.status_code == 401


class TestWebhookWithHMAC:
    def test_valid_signature_accepted(self) -> None:
        """Webhook with valid HMAC signature is accepted."""
        from fastapi import FastAPI

        from neura.server.app import router as webhook_router

        test_app = FastAPI()
        test_app.include_router(webhook_router)
        test_app.add_middleware(HMACMiddleware, secret=SECRET)
        client = TestClient(test_app)

        payload = {
            "action": "opened",
            "repository": {"full_name": "o/r"},
            "sender": {"login": "x"},
            "pull_request": {"number": 1},
        }
        body = json.dumps(payload).encode()
        resp = client.post(
            "/webhook/github",
            content=body,
            headers={
                "content-type": "application/json",
                "x-github-event": "pull_request",
                "x-hub-signature-256": _sign(body),
            },
        )
        assert resp.status_code == 200
