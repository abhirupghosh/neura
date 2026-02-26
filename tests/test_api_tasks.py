"""Tests for the /api/tasks endpoint (NEURA-306)."""

from __future__ import annotations

import hashlib
import hmac
import json

from fastapi.testclient import TestClient

from neura.config import get_settings
from neura.main import app

SECRET = get_settings().GITHUB_WEBHOOK_SECRET


def _sign(body: bytes, secret: str = SECRET) -> str:
    return "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()


def _post_api(client: TestClient, path: str, payload: dict) -> ...:
    """Post a signed JSON request to an API endpoint."""
    body = json.dumps(payload).encode()
    return client.post(
        path,
        content=body,
        headers={
            "content-type": "application/json",
            "x-hub-signature-256": _sign(body),
        },
    )


class TestCreateTask:
    def test_create_task_returns_201(self) -> None:
        client = TestClient(app)
        resp = _post_api(client, "/api/tasks", {
            "title": "Implement feature X",
        })
        assert resp.status_code == 201
        data = resp.json()
        assert data["status"] == "created"
        assert "task_id" in data
        assert len(data["task_id"]) == 32  # uuid hex

    def test_create_task_with_all_fields(self) -> None:
        client = TestClient(app)
        resp = _post_api(client, "/api/tasks", {
            "title": "Fix bug Y",
            "description": "Detailed description of the bug",
            "repo_owner": "abhirupghosh",
            "repo_name": "platform",
            "assignee": "alice",
            "labels": ["bug", "critical"],
        })
        assert resp.status_code == 201
        data = resp.json()
        assert data["status"] == "created"
        assert data["task_id"]

    def test_create_task_empty_title_rejected(self) -> None:
        client = TestClient(app)
        resp = _post_api(client, "/api/tasks", {
            "title": "",
        })
        assert resp.status_code == 422  # validation error

    def test_create_task_missing_title_rejected(self) -> None:
        client = TestClient(app)
        resp = _post_api(client, "/api/tasks", {
            "description": "No title provided",
        })
        assert resp.status_code == 422

    def test_create_task_minimal_payload(self) -> None:
        client = TestClient(app)
        resp = _post_api(client, "/api/tasks", {
            "title": "A",
        })
        assert resp.status_code == 201
        data = resp.json()
        assert data["task_id"]

    def test_task_ids_are_unique(self) -> None:
        client = TestClient(app)
        ids = set()
        for i in range(5):
            resp = _post_api(client, "/api/tasks", {"title": f"Task {i}"})
            assert resp.status_code == 201
            ids.add(resp.json()["task_id"])
        assert len(ids) == 5


class TestLinearWebhookEndpoint:
    """Test the /webhook/linear endpoint via the running app."""

    def test_linear_issue_create(self) -> None:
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
                "x-hub-signature-256": _sign(body),
            },
        )
        assert resp.status_code == 200
        data = resp.json()
        assert data["status"] == "accepted"
        assert data["event_type"] == "issue"
        assert data["action"] == "create"

    def test_linear_comment_create(self) -> None:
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
                "x-hub-signature-256": _sign(body),
            },
        )
        assert resp.status_code == 200
        data = resp.json()
        assert data["event_type"] == "comment"
