"""``GET /api/admin/review-mcp/feedback``: admin only, newest first, filtered by kind."""

from __future__ import annotations

from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi import FastAPI, Request
from fastapi.testclient import TestClient

from neura.server.api_auth import read_rate_limit_dependency
from neura.server.api_review_mcp_feedback import review_mcp_feedback_router


class _Store:
    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []

    async def list_feedback(self, *, kind, limit, offset, tenant_id):
        self.calls.append({"kind": kind, "limit": limit, "offset": offset, "tenant": tenant_id})
        row = {
            "id": "fb-1",
            "kind": "tool",
            "created_at": datetime(2026, 11, 18, tzinfo=UTC),
            "user_id": "u-1",
            "user_email": "a@abhirupghosh.com",
            "tool_name": "get_review",
            "problem": "<script>not markup</script>",
            "severity": "low",
            "tenant_id": "platform",
        }
        return [row], 1


def _client(role: str | None, store: _Store) -> TestClient:
    app = FastAPI()
    app.state.ctx = SimpleNamespace(review_mcp_store=store, db_pool=None)

    @app.middleware("http")
    async def _user(request: Request, call_next: Any) -> Any:
        if role is not None:
            request.state.user = {"id": "u-1", "role": role, "is_active": True}
        request.state.tenant_id = "platform"
        return await call_next(request)

    app.include_router(review_mcp_feedback_router)
    app.dependency_overrides[read_rate_limit_dependency] = lambda: "token"
    return TestClient(app)


def test_admin_lists_feedback() -> None:
    store = _Store()
    resp = _client("admin", store).get("/api/admin/review-mcp/feedback?kind=tool&limit=5")
    assert resp.status_code == 200
    body = resp.json()
    assert body["total"] == 1 and body["limit"] == 5
    assert body["items"][0]["tool_name"] == "get_review"
    assert body["items"][0]["problem"] == "<script>not markup</script>"
    assert "tenant_id" not in body["items"][0]
    assert store.calls == [{"kind": "tool", "limit": 5, "offset": 0, "tenant": "platform"}]


@pytest.mark.parametrize(("role", "status"), [("viewer", 403), (None, 401)])
def test_non_admins_are_refused(role: str | None, status: int) -> None:
    store = _Store()
    assert _client(role, store).get("/api/admin/review-mcp/feedback").status_code == status
    assert store.calls == []


def test_unknown_kind_is_rejected() -> None:
    resp = _client("admin", _Store()).get("/api/admin/review-mcp/feedback?kind=other")
    assert resp.status_code == 422
