"""Startup wiring tests for DB-backed Neura memory MCP credentials."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

import neura.bootstrap as bootstrap
from neura.config import Settings
from neura.errors import CredentialDecryptionError
from neura.intelligence.memory_query import MemoryQueryService
from neura.main import _configure_memory_mcp_from_db
from neura.mcp.server_config import _resolve_value, clear_mcp_env_overrides, set_mcp_env_overrides


@pytest.fixture(autouse=True)
def _clear_mcp_overrides():
    clear_mcp_env_overrides()
    yield
    clear_mcp_env_overrides()


def _memory_settings(**overrides: Any) -> Settings:
    values: dict[str, Any] = {
        "GITHUB_WEBHOOK_SECRET": "test-secret",
        "SLACK_BOT_TOKEN": "",
        "NEURA_INTELLIGENCE_ENABLED": True,
        "NEURA_MEMORY_QUERY_ENABLED": True,
        "NEURA_MEMORY_CREDENTIALS_ENABLED": True,
        "NEURA_MEMORY_MCP_SERVER_NAME": "neura-memory",
        "NEURA_MEMORY_MCP_TOOL_NAME": "query",
    }
    values.update(overrides)
    return Settings(_env_file=None, **values)


def _copy_memory_template(tmp_path, monkeypatch: pytest.MonkeyPatch) -> None:
    mcp_dir = tmp_path / "mcp_servers"
    mcp_dir.mkdir()
    template = bootstrap._SRC_ROOT / "mcp_servers" / "neura-memory.yaml"
    (mcp_dir / "neura-memory.yaml").write_text(template.read_text())
    monkeypatch.setattr(bootstrap, "_MCP_SERVERS_DIR", mcp_dir)
    monkeypatch.delenv("NEURA_MEMORY_MCP_CLIENT_ID", raising=False)
    monkeypatch.delenv("NEURA_MEMORY_MCP_CLIENT_SECRET", raising=False)


async def test_configure_memory_mcp_from_db_skips_when_flag_disabled(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[object] = []

    async def fake_resolve(repo: object) -> dict[str, str]:
        calls.append(repo)
        return {
            "token_url": "http://127.0.0.1:8765/token",
            "client_id": "db-client",
            "client_secret": "db-secret",
            "scope": "read",
        }

    monkeypatch.setattr(
        "neura.intelligence.memory_credentials.resolve_active_memory_credential",
        fake_resolve,
    )
    set_mcp_env_overrides(
        {
            "NEURA_MEMORY_MCP_CLIENT_SECRET": "stale-secret",
            "UNRELATED_TOKEN": "keep",
        }
    )
    ctx = SimpleNamespace(memory_mcp_credentials_repo=object())

    loaded = await _configure_memory_mcp_from_db(
        ctx,
        _memory_settings(NEURA_MEMORY_CREDENTIALS_ENABLED=False),
    )

    assert loaded is False
    assert calls == []
    assert _resolve_value("${NEURA_MEMORY_MCP_CLIENT_SECRET}") == ""
    assert _resolve_value("${UNRELATED_TOKEN}") == "keep"


async def test_configure_memory_mcp_from_db_marks_memory_disabled() -> None:
    ctx = SimpleNamespace(memory_mcp_credentials_repo=object())

    loaded = await _configure_memory_mcp_from_db(
        ctx,
        _memory_settings(NEURA_MEMORY_QUERY_ENABLED=False),
    )

    assert loaded is False
    assert ctx.memory_runtime_status.reason == "disabled"
    assert ctx.memory_runtime_status.detail == "Memory answers are disabled."


async def test_configure_memory_mcp_from_db_clears_stale_override_when_no_active_credential(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def fake_resolve(repo: object) -> None:
        return None

    monkeypatch.setattr(
        "neura.intelligence.memory_credentials.resolve_active_memory_credential",
        fake_resolve,
    )
    set_mcp_env_overrides(
        {
            "NEURA_MEMORY_MCP_CLIENT_ID": "stale-client",
            "NEURA_MEMORY_MCP_CLIENT_SECRET": "stale-secret",
            "UNRELATED_TOKEN": "keep",
        }
    )
    ctx = SimpleNamespace(
        memory_mcp_credentials_repo=object(),
        mcp_manager="existing",
        mcp_configs=["existing-config"],
        memory_query_service="existing-service",
    )

    loaded = await _configure_memory_mcp_from_db(ctx, _memory_settings())

    assert loaded is False
    assert _resolve_value("${NEURA_MEMORY_MCP_CLIENT_ID}") == ""
    assert _resolve_value("${NEURA_MEMORY_MCP_CLIENT_SECRET}") == ""
    assert _resolve_value("${UNRELATED_TOKEN}") == "keep"
    assert ctx.mcp_manager == "existing"
    assert ctx.mcp_configs == ["existing-config"]
    assert ctx.memory_query_service == "existing-service"
    assert ctx.memory_runtime_status.reason == "runtime_ready"


async def test_configure_memory_mcp_from_db_records_missing_credential_without_env_fallback(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def fake_resolve(repo: object) -> None:
        return None

    monkeypatch.setattr(
        "neura.intelligence.memory_credentials.resolve_active_memory_credential",
        fake_resolve,
    )
    ctx = SimpleNamespace(
        memory_mcp_credentials_repo=object(),
        mcp_manager=None,
        mcp_configs=[],
        memory_query_service=None,
    )

    loaded = await _configure_memory_mcp_from_db(ctx, _memory_settings())

    assert loaded is False
    assert ctx.memory_runtime_status.reason == "credential_not_configured"
    assert ctx.memory_runtime_status.detail == "Memory credentials are not configured."


async def test_configure_memory_mcp_from_db_rebuilds_runtime_from_stored_credential(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path,
) -> None:
    _copy_memory_template(tmp_path, monkeypatch)

    async def fake_resolve(repo: object) -> dict[str, str]:
        assert repo == "repo"
        return {
            "token_url": "http://127.0.0.1:8765/db-token",
            "client_id": "db-memory-client",
            "client_secret": "db-memory-secret",
            "scope": "read",
        }

    monkeypatch.setattr(
        "neura.intelligence.memory_credentials.resolve_active_memory_credential",
        fake_resolve,
    )
    ctx = SimpleNamespace(
        memory_mcp_credentials_repo="repo",
        mcp_manager=None,
        mcp_configs=[],
        memory_query_service=None,
    )

    loaded = await _configure_memory_mcp_from_db(ctx, _memory_settings())

    assert loaded is True
    assert ctx.mcp_manager is not None
    assert isinstance(ctx.memory_query_service, MemoryQueryService)
    assert [config.name for config in ctx.mcp_configs] == ["neura-memory"]
    assert ctx.mcp_configs[0].resolve_oauth_client_credentials() == {
        "token_url": "http://127.0.0.1:8765/db-token",
        "client_id": "db-memory-client",
        "client_secret": "db-memory-secret",
        "scope": "read",
    }
    assert ctx.memory_runtime_status.reason == "stored_credential_ready"
    assert (
        ctx.memory_runtime_status.detail
        == "Memory answers are ready through stored Neura credentials."
    )


async def test_configure_memory_mcp_from_db_degrades_on_resolution_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def fake_resolve(repo: object) -> dict[str, str]:
        raise CredentialDecryptionError("private failure")

    monkeypatch.setattr(
        "neura.intelligence.memory_credentials.resolve_active_memory_credential",
        fake_resolve,
    )
    ctx = SimpleNamespace(
        memory_mcp_credentials_repo=object(),
        mcp_manager="existing",
        mcp_configs=["existing-config"],
        memory_query_service="existing-service",
    )

    loaded = await _configure_memory_mcp_from_db(ctx, _memory_settings())

    assert loaded is False
    assert ctx.mcp_manager == "existing"
    assert ctx.mcp_configs == ["existing-config"]
    assert ctx.memory_query_service == "existing-service"
    assert ctx.memory_runtime_status.reason == "runtime_ready"


async def test_configure_memory_mcp_from_db_skips_incomplete_credential(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def fake_resolve(repo: object) -> dict[str, str]:
        return {
            "token_url": "http://127.0.0.1:8765/token",
            "client_id": "db-client",
            "client_secret": "",
            "scope": "read",
        }

    monkeypatch.setattr(
        "neura.intelligence.memory_credentials.resolve_active_memory_credential",
        fake_resolve,
    )
    ctx = SimpleNamespace(
        memory_mcp_credentials_repo=object(),
        mcp_manager=None,
        mcp_configs=[],
        memory_query_service=None,
    )

    loaded = await _configure_memory_mcp_from_db(ctx, _memory_settings())

    assert loaded is False
    assert ctx.mcp_manager is None
    assert ctx.mcp_configs == []
    assert ctx.memory_query_service is None
    assert ctx.memory_runtime_status.reason == "credential_incomplete"
    assert ctx.memory_runtime_status.detail == "Memory credential setup is incomplete."
