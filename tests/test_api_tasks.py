"""Tests for the /api/tasks endpoint and /webhook/linear (NEURA-306, NEURA-308)."""

from __future__ import annotations

import hashlib
import hmac
import json
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

from neura.config import get_settings
from neura.server.api import _tasks, api_router
from neura.server.api_auth import get_rate_limiter

_settings = get_settings()
SECRET = _settings.GITHUB_WEBHOOK_SECRET
LINEAR_SECRET = _settings.LINEAR_WEBHOOK_SECRET


def _sign(body: bytes, secret: str = SECRET) -> str:
    return "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()


def _sign_linear(body: bytes) -> str:
    # Linear sends raw hex digest (no "sha256=" prefix), unlike GitHub.
    return hmac.new((LINEAR_SECRET or SECRET).encode(), body, hashlib.sha256).hexdigest()


AUTH_HEADER = {"Authorization": "Bearer test-api-token"}


class TestCreateTask:
    def setup_method(self) -> None:
        _tasks.clear()
        get_rate_limiter().reset()

    def _make_app(self) -> TestClient:
        app = FastAPI()
        app.include_router(api_router)
        return TestClient(app)

    def test_create_task_returns_201(self) -> None:
        with patch(
            "neura.server.api_auth._get_api_auth_token",
            return_value="test-api-token",
        ):
            client = self._make_app()
            resp = client.post(
                "/api/tasks",
                json={"title": "Implement feature X"},
                headers=AUTH_HEADER,
            )
            assert resp.status_code == 201
            data = resp.json()
            assert data["status"] == "created"
            assert "id" in data

    def test_create_task_with_all_fields(self) -> None:
        with patch(
            "neura.server.api_auth._get_api_auth_token",
            return_value="test-api-token",
        ):
            client = self._make_app()
            resp = client.post(
                "/api/tasks",
                json={
                    "title": "Fix bug Y",
                    "description": "Detailed description",
                    "assigned_to": "alice",
                },
                headers=AUTH_HEADER,
            )
            assert resp.status_code == 201
            data = resp.json()
            assert data["status"] == "created"
            assert data["id"]

    def test_create_task_missing_title_rejected(self) -> None:
        with patch(
            "neura.server.api_auth._get_api_auth_token",
            return_value="test-api-token",
        ):
            client = self._make_app()
            resp = client.post(
                "/api/tasks",
                json={"description": "No title provided"},
                headers=AUTH_HEADER,
            )
            assert resp.status_code == 422

    def test_create_task_minimal_payload(self) -> None:
        with patch(
            "neura.server.api_auth._get_api_auth_token",
            return_value="test-api-token",
        ):
            client = self._make_app()
            resp = client.post(
                "/api/tasks",
                json={"title": "A"},
                headers=AUTH_HEADER,
            )
            assert resp.status_code == 201
            data = resp.json()
            assert data["id"]

    def test_task_ids_are_unique(self) -> None:
        with patch(
            "neura.server.api_auth._get_api_auth_token",
            return_value="test-api-token",
        ):
            client = self._make_app()
            ids = set()
            for i in range(5):
                resp = client.post(
                    "/api/tasks",
                    json={"title": f"Task {i}"},
                    headers=AUTH_HEADER,
                )
                assert resp.status_code == 201
                ids.add(resp.json()["id"])
            assert len(ids) == 5

    def test_create_task_empty_title_accepted(self) -> None:
        """Empty title is now accepted (no min_length constraint)."""
        with patch(
            "neura.server.api_auth._get_api_auth_token",
            return_value="test-api-token",
        ):
            client = self._make_app()
            resp = client.post(
                "/api/tasks",
                json={"title": ""},
                headers=AUTH_HEADER,
            )
            assert resp.status_code == 201


class TestLinearWebhookEndpoint:
    """Test the /webhook/linear endpoint via the running app."""

    def test_linear_issue_create(self) -> None:
        from neura.main import app

        # Null the linear_issue_repo on app.state so the webhook handler
        # skips the background DB write — this test only exercises the HTTP
        # contract (HMAC verify + response shape), not the cache update path.
        ctx = getattr(app.state, "ctx", None)
        original_repo = getattr(ctx, "linear_issue_repo", None) if ctx else None
        if ctx is not None:
            ctx.linear_issue_repo = None
        try:
            client = TestClient(app)
            payload = {
                "action": "create",
                "type": "Issue",
                "organizationId": "org-1",
                "data": {
                    "id": "issue-1",
                    "title": "Test issue",
                    "team": {"id": "t-1", "key": "ENG"},
                },
            }
            body = json.dumps(payload).encode()
            resp = client.post(
                "/webhook/linear",
                content=body,
                headers={
                    "content-type": "application/json",
                    "linear-signature": _sign_linear(body),
                },
            )
            assert resp.status_code == 200
            data = resp.json()
            assert data["status"] == "accepted"
            assert data["event_type"] == "issue"
            assert data["action"] == "create"
        finally:
            if ctx is not None:
                ctx.linear_issue_repo = original_repo

    def test_linear_comment_create(self) -> None:
        from neura.main import app

        client = TestClient(app)
        payload = {
            "action": "create",
            "type": "Comment",
            "organizationId": "org-1",
            "data": {
                "id": "comment-1",
                "description": "Nice work!",
                "team": {"id": "t-1", "key": "ENG"},
            },
        }
        body = json.dumps(payload).encode()
        resp = client.post(
            "/webhook/linear",
            content=body,
            headers={
                "content-type": "application/json",
                "linear-signature": _sign_linear(body),
            },
        )
        assert resp.status_code == 200
        data = resp.json()
        assert data["event_type"] == "comment"
