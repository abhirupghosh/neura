"""Tests for the bearer-authed ``/api/automations/*`` routes."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from starlette.middleware.base import BaseHTTPMiddleware

from neura.automations import KIND_REGISTRY
from neura.automations.kinds.github_ship_brief import GitHubShipBrief
from neura.automations.kinds.source_refresh import SourceRefresh
from neura.config import get_settings
from neura.server.api_auth import api_auth_dependency, rate_limit_dependency
from neura.server.api_automations import automations_router


@dataclass
class _U:
    id: str = "user-1"
    role: str = "admin"
    is_active: bool = True


def _client(
    *,
    automation_repo: object,
    run_repo: object,
    queue_manager: object,
    user: _U | None = None,
    auth: bool = True,
) -> TestClient:
    app = FastAPI()
    app.include_router(automations_router)
    if auth:
        app.dependency_overrides[api_auth_dependency] = lambda: "test"
        app.dependency_overrides[rate_limit_dependency] = lambda: None

    effective_user = user or _U()

    class UserMiddleware(BaseHTTPMiddleware):
        async def dispatch(self, request, call_next):
            request.state.user = effective_user
            return await call_next(request)

    app.add_middleware(UserMiddleware)
    app.state.ctx = SimpleNamespace(
        automation_repo=automation_repo,
        automation_run_repo=run_repo,
        queue_manager=queue_manager,
    )
    return TestClient(app)


def _automation_row(**overrides) -> dict:
    row = {
        "id": "auto-1",
        "kind": "github_ship_brief",
        "kind_version": 1,
        "scope": "org",
        "owner_user_id": "user-1",
        "name": "Daily",
        "description": None,
        "schedule_cron": "0 9 * * *",
        "schedule_tz": "UTC",
        "next_run_at": datetime(2026, 5, 28, 9, 0, tzinfo=UTC).isoformat(),
        "paused": False,
        "inputs": {"repos": ["a/b"]},
        "model_config": {"provider": "deepseek"},
        "tool_grants": {"mcp_servers": ["github"], "dollar_cap": 1.0},
        "fan_out": None,
        "created_at": datetime(2026, 5, 27, 9, 0, tzinfo=UTC).isoformat(),
        "updated_at": datetime(2026, 5, 27, 9, 0, tzinfo=UTC).isoformat(),
    }
    row.update(overrides)
    return row


def _schedule_adoption_row(**overrides) -> dict:
    inputs = overrides.pop(
        "inputs",
        {
            "managed_schedule_key": "notion-meeting-autofill",
            "adoption": {"status": "adopted", "execution_handoff": "pending"},
        },
    )
    return _automation_row(
        kind="managed_schedule_adoption",
        inputs=inputs,
        **overrides,
    )


@pytest.fixture(autouse=True)
def _enable(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("AUTOMATIONS_ENABLED", "true")
    monkeypatch.setenv("AUTOMATIONS_TICK_SECRET", "tick")
    monkeypatch.setenv("GITHUB_WEBHOOK_SECRET", "test-secret")
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


@pytest.fixture(autouse=True)
def _ensure_canary_registered():
    """Make sure the canary kind is registered (the kinds package
    auto-registers on import, but other tests' registry-cleanup might
    have wiped it).
    """
    if ("github_ship_brief", 1) not in KIND_REGISTRY:
        KIND_REGISTRY[("github_ship_brief", 1)] = GitHubShipBrief
    if ("source_refresh", 1) not in KIND_REGISTRY:
        KIND_REGISTRY[("source_refresh", 1)] = SourceRefresh
    yield


class TestFeatureFlag:
    def test_503_when_disabled(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("AUTOMATIONS_ENABLED", "false")
        get_settings.cache_clear()
        client = _client(
            automation_repo=AsyncMock(),
            run_repo=AsyncMock(),
            queue_manager=AsyncMock(),
        )
        # NOTE: ``/_kinds`` and bare ``/_defaults`` are shadowed by
        # ``/{automation_id}`` and ``/{automation_id}/runs`` — see the
        # bug report. They still 503 via the shadowing handler, but we
        # cover them via the explicit dynamic path here.
        valid_create = {
            "kind": "github_ship_brief",
            "kind_version": 1,
            "scope": "org",
            "name": "Test",
            "inputs": {"repos": ["a/b"]},
        }
        cases: list[tuple[str, str, dict | None]] = [
            ("/api/automations", "get", None),
            ("/api/automations", "post", valid_create),
            ("/api/automations/x", "get", None),
            ("/api/automations/x", "patch", {}),
            ("/api/automations/x/run", "post", None),
            ("/api/automations/x/runs", "get", None),
            ("/api/automations/runs/x", "get", None),
            ("/api/automations/_defaults/github_ship_brief/1", "get", None),
        ]
        for path, method, body in cases:
            if body is None:
                resp = getattr(client, method)(path)
            else:
                resp = getattr(client, method)(path, json=body)
            assert resp.status_code == 503, f"{path} {method} expected 503, got {resp.status_code}"


class TestBearerAuth:
    def test_no_token_returns_401(self) -> None:
        app = FastAPI()
        app.include_router(automations_router)
        app.state.ctx = SimpleNamespace(
            automation_repo=AsyncMock(), automation_run_repo=AsyncMock(), queue_manager=AsyncMock()
        )
        client = TestClient(app)
        resp = client.get("/api/automations")
        # api_auth_dependency raises 401 when no creds present.
        assert resp.status_code == 401


class TestCreate:
    def test_non_admin_cannot_create_org_scope(self) -> None:
        client = _client(
            automation_repo=AsyncMock(),
            run_repo=AsyncMock(),
            queue_manager=AsyncMock(),
            user=_U(id="user-1", role="viewer"),
        )
        resp = client.post(
            "/api/automations",
            json={
                "kind": "github_ship_brief",
                "kind_version": 1,
                "scope": "org",
                "name": "Test",
                "inputs": {"repos": ["a/b"]},
            },
        )
        assert resp.status_code == 403

    def test_admin_can_create_org_scope(self) -> None:
        auto_repo = AsyncMock()
        auto_repo.create = AsyncMock(return_value=_automation_row(name="Test"))
        client = _client(
            automation_repo=auto_repo,
            run_repo=AsyncMock(),
            queue_manager=AsyncMock(),
            user=_U(role="admin"),
        )
        resp = client.post(
            "/api/automations",
            json={
                "kind": "github_ship_brief",
                "kind_version": 1,
                "scope": "org",
                "name": "Test",
                "inputs": {"repos": ["a/b"]},
            },
        )
        assert resp.status_code == 201, resp.text
        auto_repo.create.assert_awaited_once()

    def test_invalid_inputs_returns_422(self) -> None:
        client = _client(
            automation_repo=AsyncMock(),
            run_repo=AsyncMock(),
            queue_manager=AsyncMock(),
            user=_U(role="admin"),
        )
        resp = client.post(
            "/api/automations",
            json={
                "kind": "github_ship_brief",
                "kind_version": 1,
                "scope": "org",
                "name": "Test",
                "inputs": {"repos": []},  # min_length=1 → fails
            },
        )
        assert resp.status_code == 422

    def test_unknown_kind_returns_400(self) -> None:
        client = _client(
            automation_repo=AsyncMock(),
            run_repo=AsyncMock(),
            queue_manager=AsyncMock(),
            user=_U(role="admin"),
        )
        resp = client.post(
            "/api/automations",
            json={
                "kind": "nope_does_not_exist",
                "kind_version": 99,
                "scope": "org",
                "name": "Test",
                "inputs": {},
            },
        )
        assert resp.status_code == 400


class TestList:
    def test_admin_sees_all_rows(self) -> None:
        auto_repo = AsyncMock()
        rows = [
            _automation_row(id="a", scope="org", owner_user_id="someone-else"),
            _automation_row(id="b", scope="user", owner_user_id="another"),
        ]
        auto_repo.list = AsyncMock(return_value=rows)
        client = _client(
            automation_repo=auto_repo,
            run_repo=AsyncMock(),
            queue_manager=AsyncMock(),
            user=_U(role="admin"),
        )
        resp = client.get("/api/automations")
        assert resp.status_code == 200
        ids = {r["id"] for r in resp.json()}
        assert ids == {"a", "b"}

    def test_internal_schedule_adoption_rows_are_filtered(self) -> None:
        auto_repo = AsyncMock()
        rows = [
            _automation_row(id="public", scope="org", owner_user_id="someone-else"),
            _schedule_adoption_row(id="internal", scope="org", owner_user_id="admin-1"),
        ]
        auto_repo.list = AsyncMock(return_value=rows)
        client = _client(
            automation_repo=auto_repo,
            run_repo=AsyncMock(),
            queue_manager=AsyncMock(),
            user=_U(role="admin"),
        )
        resp = client.get("/api/automations")
        assert resp.status_code == 200
        assert [r["id"] for r in resp.json()] == ["public"]
        assert "managed_schedule_adoption" not in resp.text
        assert "notion-meeting-autofill" not in resp.text

    def test_non_admin_filtered_to_org_or_own(self) -> None:
        auto_repo = AsyncMock()
        rows = [
            _automation_row(id="a", scope="org", owner_user_id="someone"),
            _automation_row(id="b", scope="user", owner_user_id="user-1"),
            _automation_row(id="c", scope="user", owner_user_id="other"),
        ]
        auto_repo.list = AsyncMock(return_value=rows)
        client = _client(
            automation_repo=auto_repo,
            run_repo=AsyncMock(),
            queue_manager=AsyncMock(),
            user=_U(id="user-1", role="viewer"),
        )
        resp = client.get("/api/automations")
        assert resp.status_code == 200
        ids = {r["id"] for r in resp.json()}
        # c (other user's user-scope) must be filtered out.
        assert ids == {"a", "b"}


class TestGet:
    def test_internal_schedule_adoption_row_returns_404(self) -> None:
        auto_repo = AsyncMock()
        auto_repo.get = AsyncMock(return_value=_schedule_adoption_row())
        client = _client(
            automation_repo=auto_repo,
            run_repo=AsyncMock(),
            queue_manager=AsyncMock(),
            user=_U(role="admin"),
        )
        resp = client.get("/api/automations/auto-1")
        assert resp.status_code == 404
        assert "managed_schedule_adoption" not in resp.text
        assert "notion-meeting-autofill" not in resp.text


class TestPatch:
    def test_pending_schedule_adoption_row_cannot_be_patched(self) -> None:
        auto_repo = AsyncMock()
        auto_repo.get = AsyncMock(return_value=_schedule_adoption_row())
        auto_repo.update = AsyncMock()
        client = _client(
            automation_repo=auto_repo,
            run_repo=AsyncMock(),
            queue_manager=AsyncMock(),
            user=_U(role="admin"),
        )
        resp = client.patch("/api/automations/auto-1", json={"paused": False})
        assert resp.status_code == 403
        assert resp.json()["detail"] == (
            "Adopted schedule rows are managed by schedule adoption controls"
        )
        auto_repo.update.assert_not_called()

    def test_non_admin_non_owner_blocked(self) -> None:
        auto_repo = AsyncMock()
        auto_repo.get = AsyncMock(return_value=_automation_row(owner_user_id="someone-else"))
        client = _client(
            automation_repo=auto_repo,
            run_repo=AsyncMock(),
            queue_manager=AsyncMock(),
            user=_U(id="user-1", role="viewer"),
        )
        resp = client.patch("/api/automations/auto-1", json={"paused": True})
        assert resp.status_code == 403

    def test_owner_can_pause(self) -> None:
        auto_repo = AsyncMock()
        auto_repo.get = AsyncMock(return_value=_automation_row(owner_user_id="user-1"))
        auto_repo.update = AsyncMock(
            return_value=_automation_row(owner_user_id="user-1", paused=True)
        )
        client = _client(
            automation_repo=auto_repo,
            run_repo=AsyncMock(),
            queue_manager=AsyncMock(),
            user=_U(id="user-1", role="viewer"),
        )
        resp = client.patch("/api/automations/auto-1", json={"paused": True})
        assert resp.status_code == 200
        auto_repo.update.assert_awaited_once()


class TestRunNow:
    @pytest.mark.parametrize("execution_handoff", ["pending", "ready"])
    def test_schedule_adoption_row_cannot_be_run_through_generic_api(
        self, execution_handoff: str
    ) -> None:
        auto_repo = AsyncMock()
        auto_repo.get = AsyncMock(
            return_value=_schedule_adoption_row(
                inputs={
                    "managed_schedule_key": "notion-meeting-autofill",
                    "adoption": {"status": "adopted", "execution_handoff": execution_handoff},
                },
            )
        )
        run_repo = AsyncMock()
        run_repo.create = AsyncMock()
        queue = AsyncMock()
        queue.enqueue_automation_run = AsyncMock()
        client = _client(
            automation_repo=auto_repo,
            run_repo=run_repo,
            queue_manager=queue,
            user=_U(role="admin"),
        )
        resp = client.post("/api/automations/auto-1/run")
        assert resp.status_code == 403
        assert resp.json()["detail"] == (
            "Adopted schedule rows are not runnable through the generic automation API"
        )
        run_repo.create.assert_not_called()
        queue.enqueue_automation_run.assert_not_called()

    def test_creates_run_and_enqueues(self) -> None:
        auto_repo = AsyncMock()
        auto_repo.get = AsyncMock(return_value=_automation_row(owner_user_id="user-1"))
        run_repo = AsyncMock()
        run_repo.create = AsyncMock(return_value={"id": "run-1"})
        queue = AsyncMock()
        queue.enqueue_automation_run = AsyncMock(return_value="job")
        client = _client(
            automation_repo=auto_repo,
            run_repo=run_repo,
            queue_manager=queue,
            user=_U(role="admin"),
        )
        resp = client.post("/api/automations/auto-1/run")
        assert resp.status_code == 202
        body = resp.json()
        assert body["run_id"] == "run-1"
        assert body["enqueued"] is True
        queue.enqueue_automation_run.assert_awaited_once_with("run-1")

    def test_natural_key_conflict_returns_409(self) -> None:
        auto_repo = AsyncMock()
        auto_repo.get = AsyncMock(return_value=_automation_row(owner_user_id="user-1"))
        run_repo = AsyncMock()
        run_repo.create = AsyncMock(return_value=None)
        client = _client(
            automation_repo=auto_repo,
            run_repo=run_repo,
            queue_manager=AsyncMock(),
            user=_U(role="admin"),
        )
        resp = client.post("/api/automations/auto-1/run")
        assert resp.status_code == 409


class TestGetRun:
    def test_returns_chat_id_for_deeplink(self) -> None:
        auto_repo = AsyncMock()
        auto_repo.get = AsyncMock(return_value=_automation_row(owner_user_id="user-1"))
        run_repo = AsyncMock()
        run_repo.get = AsyncMock(
            return_value={
                "id": "run-1",
                "automation_id": "auto-1",
                "scheduled_for": datetime(2026, 5, 27, 9, 0, tzinfo=UTC).isoformat(),
                "status": "succeeded",
                "chat_id": 123,
                "cost_usd": 0,
                "tokens_in": 0,
                "tokens_out": 0,
            }
        )
        client = _client(
            automation_repo=auto_repo,
            run_repo=run_repo,
            queue_manager=AsyncMock(),
            user=_U(role="admin"),
        )
        resp = client.get("/api/automations/runs/run-1")
        assert resp.status_code == 200
        assert resp.json()["chat_id"] == 123

    def test_missing_run_returns_404(self) -> None:
        run_repo = AsyncMock()
        run_repo.get = AsyncMock(return_value=None)
        client = _client(
            automation_repo=AsyncMock(),
            run_repo=run_repo,
            queue_manager=AsyncMock(),
            user=_U(role="admin"),
        )
        resp = client.get("/api/automations/runs/missing")
        assert resp.status_code == 404

    def test_internal_schedule_adoption_run_returns_404(self) -> None:
        auto_repo = AsyncMock()
        auto_repo.get = AsyncMock(return_value=_schedule_adoption_row())
        run_repo = AsyncMock()
        run_repo.get = AsyncMock(
            return_value={
                "id": "run-internal",
                "automation_id": "auto-1",
                "scheduled_for": datetime(2026, 5, 27, 9, 0, tzinfo=UTC).isoformat(),
                "status": "succeeded",
                "chat_id": 123,
                "cost_usd": 0,
                "tokens_in": 0,
                "tokens_out": 0,
            }
        )
        client = _client(
            automation_repo=auto_repo,
            run_repo=run_repo,
            queue_manager=AsyncMock(),
            user=_U(role="admin"),
        )
        resp = client.get("/api/automations/runs/run-internal")
        assert resp.status_code == 404
        assert "managed_schedule_adoption" not in resp.text
        assert "notion-meeting-autofill" not in resp.text

    def test_response_includes_model_from_run_config(self) -> None:
        """When the run row carries its own ``model_config``, that wins.

        Phase 3 (NEURA-614) backfills ``AutomationRunResponse.model`` so
        the frontend run-pill can show which model the run actually
        invoked. The run-row blob (set by the runner once it knows the
        resolved config) is the source of truth.
        """
        auto_repo = AsyncMock()
        auto_repo.get = AsyncMock(return_value=_automation_row(owner_user_id="user-1"))
        run_repo = AsyncMock()
        run_repo.get = AsyncMock(
            return_value={
                "id": "run-1",
                "automation_id": "auto-1",
                "scheduled_for": datetime(2026, 5, 27, 9, 0, tzinfo=UTC).isoformat(),
                "status": "succeeded",
                "chat_id": 123,
                "cost_usd": 0.012,
                "tokens_in": 100,
                "tokens_out": 200,
                "model_config": {"model_id": "deepseek/deepseek-v4-pro"},
            }
        )
        client = _client(
            automation_repo=auto_repo,
            run_repo=run_repo,
            queue_manager=AsyncMock(),
            user=_U(role="admin"),
        )
        resp = client.get("/api/automations/runs/run-1")
        assert resp.status_code == 200
        assert resp.json()["model"] == "deepseek/deepseek-v4-pro"

    def test_response_model_falls_back_to_automation_config(self) -> None:
        """When the run row has no ``model_config`` (historical rows,
        runs created before the runner started persisting it), fall
        through to the parent automation's ``model_config.model_id``.
        """
        auto_repo = AsyncMock()
        auto_repo.get = AsyncMock(
            return_value=_automation_row(
                owner_user_id="user-1",
                model_config={"model_id": "deepseek/deepseek-v4-pro"},
            )
        )
        run_repo = AsyncMock()
        run_repo.get = AsyncMock(
            return_value={
                "id": "run-2",
                "automation_id": "auto-1",
                "scheduled_for": datetime(2026, 5, 27, 9, 0, tzinfo=UTC).isoformat(),
                "status": "succeeded",
                "chat_id": 124,
                "cost_usd": 0,
                "tokens_in": 0,
                "tokens_out": 0,
            }
        )
        client = _client(
            automation_repo=auto_repo,
            run_repo=run_repo,
            queue_manager=AsyncMock(),
            user=_U(role="admin"),
        )
        resp = client.get("/api/automations/runs/run-2")
        assert resp.status_code == 200
        assert resp.json()["model"] == "deepseek/deepseek-v4-pro"

    def test_response_model_is_null_when_unknown(self) -> None:
        """If neither the run nor its automation carry a model id, the
        ``model`` field stays ``None`` rather than fabricating a value."""
        auto_repo = AsyncMock()
        auto_repo.get = AsyncMock(
            return_value=_automation_row(owner_user_id="user-1", model_config={})
        )
        run_repo = AsyncMock()
        run_repo.get = AsyncMock(
            return_value={
                "id": "run-3",
                "automation_id": "auto-1",
                "scheduled_for": datetime(2026, 5, 27, 9, 0, tzinfo=UTC).isoformat(),
                "status": "succeeded",
                "chat_id": 125,
                "cost_usd": 0,
                "tokens_in": 0,
                "tokens_out": 0,
            }
        )
        client = _client(
            automation_repo=auto_repo,
            run_repo=run_repo,
            queue_manager=AsyncMock(),
            user=_U(role="admin"),
        )
        resp = client.get("/api/automations/runs/run-3")
        assert resp.status_code == 200
        assert resp.json()["model"] is None


class TestListRuns:
    def test_returns_runs_for_visible_automation(self) -> None:
        auto_repo = AsyncMock()
        auto_repo.get = AsyncMock(return_value=_automation_row(owner_user_id="user-1"))
        run_repo = AsyncMock()
        run_repo.list_for_automation = AsyncMock(
            return_value=[
                {
                    "id": "run-1",
                    "automation_id": "auto-1",
                    "scheduled_for": datetime(2026, 5, 27, 9, 0, tzinfo=UTC).isoformat(),
                    "status": "succeeded",
                    "cost_usd": 0,
                    "tokens_in": 0,
                    "tokens_out": 0,
                },
            ]
        )
        client = _client(
            automation_repo=auto_repo,
            run_repo=run_repo,
            queue_manager=AsyncMock(),
            user=_U(role="admin"),
        )
        resp = client.get("/api/automations/auto-1/runs")
        assert resp.status_code == 200
        assert len(resp.json()) == 1

    def test_internal_schedule_adoption_run_history_returns_404(self) -> None:
        auto_repo = AsyncMock()
        auto_repo.get = AsyncMock(return_value=_schedule_adoption_row())
        run_repo = AsyncMock()
        run_repo.list_for_automation = AsyncMock(return_value=[])
        client = _client(
            automation_repo=auto_repo,
            run_repo=run_repo,
            queue_manager=AsyncMock(),
            user=_U(role="admin"),
        )
        resp = client.get("/api/automations/auto-1/runs")
        assert resp.status_code == 404
        run_repo.list_for_automation.assert_not_called()
        assert "managed_schedule_adoption" not in resp.text
        assert "notion-meeting-autofill" not in resp.text


class TestListRunSiblings:
    def test_internal_schedule_adoption_siblings_return_404(self) -> None:
        auto_repo = AsyncMock()
        auto_repo.get = AsyncMock(return_value=_schedule_adoption_row())
        run_repo = AsyncMock()
        run_repo.get = AsyncMock(
            return_value={
                "id": "run-internal",
                "automation_id": "auto-1",
                "scheduled_for": datetime(2026, 5, 27, 9, 0, tzinfo=UTC).isoformat(),
                "status": "succeeded",
                "cost_usd": 0,
                "tokens_in": 0,
                "tokens_out": 0,
            }
        )
        run_repo.list_siblings = AsyncMock(return_value=[])
        client = _client(
            automation_repo=auto_repo,
            run_repo=run_repo,
            queue_manager=AsyncMock(),
            user=_U(role="admin"),
        )
        resp = client.get("/api/automations/runs/run-internal/siblings")
        assert resp.status_code == 404
        run_repo.list_siblings.assert_not_called()
        assert "managed_schedule_adoption" not in resp.text
        assert "notion-meeting-autofill" not in resp.text


class TestKindIntrospection:
    """The ``/_kinds`` and ``/_defaults`` routes are SHADOWED by
    ``/{automation_id}`` which is defined earlier in the router — see
    production-bug report. We test the documented intent here against
    the kind-defaults endpoint that includes more path segments so it
    can't be confused with the variable path.
    """

    def test_kind_defaults_exposes_inputs_schema(self) -> None:
        # /_defaults/<kind>/<version> has 3 path segments → cannot be
        # consumed by /{automation_id}, so it actually reaches the
        # intended handler.
        client = _client(
            automation_repo=AsyncMock(),
            run_repo=AsyncMock(),
            queue_manager=AsyncMock(),
            user=_U(role="admin"),
        )
        resp = client.get("/api/automations/_defaults/github_ship_brief/1")
        assert resp.status_code == 200
        body = resp.json()
        assert body["kind"] == "github_ship_brief"
        assert "inputs_schema" in body
        assert "properties" in body["inputs_schema"]

    def test_pending_schedule_adoption_kind_is_not_public(self) -> None:
        client = _client(
            automation_repo=AsyncMock(),
            run_repo=AsyncMock(),
            queue_manager=AsyncMock(),
            user=_U(role="admin"),
        )

        kinds = client.get("/api/automations/_kinds")
        assert kinds.status_code == 200
        assert all(k["name"] != "managed_schedule_adoption" for k in kinds.json()["kinds"])

        defaults = client.get("/api/automations/_defaults/managed_schedule_adoption/1")
        assert defaults.status_code == 404

        create = client.post(
            "/api/automations",
            json={
                "kind": "managed_schedule_adoption",
                "kind_version": 1,
                "scope": "org",
                "name": "Adopted schedule",
                "inputs": {
                    "managed_schedule_key": "notion-meeting-autofill",
                    "adoption": {"status": "adopted", "execution_handoff": "pending"},
                },
            },
        )
        assert create.status_code == 400

    def test_source_refresh_kind_is_public_execution_target(self) -> None:
        client = _client(
            automation_repo=AsyncMock(),
            run_repo=AsyncMock(),
            queue_manager=AsyncMock(),
            user=_U(role="admin"),
        )

        kinds = client.get("/api/automations/_kinds")
        assert kinds.status_code == 200
        assert {"name": "source_refresh", "version": 1} in kinds.json()["kinds"]

        defaults = client.get("/api/automations/_defaults/source_refresh/1")
        assert defaults.status_code == 200
        body = defaults.json()
        assert body["kind"] == "source_refresh"
        assert body["default_tool_grants"]["mcp_servers"] == []
        assert body["default_tool_grants"]["dollar_cap"] == 0.0
        managed_key_schema = body["inputs_schema"]["properties"]["managed_schedule_key"]
        assert {"maxLength": 120, "type": "string"} in managed_key_schema["anyOf"]

    def test_list_kinds_not_shadowed_by_dynamic_route(self) -> None:
        """``/_kinds`` must reach the introspection endpoint, not the
        ``/{automation_id}`` dynamic handler. Pins the route-order fix
        from the Wave 3 bug report.
        """
        auto_repo = AsyncMock()
        auto_repo.get = AsyncMock(return_value=None)
        client = _client(
            automation_repo=auto_repo,
            run_repo=AsyncMock(),
            queue_manager=AsyncMock(),
            user=_U(role="admin"),
        )
        resp = client.get("/api/automations/_kinds")
        assert resp.status_code == 200
        body = resp.json()
        assert "kinds" in body
        assert any(k["name"] == "github_ship_brief" for k in body["kinds"])
        # Dynamic handler was NOT invoked.
        auto_repo.get.assert_not_called()

    def test_global_defaults_not_shadowed_by_dynamic_route(self) -> None:
        """``/_defaults`` must reach the global-defaults endpoint."""
        auto_repo = AsyncMock()
        auto_repo.get = AsyncMock(return_value=None)
        client = _client(
            automation_repo=auto_repo,
            run_repo=AsyncMock(),
            queue_manager=AsyncMock(),
            user=_U(role="admin"),
        )
        resp = client.get("/api/automations/_defaults")
        assert resp.status_code == 200
        body = resp.json()
        assert "default_model_config" in body
        assert "default_tool_grants" in body
        auto_repo.get.assert_not_called()


class TestModelCatalog:
    """``model_config`` must name gateway catalog models; retired ones fall back on read."""

    _CREATE = {
        "kind": "github_ship_brief",
        "kind_version": 1,
        "scope": "org",
        "name": "Test",
        "inputs": {"repos": ["a/b"]},
    }

    def _admin_client(self, auto_repo: AsyncMock) -> TestClient:
        return _client(
            automation_repo=auto_repo,
            run_repo=AsyncMock(),
            queue_manager=AsyncMock(),
            user=_U(role="admin"),
        )

    def test_create_defaults_to_luna(self) -> None:
        auto_repo = AsyncMock()
        auto_repo.create = AsyncMock(return_value=_automation_row(name="Test"))

        resp = self._admin_client(auto_repo).post("/api/automations", json=self._CREATE)

        assert resp.status_code == 201, resp.text
        stored = auto_repo.create.await_args.kwargs["model_config"]
        assert stored["model_id"] == "openai/gpt-6-luna"
        assert stored["provider"] == "openai"

    def test_create_accepts_catalog_override(self) -> None:
        auto_repo = AsyncMock()
        auto_repo.create = AsyncMock(return_value=_automation_row(name="Test"))

        resp = self._admin_client(auto_repo).post(
            "/api/automations",
            json={**self._CREATE, "model_config": {"model_id": "openai/gpt-6.1-sol"}},
        )

        assert resp.status_code == 201, resp.text
        assert auto_repo.create.await_args.kwargs["model_config"]["model_id"] == (
            "openai/gpt-6.1-sol"
        )

    @pytest.mark.parametrize(
        "model_config",
        [
            {"model_id": "deepseek/deepseek-v4-pro"},
            {"model_id": "openai/gpt-6-luna", "fallback_model": "z-ai/glm-4.7:nitro"},
            {"model_id": "openai/gpt-6-luna", "reasoning_effort": "max"},
        ],
    )
    def test_create_rejects_model_outside_catalog(self, model_config: dict) -> None:
        auto_repo = AsyncMock()
        auto_repo.create = AsyncMock()

        resp = self._admin_client(auto_repo).post(
            "/api/automations", json={**self._CREATE, "model_config": model_config}
        )

        assert resp.status_code == 422
        auto_repo.create.assert_not_called()

    def test_patch_rejects_retired_model(self) -> None:
        auto_repo = AsyncMock()
        auto_repo.get = AsyncMock(return_value=_automation_row())
        auto_repo.update = AsyncMock()

        resp = self._admin_client(auto_repo).patch(
            "/api/automations/auto-1",
            json={"model_config": {"model_id": "anthropic/claude-sonnet-4.6"}},
        )

        assert resp.status_code == 422
        auto_repo.update.assert_not_called()

    def test_read_normalizes_retired_stored_model(self) -> None:
        auto_repo = AsyncMock()
        auto_repo.get = AsyncMock(
            return_value=_automation_row(
                model_config={
                    "provider": "deepseek",
                    "model_id": "deepseek/deepseek-v4-pro",
                    "reasoning_effort": "low",
                    "max_output_tokens": 512,
                }
            )
        )

        resp = self._admin_client(auto_repo).get("/api/automations/auto-1")

        assert resp.status_code == 200, resp.text
        assert resp.json()["model_config"] == {
            "provider": "openai",
            "model_id": "openai/gpt-6-luna",
            "reasoning_effort": "low",
            "max_output_tokens": 512,
        }

    def test_kind_defaults_are_luna(self) -> None:
        resp = self._admin_client(AsyncMock()).get("/api/automations/_defaults/github_ship_brief/1")

        assert resp.status_code == 200, resp.text
        assert resp.json()["default_model_config"]["model_id"] == "openai/gpt-6-luna"
