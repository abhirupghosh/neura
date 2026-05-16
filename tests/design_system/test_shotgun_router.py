"""Tests for the prototype-shotgun REST routes.

The router mounts five routes per the spec. Tests stub the engine,
repo, and writer layers so we don't hit Postgres or the OpenAI API —
the goal is to assert wiring, auth gating, and shape contracts.
"""

from __future__ import annotations

import sys
from datetime import UTC, datetime
from typing import Any
from unittest.mock import AsyncMock, MagicMock
from uuid import uuid4

import pytest
from fastapi import FastAPI, Request
from fastapi.testclient import TestClient

import neura.design_system.router  # noqa: F401 — populate sys.modules
from neura.config import get_settings
from neura.design_system.config import get_design_system_settings

ds_router = sys.modules["neura.design_system.router"]


@pytest.fixture(autouse=True)
def _reset_settings(monkeypatch: pytest.MonkeyPatch):
    get_settings.cache_clear()
    get_design_system_settings.cache_clear()
    monkeypatch.setenv("GITHUB_WEBHOOK_SECRET", "ci-test-secret")
    monkeypatch.setenv("OPENAI_API_KEY", "test-key")
    monkeypatch.setenv("DESIGN_SYSTEM_DATABASE_URL", "postgres://test")
    yield
    get_settings.cache_clear()
    get_design_system_settings.cache_clear()


def _make_app(
    monkeypatch: pytest.MonkeyPatch,
    *,
    user: object | None = None,
    engine: object | None = None,
    feedback_repo: object | None = None,
    feedback_writer: object | None = None,
    runs_repo: object | None = None,
) -> TestClient:
    from neura.server.api_auth import api_auth_dependency, rate_limit_dependency

    class _FakePool:
        def acquire(self) -> Any:
            class _Ctx:
                async def __aenter__(self) -> Any:
                    return AsyncMock()

                async def __aexit__(self, *_a: Any) -> None:
                    return None

            return _Ctx()

    fake_pool = _FakePool()

    async def _fake_pool_or_503() -> object:
        return fake_pool

    async def _fake_resolve(_pool: object, _kind: str, slug: str) -> Any:
        return uuid4()

    monkeypatch.setattr(ds_router, "_pool_or_503", _fake_pool_or_503)
    monkeypatch.setattr(ds_router, "_resolve_target_id", _fake_resolve)
    if engine is not None:
        monkeypatch.setattr(ds_router, "_build_shotgun_engine", lambda _pool: engine)
    if feedback_repo is not None:
        monkeypatch.setattr(ds_router, "PrototypeFeedbackRepo", lambda _pool: feedback_repo)
    if feedback_writer is not None:
        monkeypatch.setattr(ds_router, "PrototypeFeedbackWriter", lambda _conn: feedback_writer)
    if runs_repo is not None:
        monkeypatch.setattr(ds_router, "PrototypeRunsRepo", lambda _pool: runs_repo)

    app = FastAPI()
    app.dependency_overrides[api_auth_dependency] = lambda: "test-token"
    app.dependency_overrides[rate_limit_dependency] = lambda: None

    @app.middleware("http")
    async def _inject_user(request: Request, call_next):  # noqa: ANN001
        if user is not None:
            request.state.user = user
        return await call_next(request)

    app.include_router(ds_router.router)
    return TestClient(app)


def _run_row(**overrides: Any) -> dict[str, Any]:
    row: dict[str, Any] = {
        "id": str(uuid4()),
        "target_kind": "component",
        "target_id": str(uuid4()),
        "model": "gpt-image-2-2026-04-21",
        "count": 5,
        "focus_prompt": None,
        "prompt_context": None,
        "status": "pending",
        "parent_run_id": None,
        "error": None,
        "created_by": "agent@abhirupghosh.com",
        "created_at": datetime.now(UTC).isoformat(),
        "started_at": None,
        "completed_at": None,
    }
    row.update(overrides)
    return row


def _feedback_row(**overrides: Any) -> dict[str, Any]:
    row: dict[str, Any] = {
        "id": str(uuid4()),
        "prototype_id": str(uuid4()),
        "user_id": "agent@abhirupghosh.com",
        "vote": "thumbs_up",
        "rank": 1,
        "comment": "Nice layout.",
        "created_at": datetime.now(UTC).isoformat(),
        "updated_at": datetime.now(UTC).isoformat(),
    }
    row.update(overrides)
    return row


# ---------------------------------------------------------------------------
# POST /{kind}/{slug}/shotgun
# ---------------------------------------------------------------------------


def test_launch_shotgun_requires_per_user_session(monkeypatch: pytest.MonkeyPatch) -> None:
    """Without ``request.state.user`` the launch route returns 403."""
    client = _make_app(monkeypatch)
    resp = client.post(
        "/api/design-system/components/button/shotgun",
        json={"count": 3},
    )
    assert resp.status_code == 403


def test_launch_shotgun_happy_path(monkeypatch: pytest.MonkeyPatch) -> None:
    engine = MagicMock()
    engine.launch = AsyncMock(return_value=_run_row(status="pending"))
    engine.execute = AsyncMock()
    client = _make_app(
        monkeypatch,
        user={"email": "designer@abhirupghosh.com"},
        engine=engine,
    )
    resp = client.post(
        "/api/design-system/components/button/shotgun",
        json={"count": 3, "focus_prompt": "premium"},
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["status"] == "pending"
    assert body["model"] == "gpt-image-2-2026-04-21"
    engine.launch.assert_awaited_once()


def test_launch_shotgun_rejects_invalid_count(monkeypatch: pytest.MonkeyPatch) -> None:
    engine = MagicMock()
    engine.launch = AsyncMock()
    client = _make_app(
        monkeypatch,
        user={"email": "designer@abhirupghosh.com"},
        engine=engine,
    )
    resp = client.post(
        "/api/design-system/components/button/shotgun",
        json={"count": 99},
    )
    assert resp.status_code == 422


# ---------------------------------------------------------------------------
# GET /shotgun/{run_id}
# ---------------------------------------------------------------------------


def test_get_shotgun_run_returns_404_on_miss(monkeypatch: pytest.MonkeyPatch) -> None:
    repo = MagicMock()
    repo.get_with_variants = AsyncMock(return_value=None)
    client = _make_app(monkeypatch, runs_repo=repo)
    resp = client.get(f"/api/design-system/shotgun/{uuid4()}")
    assert resp.status_code == 404


def test_get_shotgun_run_returns_envelope(monkeypatch: pytest.MonkeyPatch) -> None:
    from neura.design_system.models import PrototypeRunWithVariants

    payload = PrototypeRunWithVariants.model_validate(
        {
            **_run_row(status="completed"),
            "variants": [],
            "feedback_by_prototype": {},
        }
    )
    repo = MagicMock()
    repo.get_with_variants = AsyncMock(return_value=payload)
    client = _make_app(monkeypatch, runs_repo=repo)
    run_id = uuid4()
    resp = client.get(f"/api/design-system/shotgun/{run_id}")
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["status"] == "completed"
    assert body["variants"] == []


# ---------------------------------------------------------------------------
# GET /{kind}/{slug}/shotgun-runs
# ---------------------------------------------------------------------------


def test_list_shotgun_runs_returns_rows(monkeypatch: pytest.MonkeyPatch) -> None:
    from neura.design_system.models import PrototypeRun

    repo = MagicMock()
    repo.list_for_block = AsyncMock(return_value=[PrototypeRun.model_validate(_run_row())])
    client = _make_app(monkeypatch, runs_repo=repo)
    resp = client.get("/api/design-system/components/button/shotgun-runs")
    assert resp.status_code == 200
    body = resp.json()
    assert len(body) == 1


# ---------------------------------------------------------------------------
# POST /prototypes/{id}/feedback
# ---------------------------------------------------------------------------


def test_submit_feedback_requires_per_user_session(monkeypatch: pytest.MonkeyPatch) -> None:
    client = _make_app(monkeypatch)
    resp = client.post(
        f"/api/design-system/prototypes/{uuid4()}/feedback",
        json={"vote": "thumbs_up"},
    )
    assert resp.status_code == 403


def test_submit_feedback_happy_path(monkeypatch: pytest.MonkeyPatch) -> None:
    writer = MagicMock()
    writer.upsert = AsyncMock(return_value=_feedback_row(vote="thumbs_up"))
    client = _make_app(
        monkeypatch,
        user={"email": "reviewer@abhirupghosh.com"},
        feedback_writer=writer,
    )
    resp = client.post(
        f"/api/design-system/prototypes/{uuid4()}/feedback",
        json={"vote": "thumbs_up", "rank": 1, "comment": "love it"},
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["vote"] == "thumbs_up"
    kwargs = writer.upsert.await_args.kwargs
    assert kwargs["user_id"] == "reviewer@abhirupghosh.com"


def test_submit_feedback_rejects_invalid_vote(monkeypatch: pytest.MonkeyPatch) -> None:
    writer = MagicMock()
    writer.upsert = AsyncMock()
    client = _make_app(
        monkeypatch,
        user={"email": "reviewer@abhirupghosh.com"},
        feedback_writer=writer,
    )
    resp = client.post(
        f"/api/design-system/prototypes/{uuid4()}/feedback",
        json={"vote": "love"},
    )
    assert resp.status_code == 422


# ---------------------------------------------------------------------------
# GET /prototypes/{id}/feedback
# ---------------------------------------------------------------------------


def test_list_feedback_open_read(monkeypatch: pytest.MonkeyPatch) -> None:
    from neura.design_system.models import PrototypeFeedback

    repo = MagicMock()
    repo.get_for_prototype = AsyncMock(
        return_value=[PrototypeFeedback.model_validate(_feedback_row())]
    )
    client = _make_app(monkeypatch, feedback_repo=repo)
    resp = client.get(f"/api/design-system/prototypes/{uuid4()}/feedback")
    assert resp.status_code == 200
    body = resp.json()
    assert len(body) == 1
    assert body[0]["vote"] == "thumbs_up"
