"""``list_agent_sessions`` reads the mesh directory, not HTTP."""

from __future__ import annotations

import contextlib
from types import SimpleNamespace

import pytest

from neura.config import Settings
from neura.db.repositories.agent_mesh_repo import AgentMeshRepository
from neura.db.repositories.user_repo import UserRepository
from neura.mesh.registry import list_directory
from neura.server import mcp_auth
from neura.workbench import workbench_mcp
from tests.mesh.test_registry import USER_A, FakeDatabase, report, session
from tests.workbench.conftest import get_tool_fn

TICKET = "abhirupghosh/neura#418"
OTHER = "abhirupghosh/neura#419"


async def test_list_agent_sessions_returns_the_directory_and_honours_ticket(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    settings = Settings(_env_file=None, GITHUB_WEBHOOK_SECRET="test", AGENT_MESH_ENABLED=True)
    monkeypatch.setattr("neura.config.get_settings", lambda: settings)
    db = FakeDatabase()
    db.store.profiles[USER_A] = {"name": "Ada", "email": "ada@abhirupghosh.com"}
    repo = AgentMeshRepository(db)
    await repo.report_host(
        user_id=USER_A,
        report=report(
            "abhirup-devbox",
            [
                session("claude-1", repo="abhirupghosh/neura", ticket_id=TICKET),
                session(
                    "codex-1",
                    tool="codex",
                    repo="abhirupghosh/neura",
                    ticket_id=OTHER,
                ),
            ],
        ),
    )
    # Same per-user scope as tests.workbench.conftest.user_scope, plus the app db.
    scope = {
        mcp_auth.SCOPE_KEY_AUTH: {
            "kind": "user",
            "client_id": "user:11111111-1111-1111-1111-111111111111",
            "user_id": "11111111-1111-1111-1111-111111111111",
            "email": "tester@abhirupghosh.com",
        },
        mcp_auth.SCOPE_KEY_CTX: SimpleNamespace(db_pool=db),
    }
    token = mcp_auth.current_scope_var.set(scope)
    try:
        tool = get_tool_fn(workbench_mcp._build_mcp(), "list_agent_sessions")
        listed = await tool()
        expected = await list_directory(AgentMeshRepository(db), UserRepository(db))
        assert listed == expected.model_dump(mode="json")
        narrowed = await tool(ticket_id=TICKET)
    finally:
        with contextlib.suppress(ValueError):
            mcp_auth.current_scope_var.reset(token)
    tickets = [item["ticket_id"] for host in narrowed["hosts"] for item in host["sessions"]]
    assert tickets == [TICKET]
    assert narrowed["hosts"][0]["owner"]["email"] == "ada@abhirupghosh.com"


async def test_list_agent_sessions_blocked_when_flag_off(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    settings = Settings(_env_file=None, GITHUB_WEBHOOK_SECRET="test", AGENT_MESH_ENABLED=False)
    monkeypatch.setattr("neura.config.get_settings", lambda: settings)
    scope = {
        mcp_auth.SCOPE_KEY_AUTH: {
            "kind": "user",
            "client_id": "user:11111111-1111-1111-1111-111111111111",
            "user_id": "11111111-1111-1111-1111-111111111111",
            "email": "tester@abhirupghosh.com",
        },
        mcp_auth.SCOPE_KEY_CTX: SimpleNamespace(db_pool=FakeDatabase()),
    }
    token = mcp_auth.current_scope_var.set(scope)
    try:
        tool = get_tool_fn(workbench_mcp._build_mcp(), "list_agent_sessions")
        result = await tool()
    finally:
        with contextlib.suppress(ValueError):
            mcp_auth.current_scope_var.reset(token)
    assert result["error"]["code"] == "mesh:disabled"
