"""Tests for the block_code MCP tools.

Sibling of ``test_mcp_server.py`` / ``test_mcp_writes.py``: pulls each
tool off the FastMCP instance and invokes its underlying ``fn``
directly with a controlled scope + monkeypatched repos. Real-DB parity
for the writer lives in ``test_block_code_writer.py``.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any
from unittest.mock import AsyncMock
from uuid import UUID, uuid4

import pytest

import neura.design_system.mcp_server as mcp_module
from neura.config import get_settings
from neura.design_system.config import get_design_system_settings

# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture(autouse=True)
def _settings_isolation(monkeypatch: pytest.MonkeyPatch):
    get_settings.cache_clear()
    get_design_system_settings.cache_clear()
    monkeypatch.setenv("API_AUTH_TOKEN", "test-token")
    monkeypatch.setenv("GITHUB_WEBHOOK_SECRET", "ci-test-secret")
    monkeypatch.setenv("DESIGN_SYSTEM_DATABASE_URL", "postgres://test")
    yield
    get_settings.cache_clear()
    get_design_system_settings.cache_clear()


def _tool_fn(mcp: Any, name: str):
    for tool in mcp._tool_manager.list_tools():
        if tool.name == name:
            return tool.fn
    raise AssertionError(f"tool not registered: {name}")


def _set_user_scope(monkeypatch: pytest.MonkeyPatch, email: str = "agent@abhirupghosh.com") -> None:
    scope = {
        mcp_module._scope_key_auth(): {
            "kind": "user",
            "client_id": f"user:{email}",
            "user_id": "user-id-123",
            "email": email,
        }
    }
    monkeypatch.setattr(mcp_module, "_current_scope", lambda: scope)


def _set_shared_scope(monkeypatch: pytest.MonkeyPatch) -> None:
    scope = {
        mcp_module._scope_key_auth(): {
            "kind": "shared",
            "client_id": "tok:abc123",
        }
    }
    monkeypatch.setattr(mcp_module, "_current_scope", lambda: scope)


def _set_no_scope(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(mcp_module, "_current_scope", lambda: None)


class _FakePool:
    def __init__(self, conn: Any) -> None:
        self._conn = conn

    def acquire(self) -> Any:
        conn = self._conn

        class _CtxMgr:
            async def __aenter__(self) -> Any:
                return conn

            async def __aexit__(self, *_a: Any) -> None:
                return None

        return _CtxMgr()

    def is_closing(self) -> bool:
        return False


@pytest.fixture()
def patched_pool(monkeypatch: pytest.MonkeyPatch):
    conn = object()
    pool = _FakePool(conn)

    async def _get() -> Any:
        return pool

    monkeypatch.setattr(mcp_module, "get_pool", _get)
    return pool


def _patch_writer(monkeypatch: pytest.MonkeyPatch, instance: Any) -> Any:
    monkeypatch.setattr(mcp_module, "BlockCodeWriter", lambda _conn: instance)
    return instance


def _patch_repo(monkeypatch: pytest.MonkeyPatch, instance: Any) -> Any:
    monkeypatch.setattr(mcp_module, "BlockCodeRepo", lambda _pool: instance)
    return instance


def _patch_resolve(monkeypatch: pytest.MonkeyPatch, target_id: UUID | None) -> None:
    async def _resolve(_pool: Any, _kind: str, _slug: str) -> UUID | None:
        return target_id

    monkeypatch.setattr(mcp_module, "_resolve_block_id", _resolve)


def _block_code(**overrides: Any):
    from neura.design_system.models import BlockCode

    row: dict[str, Any] = {
        "id": uuid4(),
        "target_kind": "component",
        "target_id": uuid4(),
        "language": "react_tsx",
        "source": "export const X = () => null;",
        "version": 1,
        "is_current": True,
        "status": "draft",
        "parent_id": None,
        "created_by": "agent@abhirupghosh.com",
        "created_at": datetime.now(UTC),
    }
    row.update(overrides)
    return BlockCode.model_validate(row)


# ---------------------------------------------------------------------------
# Read tools
# ---------------------------------------------------------------------------


class TestGetBlockCode:
    async def test_returns_current_row(
        self, monkeypatch: pytest.MonkeyPatch, patched_pool: object
    ) -> None:
        target_id = uuid4()
        _patch_resolve(monkeypatch, target_id)
        repo = AsyncMock()
        repo.current = AsyncMock(return_value=_block_code(target_id=target_id))
        _patch_repo(monkeypatch, repo)
        mcp = mcp_module._build_mcp()
        result = await _tool_fn(mcp, "get_block_code")("component", "button", "react_tsx")
        assert result is not None
        assert result["language"] == "react_tsx"
        repo.current.assert_awaited_once()

    async def test_returns_none_for_unknown_slug(
        self, monkeypatch: pytest.MonkeyPatch, patched_pool: object
    ) -> None:
        _patch_resolve(monkeypatch, None)
        repo = AsyncMock()
        _patch_repo(monkeypatch, repo)
        mcp = mcp_module._build_mcp()
        result = await _tool_fn(mcp, "get_block_code")("component", "ghost", "react_tsx")
        assert result is None
        repo.current.assert_not_called()

    async def test_returns_none_when_no_current(
        self, monkeypatch: pytest.MonkeyPatch, patched_pool: object
    ) -> None:
        _patch_resolve(monkeypatch, uuid4())
        repo = AsyncMock()
        repo.current = AsyncMock(return_value=None)
        _patch_repo(monkeypatch, repo)
        mcp = mcp_module._build_mcp()
        result = await _tool_fn(mcp, "get_block_code")("component", "button", "tailwind")
        assert result is None


class TestListBlockCode:
    async def test_returns_all_current_languages(
        self, monkeypatch: pytest.MonkeyPatch, patched_pool: object
    ) -> None:
        target_id = uuid4()
        _patch_resolve(monkeypatch, target_id)
        repo = AsyncMock()
        repo.list_current_for_block = AsyncMock(
            return_value=[
                _block_code(target_id=target_id, language="react_tsx"),
                _block_code(target_id=target_id, language="tailwind"),
            ]
        )
        _patch_repo(monkeypatch, repo)
        mcp = mcp_module._build_mcp()
        result = await _tool_fn(mcp, "list_block_code")("component", "button")
        assert {r["language"] for r in result} == {"react_tsx", "tailwind"}

    async def test_returns_empty_for_unknown_slug(
        self, monkeypatch: pytest.MonkeyPatch, patched_pool: object
    ) -> None:
        _patch_resolve(monkeypatch, None)
        _patch_repo(monkeypatch, AsyncMock())
        mcp = mcp_module._build_mcp()
        result = await _tool_fn(mcp, "list_block_code")("component", "ghost")
        assert result == []


class TestListBlockCodeHistory:
    async def test_returns_versions(
        self, monkeypatch: pytest.MonkeyPatch, patched_pool: object
    ) -> None:
        target_id = uuid4()
        _patch_resolve(monkeypatch, target_id)
        repo = AsyncMock()
        repo.list_for = AsyncMock(
            return_value=[
                _block_code(target_id=target_id, version=2, is_current=True),
                _block_code(target_id=target_id, version=1, is_current=False),
            ]
        )
        _patch_repo(monkeypatch, repo)
        mcp = mcp_module._build_mcp()
        result = await _tool_fn(mcp, "list_block_code_history")("component", "button", "react_tsx")
        assert [r["version"] for r in result] == [2, 1]
        args, kwargs = repo.list_for.await_args
        assert args[0] == "component"
        assert args[2] == "react_tsx"

    async def test_omits_language_filter(
        self, monkeypatch: pytest.MonkeyPatch, patched_pool: object
    ) -> None:
        target_id = uuid4()
        _patch_resolve(monkeypatch, target_id)
        repo = AsyncMock()
        repo.list_for = AsyncMock(return_value=[])
        _patch_repo(monkeypatch, repo)
        mcp = mcp_module._build_mcp()
        await _tool_fn(mcp, "list_block_code_history")("component", "button")
        args, _ = repo.list_for.await_args
        assert args[2] is None


class TestGetBlockCodeById:
    async def test_returns_row(self, monkeypatch: pytest.MonkeyPatch, patched_pool: object) -> None:
        code = _block_code()
        repo = AsyncMock()
        repo.get_by_id = AsyncMock(return_value=code)
        _patch_repo(monkeypatch, repo)
        mcp = mcp_module._build_mcp()
        result = await _tool_fn(mcp, "get_block_code_by_id")(str(code.id))
        assert result is not None
        assert UUID(result["id"]) == code.id

    async def test_returns_none_on_invalid_uuid(
        self, monkeypatch: pytest.MonkeyPatch, patched_pool: object
    ) -> None:
        repo = AsyncMock()
        _patch_repo(monkeypatch, repo)
        mcp = mcp_module._build_mcp()
        result = await _tool_fn(mcp, "get_block_code_by_id")("not-a-uuid")
        assert result is None
        repo.get_by_id.assert_not_called()


# ---------------------------------------------------------------------------
# Write tool (set_block_code)
# ---------------------------------------------------------------------------


class TestSetBlockCode:
    async def test_shared_token_rejected(
        self, monkeypatch: pytest.MonkeyPatch, patched_pool: object
    ) -> None:
        _set_shared_scope(monkeypatch)
        mcp = mcp_module._build_mcp()
        result = await _tool_fn(mcp, "set_block_code")("component", "button", "react_tsx", "code")
        assert isinstance(result, dict)
        assert result["error"]["code"] == "write_requires_user_token"

    async def test_missing_scope_rejected(
        self, monkeypatch: pytest.MonkeyPatch, patched_pool: object
    ) -> None:
        _set_no_scope(monkeypatch)
        mcp = mcp_module._build_mcp()
        result = await _tool_fn(mcp, "set_block_code")("component", "button", "react_tsx", "code")
        assert result["error"]["code"] == "write_requires_user_token"

    async def test_unknown_slug_returns_not_found(
        self, monkeypatch: pytest.MonkeyPatch, patched_pool: object
    ) -> None:
        _set_user_scope(monkeypatch)
        _patch_resolve(monkeypatch, None)
        mcp = mcp_module._build_mcp()
        result = await _tool_fn(mcp, "set_block_code")("component", "ghost", "react_tsx", "code")
        assert result["error"]["code"] == "not_found"

    async def test_unsupported_language_rejected(
        self, monkeypatch: pytest.MonkeyPatch, patched_pool: object
    ) -> None:
        _set_user_scope(monkeypatch)
        _patch_resolve(monkeypatch, uuid4())
        mcp = mcp_module._build_mcp()
        result = await _tool_fn(mcp, "set_block_code")("component", "button", "rust", "fn main(){}")
        assert result["error"]["code"] == "invalid_input"

    async def test_empty_source_rejected(
        self, monkeypatch: pytest.MonkeyPatch, patched_pool: object
    ) -> None:
        _set_user_scope(monkeypatch)
        _patch_resolve(monkeypatch, uuid4())
        mcp = mcp_module._build_mcp()
        result = await _tool_fn(mcp, "set_block_code")("component", "button", "react_tsx", "")
        assert result["error"]["code"] == "invalid_input"

    async def test_happy_path_calls_writer(
        self, monkeypatch: pytest.MonkeyPatch, patched_pool: object
    ) -> None:
        _set_user_scope(monkeypatch, email="designer@abhirupghosh.com")
        target_id = uuid4()
        _patch_resolve(monkeypatch, target_id)
        writer = AsyncMock()
        writer.upsert_from_input = AsyncMock(
            return_value={
                "id": uuid4(),
                "target_kind": "component",
                "target_id": target_id,
                "language": "react_tsx",
                "source": "code",
                "version": 1,
                "is_current": True,
                "status": "draft",
                "parent_id": None,
                "created_by": "designer@abhirupghosh.com",
                "created_at": datetime.now(UTC),
            }
        )
        _patch_writer(monkeypatch, writer)
        mcp = mcp_module._build_mcp()
        result = await _tool_fn(mcp, "set_block_code")("component", "button", "react_tsx", "code")
        # _stringify_uuids → uuid is a string
        assert isinstance(result["id"], str)
        assert result["language"] == "react_tsx"
        writer.upsert_from_input.assert_awaited_once()
        kwargs = writer.upsert_from_input.await_args.kwargs
        assert kwargs["target_kind"] == "component"
        assert kwargs["target_id"] == target_id
        assert kwargs["language"] == "react_tsx"
        assert kwargs["created_by"] == "designer@abhirupghosh.com"
        assert kwargs["payload"].source == "code"
        assert kwargs["payload"].status == "draft"
