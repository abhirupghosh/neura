"""Tests for the /webhook/linear endpoint (NEURA-306).

The legacy ``TestCreateTask`` suite that lived in this file exercised the
global ``POST /api/tasks`` placeholder route. PR 2 of the
tasks-linear-sync stack retired that route in favour of the
project-scoped CRUD covered by ``tests/test_api_projects_tasks.py``.
The Linear webhook tests stay here because they exercise an
orthogonal surface that wasn't affected by the route removal.
"""

from __future__ import annotations

import hashlib
import hmac
import json

from fastapi.testclient import TestClient

from neura.config import get_settings

_settings = get_settings()
SECRET = _settings.GITHUB_WEBHOOK_SECRET
LINEAR_SECRET = _settings.LINEAR_WEBHOOK_SECRET


def _sign_linear(body: bytes) -> str:
    # Linear sends raw hex digest (no "sha256=" prefix), unlike GitHub.
    return hmac.new((LINEAR_SECRET or SECRET).encode(), body, hashlib.sha256).hexdigest()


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
