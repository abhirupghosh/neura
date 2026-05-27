"""Tests for the fan-out resolver + tick-endpoint fan-out path (NEURA-615 Phase 4b)."""

from __future__ import annotations

import hashlib
import hmac
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from neura.automations.scheduler import resolve_fan_out
from neura.config import get_settings
from neura.server.api_automations import automations_tick_router

# ---------------------------------------------------------------------------
# Fakes
# ---------------------------------------------------------------------------


class _FakeIdentityRepo:
    """Identity link table double — matches the
    :class:`UserIdentityLinkRepository.lookup_by_external` contract."""

    def __init__(self, links: dict[str, dict[str, Any]]) -> None:
        # ``links`` keyed by Notion person id.
        self._links = links

    async def lookup_by_external(self, provider: str, external_id: str) -> dict[str, Any] | None:
        if provider != "notion":
            return None
        return self._links.get(external_id)


class _FakeNotionClient:
    """Notion client double exposing the resolver's ``_request`` surface."""

    def __init__(self, pages: list[dict[str, Any]]) -> None:
        self._pages = pages

    async def _request(  # noqa: D401, ANN401 - mirrors the real shape
        self,
        method: str,
        path: str,
        *,
        json: dict[str, Any] | None = None,
        params: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        # The resolver only hits ``POST /databases/{id}/query``.
        return {"results": self._pages, "has_more": False, "next_cursor": None}


def _people_page(*persons: dict[str, Any]) -> dict[str, Any]:
    """Build a fake Notion DB page with a People property."""
    return {
        "id": "fake-page",
        "properties": {
            "People": {
                "type": "people",
                "people": list(persons),
            }
        },
    }


def _notion_person(pid: str, *, name: str = "", email: str | None = None) -> dict[str, Any]:
    person: dict[str, Any] = {"id": pid, "name": name, "type": "person"}
    if email is not None:
        person["person"] = {"email": email}
    return person


# ---------------------------------------------------------------------------
# Direct resolver tests
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_resolve_fan_out_notion_path() -> None:
    pages = [
        _people_page(
            _notion_person("p1", name="Alice", email="alice@example.com"),
            _notion_person("p2", name="Bob", email="bob@example.com"),
        ),
        _people_page(
            _notion_person("p2", name="Bob", email="bob@example.com"),
            _notion_person("p3", name="Charlie", email="charlie@example.com"),
        ),
    ]
    notion = _FakeNotionClient(pages)
    identity = _FakeIdentityRepo(
        {
            "p1": {"user_id": "u1", "external_email": "alice@example.com"},
            "p3": {"user_id": "u3", "external_email": "charlie@example.com"},
        }
    )
    automation_row = {
        "id": "auto-x",
        "fan_out": {
            "strategy": "for_each",
            "var": "person",
            "source": "notion_people_in_db",
        },
        "inputs": {"meetings_db_id": "db-y"},
    }
    resolved = await resolve_fan_out(
        automation_row,
        notion_client=notion,
        identity_repo=identity,
    )
    ids = sorted([r["person_id"] for r in resolved])
    assert ids == ["p1", "p3"]
    # p2 is in two pages but only once in the result — dedup test.
    assert len({r["person_id"] for r in resolved}) == len(resolved)
    by_id = {r["person_id"]: r for r in resolved}
    assert by_id["p1"]["user_id"] == "u1"
    assert by_id["p1"]["person_name"] == "Alice"
    assert by_id["p1"]["person_email"] == "alice@example.com"


@pytest.mark.asyncio
async def test_resolve_fan_out_skips_unlinked() -> None:
    pages = [
        _people_page(
            _notion_person("linked", name="Alice"),
            _notion_person("unlinked", name="Bob"),
        )
    ]
    notion = _FakeNotionClient(pages)
    identity = _FakeIdentityRepo({"linked": {"user_id": "u-linked"}})
    automation_row = {
        "id": "auto-x",
        "fan_out": {"strategy": "for_each", "source": "notion_people_in_db"},
        "inputs": {"meetings_db_id": "db-y"},
    }
    resolved = await resolve_fan_out(
        automation_row,
        notion_client=notion,
        identity_repo=identity,
    )
    assert [r["person_id"] for r in resolved] == ["linked"]


@pytest.mark.asyncio
async def test_resolve_fan_out_static_list_strategy() -> None:
    identity = _FakeIdentityRepo({"p-static": {"user_id": "u-static"}})
    automation_row = {
        "id": "auto-x",
        "fan_out": {
            "strategy": "for_each",
            "source": "static_list",
            "static_list": [
                {"id": "p-static", "name": "Static", "email": "s@example.com"},
                {"id": "p-missing"},  # No identity link — dropped.
            ],
        },
    }
    resolved = await resolve_fan_out(
        automation_row,
        notion_client=None,
        identity_repo=identity,
    )
    assert [r["person_id"] for r in resolved] == ["p-static"]
    assert resolved[0]["person_name"] == "Static"
    assert resolved[0]["person_email"] == "s@example.com"


@pytest.mark.asyncio
async def test_resolve_fan_out_no_fan_out_returns_empty() -> None:
    identity = _FakeIdentityRepo({})
    resolved = await resolve_fan_out(
        {"id": "auto", "fan_out": None, "inputs": {}},
        notion_client=None,
        identity_repo=identity,
    )
    assert resolved == []


@pytest.mark.asyncio
async def test_resolve_fan_out_missing_meetings_db_id() -> None:
    identity = _FakeIdentityRepo({})
    automation_row = {
        "id": "auto",
        "fan_out": {"strategy": "for_each", "source": "notion_people_in_db"},
        "inputs": {},
    }
    resolved = await resolve_fan_out(
        automation_row,
        notion_client=_FakeNotionClient([]),
        identity_repo=identity,
    )
    assert resolved == []


@pytest.mark.asyncio
async def test_resolve_fan_out_unsupported_strategy() -> None:
    identity = _FakeIdentityRepo({})
    automation_row = {
        "id": "auto",
        "fan_out": {"strategy": "broadcast", "source": "notion_people_in_db"},
        "inputs": {"meetings_db_id": "db"},
    }
    resolved = await resolve_fan_out(
        automation_row,
        notion_client=_FakeNotionClient([]),
        identity_repo=identity,
    )
    assert resolved == []


# ---------------------------------------------------------------------------
# Tick endpoint integration — fan-out path
# ---------------------------------------------------------------------------


def _signature(body: bytes, secret: str) -> str:
    return "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()


def _fake_claim(rows: list[dict[str, Any]]):
    """Mirror the real ``claim_due_and_advance`` semantics for tests."""

    async def _impl(now, advance_fn, limit=100):  # noqa: ARG001
        claimed: list[dict[str, Any]] = []
        for row in rows:
            try:
                advance_fn(row)
            except Exception:  # noqa: BLE001
                continue
            claimed.append(row)
        return claimed

    return AsyncMock(side_effect=_impl)


def _build_app(*, automation_repo, run_repo, queue_manager, identity_repo=None) -> FastAPI:
    app = FastAPI()
    app.include_router(automations_tick_router)
    app.state.ctx = SimpleNamespace(
        automation_repo=automation_repo,
        automation_run_repo=run_repo,
        queue_manager=queue_manager,
        user_identity_link_repo=identity_repo,
    )
    return app


@pytest.fixture
def _enable_automations(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("AUTOMATIONS_ENABLED", "true")
    monkeypatch.setenv("AUTOMATIONS_TICK_SECRET", "tick-secret")
    monkeypatch.setenv("GITHUB_WEBHOOK_SECRET", "test-secret")
    monkeypatch.setenv("NOTION_TOKEN", "")  # force the resolver to short-circuit
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


class _RunRepoFake:
    """Minimal in-memory automation_runs double."""

    def __init__(self) -> None:
        self.rows: dict[str, dict[str, Any]] = {}
        self._counter = 0
        self.status_updates: list[tuple[str, dict[str, Any]]] = []

    async def create(
        self,
        *,
        automation_id: str,
        scheduled_for,
        fan_out_key: str = "",
        parent_run_id: str | None = None,
        fan_out_context: dict[str, Any] | None = None,
        inputs_resolved: dict[str, Any] | None = None,
    ) -> dict[str, Any] | None:
        key = (automation_id, scheduled_for, fan_out_key)
        for row in self.rows.values():
            if (row["automation_id"], row["scheduled_for"], row["fan_out_key"]) == key:
                return None  # conflict
        self._counter += 1
        run_id = f"run-{self._counter}"
        row = {
            "id": run_id,
            "automation_id": automation_id,
            "scheduled_for": scheduled_for,
            "fan_out_key": fan_out_key,
            "parent_run_id": parent_run_id,
            "fan_out_context": fan_out_context,
            "inputs_resolved": inputs_resolved or {},
            "status": "queued",
        }
        self.rows[run_id] = row
        return row

    async def update_status(self, run_id: str, **fields) -> None:
        self.status_updates.append((run_id, fields))
        row = self.rows.get(run_id)
        if row is not None:
            row.update(fields)


def test_tick_fan_out_spawns_one_child_per_resolved_person(
    monkeypatch: pytest.MonkeyPatch, _enable_automations
) -> None:
    """A fan-out automation lands one parent + N children for N resolved persons."""
    auto_repo = AsyncMock()
    fan_out_row = {
        "id": "auto-fan",
        "schedule_cron": "0 9 * * *",
        "schedule_tz": "UTC",
        "inputs": {"meetings_db_id": "db-1"},
        "tool_grants": {"dollar_cap": 2.0},
        "fan_out": {
            "strategy": "for_each",
            "source": "static_list",
            "static_list": [
                {"id": "p1", "name": "Alice"},
                {"id": "p2", "name": "Bob"},
            ],
        },
    }
    auto_repo.claim_due_and_advance = _fake_claim([fan_out_row])
    run_repo = _RunRepoFake()
    queue = AsyncMock()
    queue.enqueue_automation_run = AsyncMock(return_value="job")

    identity = _FakeIdentityRepo(
        {
            "p1": {"user_id": "u1", "external_email": "alice@example.com"},
            "p2": {"user_id": "u2", "external_email": "bob@example.com"},
        }
    )

    app = _build_app(
        automation_repo=auto_repo,
        run_repo=run_repo,
        queue_manager=queue,
        identity_repo=identity,
    )
    client = TestClient(app)
    body = b""
    resp = client.post(
        "/automations/tick",
        content=body,
        headers={"X-Automations-Tick-Signature": _signature(body, "tick-secret")},
    )
    assert resp.status_code == 200
    payload = resp.json()
    assert payload["fan_out_parents"] == 1
    assert payload["enqueued"] == 2  # one per child
    assert payload["skipped_conflict"] == 0
    # The parent is fan_out_key='__parent__' and was marked succeeded.
    parents = [r for r in run_repo.rows.values() if r["fan_out_key"] == "__parent__"]
    assert len(parents) == 1
    parent_id = parents[0]["id"]
    # Children carry parent_run_id + person key.
    children = [r for r in run_repo.rows.values() if r["fan_out_key"].startswith("person:")]
    assert len(children) == 2
    assert all(c["parent_run_id"] == parent_id for c in children)
    # Per-child cap = 2.0 / 2 = 1.0
    caps = sorted(c["inputs_resolved"]["dollar_cap"] for c in children)
    assert caps == [1.0, 1.0]
    # Children carry fan_out_context with the resolved user mapping.
    contexts = {c["fan_out_context"]["person_id"]: c["fan_out_context"] for c in children}
    assert contexts["p1"]["user_id"] == "u1"
    assert contexts["p2"]["user_id"] == "u2"
    # Queue saw both children enqueued.
    assert queue.enqueue_automation_run.await_count == 2


def test_tick_fan_out_parent_conflict_counted_as_skipped(
    monkeypatch: pytest.MonkeyPatch, _enable_automations
) -> None:
    """A parent-row natural-key collision short-circuits the whole fan-out.

    When ``run_repo.create`` returns ``None`` for the parent (the DB-side
    ``ON CONFLICT DO NOTHING`` fired because a competing tick beat us
    to that ``(automation_id, scheduled_for, '__parent__')`` triple),
    the tick endpoint must not spawn children — the other tick owns
    them. Counted as ``skipped_conflict``.
    """
    auto_repo = AsyncMock()
    fan_out_row = {
        "id": "auto-fan",
        "schedule_cron": "0 9 * * *",
        "schedule_tz": "UTC",
        "inputs": {"meetings_db_id": "db-1"},
        "tool_grants": {"dollar_cap": 1.0},
        "fan_out": {
            "strategy": "for_each",
            "source": "static_list",
            "static_list": [
                {"id": "p1"},
            ],
        },
    }
    auto_repo.claim_due_and_advance = _fake_claim([fan_out_row])
    # Run repo always returns None — simulating a parent-row UNIQUE collision.
    run_repo = AsyncMock()
    run_repo.create = AsyncMock(return_value=None)
    queue = AsyncMock()
    queue.enqueue_automation_run = AsyncMock(return_value="job")
    identity = _FakeIdentityRepo({"p1": {"user_id": "u1"}})

    app = _build_app(
        automation_repo=auto_repo,
        run_repo=run_repo,
        queue_manager=queue,
        identity_repo=identity,
    )
    client = TestClient(app)
    body = b""
    resp = client.post(
        "/automations/tick",
        content=body,
        headers={"X-Automations-Tick-Signature": _signature(body, "tick-secret")},
    )
    payload = resp.json()
    assert payload["fan_out_parents"] == 0
    assert payload["enqueued"] == 0
    assert payload["skipped_conflict"] == 1
    # No children attempted — only the parent create was tried.
    assert run_repo.create.await_count == 1
    queue.enqueue_automation_run.assert_not_awaited()


def test_tick_fan_out_unlinked_persons_skipped(
    monkeypatch: pytest.MonkeyPatch, _enable_automations
) -> None:
    """Persons without identity links are skipped; parent still lands."""
    auto_repo = AsyncMock()
    fan_out_row = {
        "id": "auto-fan",
        "schedule_cron": "0 9 * * *",
        "schedule_tz": "UTC",
        "inputs": {"meetings_db_id": "db-1"},
        "tool_grants": {"dollar_cap": 1.0},
        "fan_out": {
            "strategy": "for_each",
            "source": "static_list",
            "static_list": [
                {"id": "linked"},
                {"id": "unlinked"},
            ],
        },
    }
    auto_repo.claim_due_and_advance = _fake_claim([fan_out_row])
    run_repo = _RunRepoFake()
    queue = AsyncMock()
    queue.enqueue_automation_run = AsyncMock(return_value="job")
    identity = _FakeIdentityRepo({"linked": {"user_id": "u-linked"}})

    app = _build_app(
        automation_repo=auto_repo,
        run_repo=run_repo,
        queue_manager=queue,
        identity_repo=identity,
    )
    client = TestClient(app)
    body = b""
    resp = client.post(
        "/automations/tick",
        content=body,
        headers={"X-Automations-Tick-Signature": _signature(body, "tick-secret")},
    )
    payload = resp.json()
    assert payload["fan_out_parents"] == 1
    assert payload["enqueued"] == 1
    # Only the linked person got a child.
    children = [r for r in run_repo.rows.values() if r["fan_out_key"].startswith("person:")]
    assert len(children) == 1
    assert children[0]["fan_out_context"]["person_id"] == "linked"


def test_tick_fan_out_per_child_cap_derivation(
    monkeypatch: pytest.MonkeyPatch, _enable_automations
) -> None:
    """Per-child cap = parent.dollar_cap / max(1, len(resolved))."""
    auto_repo = AsyncMock()
    fan_out_row = {
        "id": "auto-fan",
        "schedule_cron": "0 9 * * *",
        "schedule_tz": "UTC",
        "inputs": {"meetings_db_id": "db"},
        "tool_grants": {"dollar_cap": 3.0},
        "fan_out": {
            "strategy": "for_each",
            "source": "static_list",
            "static_list": [
                {"id": "a"},
                {"id": "b"},
                {"id": "c"},
                {"id": "d"},  # 4 persons total
            ],
        },
    }
    auto_repo.claim_due_and_advance = _fake_claim([fan_out_row])
    run_repo = _RunRepoFake()
    queue = AsyncMock()
    queue.enqueue_automation_run = AsyncMock(return_value="job")
    identity = _FakeIdentityRepo({pid: {"user_id": f"u-{pid}"} for pid in ("a", "b", "c", "d")})

    app = _build_app(
        automation_repo=auto_repo,
        run_repo=run_repo,
        queue_manager=queue,
        identity_repo=identity,
    )
    client = TestClient(app)
    body = b""
    resp = client.post(
        "/automations/tick",
        content=body,
        headers={"X-Automations-Tick-Signature": _signature(body, "tick-secret")},
    )
    assert resp.status_code == 200
    # 4 children × $0.75 = $3.0 total cap budget conserved.
    children = [r for r in run_repo.rows.values() if r["fan_out_key"].startswith("person:")]
    caps = [c["inputs_resolved"]["dollar_cap"] for c in children]
    assert all(c == 0.75 for c in caps), caps
