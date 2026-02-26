"""Tests for the webhook server endpoints."""

from __future__ import annotations

import hashlib
import hmac
import json

from fastapi.testclient import TestClient

from runners.main import app
from runners.server.middleware import HMACMiddleware

SECRET = "test-webhook-secret"


def _sign(body: bytes, secret: str = SECRET) -> str:
    return "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()


class TestHealthEndpoint:
    def test_health(self) -> None:
        client = TestClient(app)
        resp = client.get("/health")
        assert resp.status_code == 200
        assert resp.json() == {"status": "ok"}


class TestGitHubWebhookEndpoint:
    def test_pull_request_event(self) -> None:
        client = TestClient(app)
        payload = {
            "action": "opened",
            "repository": {"full_name": "owner/repo"},
            "sender": {"login": "alice"},
            "pull_request": {"number": 1},
        }
        resp = client.post(
            "/webhook/github",
            json=payload,
            headers={"x-github-event": "pull_request"},
        )
        assert resp.status_code == 200
        data = resp.json()
        assert data["status"] == "accepted"
        assert data["event_type"] == "pull_request"
        assert data["action"] == "opened"

    def test_issue_comment_event(self) -> None:
        client = TestClient(app)
        payload = {
            "action": "created",
            "repository": {"full_name": "owner/repo"},
            "sender": {"login": "bob"},
            "issue": {"number": 5, "pull_request": {"url": "..."}},
            "comment": {"body": "/review"},
        }
        resp = client.post(
            "/webhook/github",
            json=payload,
            headers={"x-github-event": "issue_comment"},
        )
        assert resp.status_code == 200
        data = resp.json()
        assert data["event_type"] == "issue_comment"
        assert data["action"] == "created"

    def test_review_comment_event(self) -> None:
        client = TestClient(app)
        payload = {
            "action": "created",
            "repository": {"full_name": "owner/repo"},
            "sender": {"login": "carol"},
            "pull_request": {"number": 10},
            "comment": {"body": "Nice work!"},
        }
        resp = client.post(
            "/webhook/github",
            json=payload,
            headers={"x-github-event": "pull_request_review_comment"},
        )
        assert resp.status_code == 200
        data = resp.json()
        assert data["event_type"] == "pull_request_review_comment"

    def test_returns_200_quickly(self) -> None:
        """Endpoint returns 200 without blocking on downstream processing."""
        client = TestClient(app)
        payload = {
            "action": "opened",
            "repository": {"full_name": "o/r"},
            "sender": {"login": "x"},
            "pull_request": {"number": 1},
        }
        resp = client.post(
            "/webhook/github",
            json=payload,
            headers={"x-github-event": "pull_request"},
        )
        assert resp.status_code == 200

    def test_default_event_header(self) -> None:
        """Missing x-github-event header defaults to 'unknown'."""
        client = TestClient(app)
        payload = {"repository": {"full_name": "o/r"}, "sender": {"login": "x"}}
        resp = client.post("/webhook/github", json=payload)
        assert resp.status_code == 200
        assert resp.json()["event_type"] == "unknown"


class TestWebhookWithHMAC:
    def test_valid_signature_accepted(self) -> None:
        """Webhook with valid HMAC signature is accepted."""
        from fastapi import FastAPI

        from runners.server.app import router as webhook_router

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
