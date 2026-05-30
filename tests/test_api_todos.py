"""Tests for the web to-do list HTTP read/write router (project 016).

The router is a thin owner-scoped surface over ``TodoRepository``; these
tests use an in-memory fake repo that mirrors the repo's owner-gating
contract (every read/write requires ``owner_user_id``; a foreign or unknown
id returns ``None``) so we can assert:

* owner-scoping is threaded into every call (no un-scoped path);
* a mutation against an unknown/foreign id returns 404, never a leak;
* the response shape (priority float, source backlinks) is correct.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

from fastapi import FastAPI, Request
from fastapi.testclient import TestClient
from starlette.middleware.base import BaseHTTPMiddleware

from neura.db.models.user import User
from neura.server import api_todos
from neura.server.api_auth import api_auth_dependency


class FakeTodoRepo:
    """Owner-scoped in-memory stand-in for ``TodoRepository``."""

    def __init__(self) -> None:
        self.todos: dict[str, dict[str, Any]] = {}
        self.sources: dict[str, list[dict[str, Any]]] = {}
        self._seq = 0

    def _new_id(self) -> str:
        self._seq += 1
        return f"todo-{self._seq}"

    async def create_todo(
        self,
        *,
        owner_user_id: str,
        title: str,
        event_kind: str = "captured",
        actor: str = "user",
        actor_user_id: str | None = None,
        notes: str | None = None,
        status: str | None = None,
        due_at: datetime | None = None,
        due_is_inferred: bool = False,
        confidence: Any = None,
        event_payload: dict[str, Any] | None = None,
        source: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        todo_id = self._new_id()
        now = datetime.now(UTC)
        row = {
            "id": todo_id,
            "owner_user_id": owner_user_id,
            "title": title,
            "notes": notes,
            "status": "active" if event_kind == "captured" else "suggested",
            "due_at": due_at,
            "due_is_inferred": due_is_inferred,
            "defer_until": None,
            "confidence": confidence,
            "created_at": now,
            "updated_at": now,
            "completed_at": None,
            "completed_by": None,
            "priority_score": None,
        }
        self.todos[todo_id] = row
        self.sources[todo_id] = []
        if source is not None:
            self.sources[todo_id].append(
                {
                    "id": f"src-{todo_id}",
                    "source_type": source.get("source_type", "manual"),
                    "source_ref": source.get("source_ref"),
                    "raw_excerpt": source.get("raw_excerpt"),
                    "captured_via": source.get("captured_via"),
                    "captured_at": now,
                }
            )
        return dict(row)

    async def get(self, todo_id: str, *, owner_user_id: str) -> dict[str, Any] | None:
        row = self.todos.get(todo_id)
        if row is None or row["owner_user_id"] != owner_user_id:
            return None
        return dict(row)

    async def list_todos(
        self,
        *,
        owner_user_id: str,
        status: str | None = None,
        include_terminal: bool = False,
    ) -> list[dict[str, Any]]:
        out = []
        for row in self.todos.values():
            if row["owner_user_id"] != owner_user_id:
                continue
            if status is not None and row["status"] != status:
                continue
            if (
                status is None
                and not include_terminal
                and row["status"] in ("done", "dismissed")
            ):
                continue
            out.append(dict(row))
        return out

    async def list_sources(
        self, todo_id: str, *, owner_user_id: str
    ) -> list[dict[str, Any]]:
        row = self.todos.get(todo_id)
        if row is None or row["owner_user_id"] != owner_user_id:
            return []
        return [dict(s) for s in self.sources.get(todo_id, [])]

    async def _mutate(
        self, todo_id: str, owner_user_id: str, **changes: Any
    ) -> dict[str, Any] | None:
        row = self.todos.get(todo_id)
        if row is None or row["owner_user_id"] != owner_user_id:
            return None
        row.update(changes)
        return dict(row)

    async def complete(
        self, todo_id: str, *, owner_user_id: str, actor: str = "user", actor_user_id=None
    ):
        return await self._mutate(todo_id, owner_user_id, status="done")

    async def dismiss(
        self, todo_id: str, *, owner_user_id: str, actor: str = "user", actor_user_id=None
    ):
        return await self._mutate(todo_id, owner_user_id, status="dismissed")

    async def snooze(self, todo_id: str, *, owner_user_id: str, actor_user_id, defer_until):
        return await self._mutate(
            todo_id, owner_user_id, status="snoozed", defer_until=defer_until
        )

    async def edit_due(self, todo_id: str, *, owner_user_id: str, actor_user_id, due_at):
        return await self._mutate(
            todo_id, owner_user_id, due_at=due_at, due_is_inferred=False
        )


class UserMiddleware(BaseHTTPMiddleware):
    def __init__(self, app, user_id: str = "u1") -> None:
        super().__init__(app)
        self.user_id = user_id

    async def dispatch(self, request: Request, call_next: Callable):
        request.state.user = User(
            id=self.user_id,
            email=f"{self.user_id}@example.com",
            name=f"User {self.user_id}",
            password_hash="x",
            api_token=None,
            role="agent",
            agent_slot=None,
            is_active=True,
            created_at=None,  # type: ignore[arg-type]
            updated_at=None,  # type: ignore[arg-type]
        )
        return await call_next(request)


def _client(repo: FakeTodoRepo, user_id: str = "u1") -> TestClient:
    app = FastAPI()
    app.state.ctx = type("Ctx", (), {"todo_repo": repo})()
    app.add_middleware(UserMiddleware, user_id=user_id)
    app.dependency_overrides[api_auth_dependency] = lambda: "test-api-token"
    api_todos.register_todos_api(app)
    return TestClient(app)


def test_create_and_list_todo() -> None:
    repo = FakeTodoRepo()
    client = _client(repo)

    created = client.post("/api/todos", json={"title": "Ship the brief"})
    assert created.status_code == 201
    body = created.json()
    assert body["title"] == "Ship the brief"
    assert body["status"] == "active"
    # The manual source backlink is attached.
    assert body["sources"][0]["source_type"] == "manual"

    listed = client.get("/api/todos")
    assert listed.status_code == 200
    assert [t["id"] for t in listed.json()] == [body["id"]]


def test_list_is_owner_scoped() -> None:
    repo = FakeTodoRepo()
    # u1 owns one, u2 owns another.
    c1 = _client(repo, user_id="u1")
    c2 = _client(repo, user_id="u2")
    c1.post("/api/todos", json={"title": "mine"})
    c2.post("/api/todos", json={"title": "theirs"})

    u1_list = c1.get("/api/todos").json()
    assert [t["title"] for t in u1_list] == ["mine"]
    u2_list = c2.get("/api/todos").json()
    assert [t["title"] for t in u2_list] == ["theirs"]


def test_get_foreign_todo_returns_404() -> None:
    repo = FakeTodoRepo()
    c1 = _client(repo, user_id="u1")
    c2 = _client(repo, user_id="u2")
    created = c1.post("/api/todos", json={"title": "mine"}).json()

    # u2 cannot read u1's row — 404, not a leak.
    assert c2.get(f"/api/todos/{created['id']}").status_code == 404
    # And cannot mutate it either.
    assert (
        c2.post(f"/api/todos/{created['id']}/complete").status_code == 404
    )


def test_complete_snooze_due_dismiss() -> None:
    repo = FakeTodoRepo()
    client = _client(repo)
    todo_id = client.post("/api/todos", json={"title": "x"}).json()["id"]

    due = "2026-06-01T09:00:00+00:00"
    assert client.post(f"/api/todos/{todo_id}/due", json={"due_at": due}).status_code == 200

    snoozed = client.post(
        f"/api/todos/{todo_id}/snooze",
        json={"defer_until": "2026-06-02T09:00:00+00:00"},
    )
    assert snoozed.status_code == 200
    assert snoozed.json()["status"] == "snoozed"

    done = client.post(f"/api/todos/{todo_id}/complete")
    assert done.status_code == 200
    assert done.json()["status"] == "done"

    # Terminal rows drop out of the default list.
    assert client.get("/api/todos").json() == []


def test_priority_score_is_floated() -> None:
    repo = FakeTodoRepo()
    client = _client(repo)
    created = client.post("/api/todos", json={"title": "x"}).json()
    # Inject a Decimal priority the way the real read path folds it.
    repo.todos[created["id"]]["priority_score"] = Decimal("1.5")

    got = client.get(f"/api/todos/{created['id']}").json()
    assert got["priority_score"] == 1.5


def test_mutation_on_unknown_id_returns_404() -> None:
    repo = FakeTodoRepo()
    client = _client(repo)
    assert client.post("/api/todos/nope/complete").status_code == 404
    assert client.get("/api/todos/nope").status_code == 404


def test_storage_unconfigured_returns_503() -> None:
    app = FastAPI()
    app.state.ctx = type("Ctx", (), {"todo_repo": None})()
    app.add_middleware(UserMiddleware)
    app.dependency_overrides[api_auth_dependency] = lambda: "test-api-token"
    api_todos.register_todos_api(app)
    client = TestClient(app)
    assert client.get("/api/todos").status_code == 503
