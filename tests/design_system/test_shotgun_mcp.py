"""Tests for the prototype-shotgun MCP tools.

Mirrors :mod:`tests.design_system.test_block_code_mcp` — invoke the
underlying tool functions directly with patched scopes and AsyncMock
repos / writers. Per-user gating, error envelopes, and happy paths are
all exercised.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any
from unittest.mock import AsyncMock, MagicMock
from uuid import uuid4

import pytest

import neura.design_system.mcp_server as mcp_module
from neura.config import get_settings
from neura.design_system.config import get_design_system_settings


@pytest.fixture(autouse=True)
def _settings_isolation(monkeypatch: pytest.MonkeyPatch):
    get_settings.cache_clear()
    get_design_system_settings.cache_clear()
    monkeypatch.setenv("API_AUTH_TOKEN", "test-token")
    monkeypatch.setenv("GITHUB_WEBHOOK_SECRET", "ci-test-secret")
    monkeypatch.setenv("DESIGN_SYSTEM_DATABASE_URL", "postgres://test")
    monkeypatch.setenv("OPENAI_API_KEY", "test-key")
    yield
    get_settings.cache_clear()
    get_design_system_settings.cache_clear()


def _tool_fn(mcp: Any, name: str):
    for tool in mcp._tool_manager.list_tools():
        if tool.name == name:
            return tool.fn
    raise AssertionError(f"tool not registered: {name}")


def _set_user_scope(monkeypatch: pytest.MonkeyPatch, email: str = "designer@abhirupghosh.com") -> None:
    scope = {
        mcp_module._scope_key_auth(): {
            "kind": "user",
            "client_id": f"user:{email}",
            "user_id": "user-id-1",
            "email": email,
        }
    }
    monkeypatch.setattr(mcp_module, "_current_scope", lambda: scope)


def _set_shared_scope(monkeypatch: pytest.MonkeyPatch) -> None:
    scope = {mcp_module._scope_key_auth(): {"kind": "shared", "client_id": "tok:abc"}}
    monkeypatch.setattr(mcp_module, "_current_scope", lambda: scope)


class _FakePool:
    def __init__(self, conn: Any) -> None:
        self._conn = conn

    def acquire(self) -> Any:
        conn = self._conn

        class _Ctx:
            async def __aenter__(self) -> Any:
                return conn

            async def __aexit__(self, *_a: Any) -> None:
                return None

        return _Ctx()

    def is_closing(self) -> bool:
        return False


@pytest.fixture()
def patched_pool(monkeypatch: pytest.MonkeyPatch):
    pool = _FakePool(AsyncMock())

    async def _get() -> Any:
        return pool

    monkeypatch.setattr(mcp_module, "get_pool", _get)
    return pool


def _run_row(**overrides: Any) -> dict[str, Any]:
    row: dict[str, Any] = {
        "id": uuid4(),
        "target_kind": "component",
        "target_id": uuid4(),
        "model": "gpt-image-2-2026-04-21",
        "count": 5,
        "focus_prompt": None,
        "prompt_context": None,
        "status": "pending",
        "parent_run_id": None,
        "error": None,
        "created_by": "designer@abhirupghosh.com",
        "created_at": datetime.now(UTC),
        "started_at": None,
        "completed_at": None,
    }
    row.update(overrides)
    return row


# ---------------------------------------------------------------------------
# trigger_shotgun
# ---------------------------------------------------------------------------


class TestTriggerShotgun:
    async def test_shared_token_rejected(
        self, monkeypatch: pytest.MonkeyPatch, patched_pool: object
    ) -> None:
        _set_shared_scope(monkeypatch)
        mcp = mcp_module._build_mcp()
        result = await _tool_fn(mcp, "trigger_shotgun")("component", "button")
        assert result["error"]["code"] == "write_requires_user_token"

    async def test_invalid_count_rejected(
        self, monkeypatch: pytest.MonkeyPatch, patched_pool: object
    ) -> None:
        _set_user_scope(monkeypatch)
        mcp = mcp_module._build_mcp()
        result = await _tool_fn(mcp, "trigger_shotgun")("component", "button", 99)
        assert result["error"]["code"] == "invalid_input"

    async def test_happy_path_returns_pending_run(
        self, monkeypatch: pytest.MonkeyPatch, patched_pool: object
    ) -> None:
        _set_user_scope(monkeypatch)
        engine = MagicMock()
        engine.launch = AsyncMock(return_value=_run_row(status="pending"))
        engine.execute = AsyncMock()
        monkeypatch.setattr(mcp_module, "_build_shotgun_engine_or_raise", lambda _pool: engine)
        mcp = mcp_module._build_mcp()
        result = await _tool_fn(mcp, "trigger_shotgun")("component", "button", 3, "premium feel")
        assert isinstance(result.get("id"), str)
        assert result["status"] == "pending"
        assert result["model"] == "gpt-image-2-2026-04-21"

    async def test_unknown_slug_returns_not_found(
        self, monkeypatch: pytest.MonkeyPatch, patched_pool: object
    ) -> None:
        _set_user_scope(monkeypatch)
        engine = MagicMock()
        engine.launch = AsyncMock(side_effect=LookupError("no row"))
        monkeypatch.setattr(mcp_module, "_build_shotgun_engine_or_raise", lambda _pool: engine)
        mcp = mcp_module._build_mcp()
        result = await _tool_fn(mcp, "trigger_shotgun")("component", "ghost", 1)
        assert result["error"]["code"] == "not_found"


# ---------------------------------------------------------------------------
# get_shotgun_run / list_shotgun_runs
# ---------------------------------------------------------------------------


class TestGetShotgunRun:
    async def test_returns_none_for_invalid_uuid(
        self, monkeypatch: pytest.MonkeyPatch, patched_pool: object
    ) -> None:
        mcp = mcp_module._build_mcp()
        result = await _tool_fn(mcp, "get_shotgun_run")("not-a-uuid")
        assert result is None

    async def test_returns_envelope(
        self, monkeypatch: pytest.MonkeyPatch, patched_pool: object
    ) -> None:
        from neura.design_system.models import PrototypeRunWithVariants

        run = PrototypeRunWithVariants.model_validate(
            {**_run_row(status="completed"), "variants": [], "feedback_by_prototype": {}}
        )
        repo = MagicMock()
        repo.get_with_variants = AsyncMock(return_value=run)
        monkeypatch.setattr(mcp_module, "PrototypeRunsRepo", lambda _p: repo)
        mcp = mcp_module._build_mcp()
        result = await _tool_fn(mcp, "get_shotgun_run")(str(uuid4()))
        assert result is not None
        assert result["status"] == "completed"


class TestListShotgunRuns:
    async def test_returns_rows(
        self, monkeypatch: pytest.MonkeyPatch, patched_pool: object
    ) -> None:
        from neura.design_system.models import PrototypeRun

        target_id = uuid4()
        monkeypatch.setattr(
            mcp_module,
            "_resolve_block_id",
            AsyncMock(return_value=target_id),
        )
        repo = MagicMock()
        repo.list_for_block = AsyncMock(return_value=[PrototypeRun.model_validate(_run_row())])
        monkeypatch.setattr(mcp_module, "PrototypeRunsRepo", lambda _p: repo)
        mcp = mcp_module._build_mcp()
        rows = await _tool_fn(mcp, "list_shotgun_runs")("component", "button")
        assert len(rows) == 1


# ---------------------------------------------------------------------------
# submit_prototype_feedback / list_prototype_feedback
# ---------------------------------------------------------------------------


def _feedback_row(**overrides: Any) -> dict[str, Any]:
    row: dict[str, Any] = {
        "id": uuid4(),
        "prototype_id": uuid4(),
        "user_id": "designer@abhirupghosh.com",
        "vote": "thumbs_up",
        "rank": None,
        "comment": "Nice.",
        "created_at": datetime.now(UTC),
        "updated_at": datetime.now(UTC),
    }
    row.update(overrides)
    return row


class TestSubmitFeedback:
    async def test_shared_token_rejected(
        self, monkeypatch: pytest.MonkeyPatch, patched_pool: object
    ) -> None:
        _set_shared_scope(monkeypatch)
        mcp = mcp_module._build_mcp()
        result = await _tool_fn(mcp, "submit_prototype_feedback")(str(uuid4()), "thumbs_up")
        assert result["error"]["code"] == "write_requires_user_token"

    async def test_invalid_vote_rejected(
        self, monkeypatch: pytest.MonkeyPatch, patched_pool: object
    ) -> None:
        _set_user_scope(monkeypatch)
        mcp = mcp_module._build_mcp()
        result = await _tool_fn(mcp, "submit_prototype_feedback")(str(uuid4()), "love", None, None)
        assert result["error"]["code"] == "invalid_input"

    async def test_invalid_uuid_rejected(
        self, monkeypatch: pytest.MonkeyPatch, patched_pool: object
    ) -> None:
        _set_user_scope(monkeypatch)
        mcp = mcp_module._build_mcp()
        result = await _tool_fn(mcp, "submit_prototype_feedback")("not-a-uuid", "thumbs_up")
        assert result["error"]["code"] == "invalid_input"

    async def test_happy_path_upserts(
        self, monkeypatch: pytest.MonkeyPatch, patched_pool: object
    ) -> None:
        _set_user_scope(monkeypatch, email="reviewer@abhirupghosh.com")
        writer = MagicMock()
        writer.upsert = AsyncMock(return_value=_feedback_row())
        monkeypatch.setattr(mcp_module, "PrototypeFeedbackWriter", lambda _c: writer)
        mcp = mcp_module._build_mcp()
        result = await _tool_fn(mcp, "submit_prototype_feedback")(
            str(uuid4()), "thumbs_up", 1, "great"
        )
        assert isinstance(result["id"], str)
        kwargs = writer.upsert.await_args.kwargs
        assert kwargs["user_id"] == "reviewer@abhirupghosh.com"
        assert kwargs["vote"] == "thumbs_up"


class TestListFeedback:
    async def test_returns_rows(
        self, monkeypatch: pytest.MonkeyPatch, patched_pool: object
    ) -> None:
        from neura.design_system.models import PrototypeFeedback

        repo = MagicMock()
        repo.get_for_prototype = AsyncMock(
            return_value=[PrototypeFeedback.model_validate(_feedback_row())]
        )
        monkeypatch.setattr(mcp_module, "PrototypeFeedbackRepo", lambda _p: repo)
        mcp = mcp_module._build_mcp()
        rows = await _tool_fn(mcp, "list_prototype_feedback")(str(uuid4()))
        assert len(rows) == 1
        assert rows[0]["vote"] == "thumbs_up"

    async def test_invalid_uuid_returns_empty(
        self, monkeypatch: pytest.MonkeyPatch, patched_pool: object
    ) -> None:
        mcp = mcp_module._build_mcp()
        rows = await _tool_fn(mcp, "list_prototype_feedback")("not-a-uuid")
        assert rows == []
