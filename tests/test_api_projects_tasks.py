"""Tests for project-scoped task CRUD endpoints.

These cover the routes added in PR 2 of the tasks-linear-sync stack
(``POST /api/projects/{id}/tasks``, ``PATCH``, ``DELETE`` and the
refactored ``GET``). The fixtures here intentionally bypass real
auth/database wiring and exercise the route handlers against an
in-memory fake task repo + a fake project membership repo so the
tests stay deterministic, sub-second, and don't require MySQL.
"""

from __future__ import annotations

import asyncio
import json
import uuid
from collections.abc import Callable
from typing import Any

from fastapi import FastAPI, Request
from fastapi.testclient import TestClient
from starlette.middleware.base import BaseHTTPMiddleware

from neura.server.api_auth import api_auth_dependency, rate_limit_dependency
from neura.server.api_projects import project_router

# ---------------------------------------------------------------------------
# Fakes
# ---------------------------------------------------------------------------


class FakeProjectRepo:
    def __init__(self, project_ids: tuple[str, ...] = ("p1", "p2")) -> None:
        self._project_ids = set(project_ids)

    async def get(self, project_id: str) -> dict[str, Any] | None:
        if project_id in self._project_ids:
            return {"project_id": project_id, "project_slug": project_id}
        return None


class FakeMemberRepo:
    """Returns whatever role the test setup configured for (project, user)."""

    def __init__(self, roles: dict[tuple[str, str], str]) -> None:
        self.roles = roles

    async def get_role(self, project_id: str, user_id: str) -> str | None:
        return self.roles.get((project_id, user_id))


class FakeTaskRepo:
    """Minimal in-memory stand-in for :class:`TaskRepository`.

    Mirrors the surface that the API layer touches: ``create``, ``get``,
    ``update``, ``delete``, ``list_by_project``. The query semantics
    (status filter, include_canceled, pagination) match the real repo
    closely enough that the route tests catch routing/encoding bugs
    without dragging the database into every test.
    """

    def __init__(self) -> None:
        self.rows: dict[str, dict[str, Any]] = {}

    async def create(self, task_id: str, **fields: Any) -> dict[str, Any]:
        # The real repo's ``create`` validates column names; the fake
        # only needs to mirror the payload back as a row.
        row: dict[str, Any] = {"id": task_id, **fields}
        self.rows[task_id] = row
        return row

    async def get(self, task_id: str) -> dict[str, Any] | None:
        return self.rows.get(task_id)

    async def update(self, task_id: str, **fields: Any) -> dict[str, Any] | None:
        row = self.rows.get(task_id)
        if row is None:
            return None
        row.update(fields)
        return row

    async def delete(self, task_id: str) -> bool:
        return self.rows.pop(task_id, None) is not None

    async def list_by_project(
        self,
        project_id: str,
        *,
        status: str | None = None,
        include_canceled: bool = False,
        page: int = 1,
        per_page: int = 50,
        offset: int | None = None,
    ) -> tuple[list[dict[str, Any]], int]:
        items = [r for r in self.rows.values() if r.get("project_id") == project_id]
        if not include_canceled:
            items = [r for r in items if r.get("linear_workflow_state_type") != "canceled"]
        if status is not None:
            items = [r for r in items if r.get("status") == status]
        # Stable sort to make pagination deterministic.
        items.sort(key=lambda r: r["id"])
        total = len(items)
        start = offset if offset is not None else (page - 1) * per_page
        return items[start : start + per_page], total


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


def _user(user_id: str = "owner") -> dict[str, Any]:
    return {"id": user_id, "is_active": True, "role": "user"}


class _UserMiddleware(BaseHTTPMiddleware):
    def __init__(self, app, user_id: str) -> None:
        super().__init__(app)
        self.user_id = user_id

    async def dispatch(self, request: Request, call_next: Callable):
        request.state.user = _user(self.user_id)
        return await call_next(request)


def _build_client(
    *,
    user_id: str,
    roles: dict[tuple[str, str], str] | None = None,
    task_repo: FakeTaskRepo | None = None,
    projects: tuple[str, ...] = ("p1", "p2"),
) -> tuple[TestClient, FakeTaskRepo]:
    if roles is None:
        roles = {("p1", "owner"): "owner", ("p2", "owner"): "owner"}
    if task_repo is None:
        task_repo = FakeTaskRepo()

    app = FastAPI()
    app.state.ctx = type(
        "Ctx",
        (),
        {
            "project_repo": FakeProjectRepo(projects),
            "project_member_repo": FakeMemberRepo(roles),
            "task_repo": task_repo,
            # Other routes in api_projects touch these — provide harmless stubs.
            "project_integration_repo": None,
            "db_pool": None,
        },
    )()
    app.include_router(project_router)
    app.dependency_overrides[api_auth_dependency] = lambda: "test-token"
    app.dependency_overrides[rate_limit_dependency] = lambda: None
    app.add_middleware(_UserMiddleware, user_id=user_id)
    return TestClient(app), task_repo


# ---------------------------------------------------------------------------
# POST
# ---------------------------------------------------------------------------


def test_post_creates_task() -> None:
    client, repo = _build_client(user_id="owner")
    resp = client.post(
        "/api/projects/p1/tasks",
        json={
            "title": "Ship task CRUD",
            "description": "do the thing",
            "priority": 2,
            "labels": ["api", "tasks"],
        },
    )
    assert resp.status_code == 201
    body = resp.json()
    assert body["title"] == "Ship task CRUD"
    assert body["description"] == "do the thing"
    assert body["priority"] == 2
    assert body["labels"] == ["api", "tasks"]
    assert body["project_id"] == "p1"
    # The route generated a uuid hex id and persisted it.
    assert body["id"]
    uuid.UUID(body["id"])  # parses without raising
    persisted = repo.rows[body["id"]]
    # labels are stored as JSON in the column
    assert json.loads(persisted["labels_json"]) == ["api", "tasks"]


def test_post_requires_editor() -> None:
    """A viewer attempting to create returns 404 (not 403)."""
    client, _ = _build_client(
        user_id="viewer",
        roles={("p1", "viewer"): "viewer"},
    )
    resp = client.post(
        "/api/projects/p1/tasks",
        json={"title": "denied"},
    )
    assert resp.status_code == 404


def test_post_rejects_unknown_body_project_id() -> None:
    """Contract: the body cannot redirect the row at another project.

    ``TaskCreateRequest`` doesn't declare a ``project_id`` field, so
    Pydantic silently drops the spurious key (the default is
    ``extra='ignore'``). The new row is anchored to the path's
    ``project_id``, never the body's.
    """
    client, repo = _build_client(user_id="owner")
    resp = client.post(
        "/api/projects/p1/tasks",
        json={"title": "anchored to path", "project_id": "p2"},
    )
    assert resp.status_code == 201
    body = resp.json()
    assert body["project_id"] == "p1"
    assert repo.rows[body["id"]]["project_id"] == "p1"


# ---------------------------------------------------------------------------
# PATCH
# ---------------------------------------------------------------------------


async def _seed_task(repo: FakeTaskRepo, **overrides: Any) -> str:
    task_id = overrides.pop("id", uuid.uuid4().hex)
    fields = {
        "project_id": "p1",
        "title": "seed",
        "status": "pending",
        "labels_json": "[]",
        "source": "api",
    }
    fields.update(overrides)
    await repo.create(task_id, **fields)
    return task_id


def test_patch_updates_fields() -> None:

    client, repo = _build_client(user_id="owner")
    task_id = asyncio.run(_seed_task(repo))
    resp = client.patch(
        f"/api/projects/p1/tasks/{task_id}",
        json={"title": "renamed", "status": "in_progress"},
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["title"] == "renamed"
    assert body["status"] == "in_progress"
    assert repo.rows[task_id]["title"] == "renamed"
    assert repo.rows[task_id]["status"] == "in_progress"


def test_patch_cross_project_404() -> None:
    """A task seeded under p1 cannot be patched via p2's URL."""

    client, repo = _build_client(
        user_id="owner",
        roles={
            ("p1", "owner"): "owner",
            ("p2", "owner"): "owner",
        },
    )
    task_id = asyncio.run(_seed_task(repo, project_id="p1"))
    resp = client.patch(
        f"/api/projects/p2/tasks/{task_id}",
        json={"title": "should not happen"},
    )
    assert resp.status_code == 404
    # Row is untouched.
    assert repo.rows[task_id]["title"] == "seed"


def test_patch_labels_round_trip() -> None:
    """Labels are decoded JSON on the response side and re-encoded on write."""

    client, repo = _build_client(user_id="owner")
    task_id = asyncio.run(_seed_task(repo))
    resp = client.patch(
        f"/api/projects/p1/tasks/{task_id}",
        json={"labels": ["a", "b"]},
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["labels"] == ["a", "b"]
    # Column is JSON-encoded text.
    assert json.loads(repo.rows[task_id]["labels_json"]) == ["a", "b"]


# ---------------------------------------------------------------------------
# DELETE
# ---------------------------------------------------------------------------


def test_delete_owner_only() -> None:
    """Editor cannot delete; owner can. Editor sees 404 via not_found_on_denied."""

    # Editor: not enough authority — 404 (note: 404, not 403, by design).
    repo = FakeTaskRepo()
    task_id = asyncio.run(_seed_task(repo))
    editor_client, _ = _build_client(
        user_id="editor",
        roles={("p1", "editor"): "editor"},
        task_repo=repo,
    )
    resp = editor_client.delete(f"/api/projects/p1/tasks/{task_id}")
    assert resp.status_code == 404
    assert task_id in repo.rows

    # Owner: 204 and the row is gone.
    owner_client, _ = _build_client(
        user_id="owner",
        roles={("p1", "owner"): "owner"},
        task_repo=repo,
    )
    resp = owner_client.delete(f"/api/projects/p1/tasks/{task_id}")
    assert resp.status_code == 204
    assert resp.content == b""
    assert task_id not in repo.rows


# ---------------------------------------------------------------------------
# GET (list)
# ---------------------------------------------------------------------------


def test_get_list_pagination_and_filter() -> None:
    """Create 30 tasks across two statuses; verify pagination + filter."""

    client, repo = _build_client(user_id="owner")

    async def _seed() -> None:
        for i in range(30):
            status = "in_progress" if i % 2 == 0 else "pending"
            await _seed_task(
                repo,
                id=f"t-{i:02d}",
                title=f"Task {i}",
                status=status,
            )

    asyncio.run(_seed())

    # Page 2, per_page 10 → 10 items.
    resp = client.get("/api/projects/p1/tasks?page=2&per_page=10")
    assert resp.status_code == 200
    body = resp.json()
    assert body["total"] == 30
    assert body["page"] == 2
    assert body["per_page"] == 10
    assert len(body["items"]) == 10

    # Filter by status=in_progress → 15 items total, page size respected.
    resp = client.get("/api/projects/p1/tasks?status=in_progress&per_page=50")
    body = resp.json()
    assert body["total"] == 15
    assert all(item["status"] == "in_progress" for item in body["items"])


def test_get_list_include_canceled_toggle() -> None:
    """Default omits canceled rows; ?include_canceled=true includes them."""

    client, repo = _build_client(user_id="owner")

    async def _seed() -> None:
        await _seed_task(repo, id="live", title="alive")
        await _seed_task(
            repo,
            id="dead",
            title="canceled",
            linear_workflow_state_type="canceled",
        )

    asyncio.run(_seed())

    # Default: canceled row is hidden.
    resp = client.get("/api/projects/p1/tasks")
    body = resp.json()
    assert body["total"] == 1
    assert {item["id"] for item in body["items"]} == {"live"}

    # Explicit opt-in: both rows surface.
    resp = client.get("/api/projects/p1/tasks?include_canceled=true")
    body = resp.json()
    assert body["total"] == 2
    assert {item["id"] for item in body["items"]} == {"live", "dead"}


def test_get_list_viewer_can_read() -> None:
    """A viewer-role member can list tasks (read access)."""

    repo = FakeTaskRepo()

    async def _seed() -> None:
        await _seed_task(repo, id="t-1", title="visible")

    asyncio.run(_seed())

    client, _ = _build_client(
        user_id="viewer",
        roles={("p1", "viewer"): "viewer"},
        task_repo=repo,
    )
    resp = client.get("/api/projects/p1/tasks")
    assert resp.status_code == 200
    assert resp.json()["total"] == 1
