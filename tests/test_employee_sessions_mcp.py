"""Native MCP tools require personal identity and do not instrument native bodies."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from neura.server.mcp_auth import SCOPE_KEY_AUTH, current_scope_var
from neura.sessions.security import SnapshotError
from neura.sessions.service import SessionServiceError
from neura.workbench import workbench_mcp

ACTOR = "11111111-1111-4111-8111-111111111111"
TOOLS = {
    "list_native_sessions": ("list_sessions", {}),
    "get_native_session": ("get_session", {"session_id": "record-id"}),
    "publish_native_snapshot": ("upload", {"snapshot": {"synthetic": "native-fixture"}}),
    "pull_native_session": ("pull", {"session_id": "record-id"}),
    "prepare_native_session": ("prepare", {"session_id": "record-id"}),
}


@pytest.fixture
def surface(monkeypatch):
    service = SimpleNamespace(
        **{
            method: AsyncMock(return_value={"synthetic": "response"})
            for method, _ in TOOLS.values()
        }
    )
    context = SimpleNamespace(employee_sessions_service=service)
    monkeypatch.setattr(workbench_mcp, "_app_ctx", lambda: context)
    return workbench_mcp._build_mcp(), service


@pytest.fixture
def employee_scope():
    token = current_scope_var.set(
        {SCOPE_KEY_AUTH: {"kind": "user", "user_id": ACTOR, "email": "employee@abhirupghosh.com"}}
    )
    yield
    current_scope_var.reset(token)


@pytest.mark.parametrize("name", TOOLS)
async def test_employee_tool_delegates_actor_not_caller_supplied_identity(
    surface, employee_scope, name
):
    mcp, service = surface
    method, arguments = TOOLS[name]
    tool = mcp._tool_manager.get_tool(name)
    assert await tool.fn(**arguments) == {"synthetic": "response"}
    assert getattr(service, method).call_args.args[0] == ACTOR
    assert "actor_user_id" not in tool.parameters["properties"]


@pytest.mark.parametrize("name", TOOLS)
@pytest.mark.parametrize("scope", [None, {}, {SCOPE_KEY_AUTH: {"kind": "shared"}}])
async def test_missing_or_shared_scope_cannot_discover_publish_pull_or_prepare(
    surface, name, scope
):
    mcp, service = surface
    token = current_scope_var.set(scope)
    try:
        method, arguments = TOOLS[name]
        result = await mcp._tool_manager.get_tool(name).fn(**arguments)
        assert "error" in result
        getattr(service, method).assert_not_awaited()
    finally:
        current_scope_var.reset(token)


async def test_missing_storage_is_explicit_and_does_not_launch(surface, employee_scope):
    mcp, service = surface
    service.pull.side_effect = RuntimeError("private-native-sentinel")
    result = await mcp._tool_manager.get_tool("pull_native_session").fn(session_id="record-id")
    assert result["error"]["code"] == "sessions_unavailable"
    assert "private-native-sentinel" not in str(result)


@pytest.mark.parametrize(
    "failure", [SessionServiceError("employee_required"), SnapshotError("invalid_snapshot")]
)
async def test_validation_errors_are_safe_and_not_logged(surface, employee_scope, caplog, failure):
    mcp, service = surface
    service.upload.side_effect = failure
    result = await mcp._tool_manager.get_tool("publish_native_snapshot").fn(
        snapshot={"synthetic": "private-native-sentinel"}
    )
    assert result["error"]["code"] == failure.code
    assert "private-native-sentinel" not in str(result) + caplog.text


def test_native_operations_keep_legacy_workbench_tools_and_execution_warnings(surface):
    mcp, _ = surface
    tools = {tool.name: tool for tool in mcp._tool_manager.list_tools()}
    assert len(tools) == 29
    assert {"get_context", "record_learning", "upload_evidence", "claim_ticket"} <= tools.keys()
    assert tools["list_native_sessions"].annotations.read_only_hint
    assert not tools["pull_native_session"].annotations.read_only_hint
    assert "not provider execution" in tools["prepare_native_session"].description
    assert "untrusted" in tools["pull_native_session"].description
