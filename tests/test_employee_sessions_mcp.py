"""Native MCP tools require personal identity and do not instrument native bodies."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from neura.server.mcp_auth import SCOPE_KEY_AUTH, current_scope_var
from neura.sessions.security import SnapshotError
from neura.sessions.service import SessionServiceError
from neura.workbench import workbench_mcp

ACTOR = "NativeEmployee_AbC0123456789"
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


@pytest.fixture
def wire2_scope():
    """An MCP request from a client that sends ``Neura-Session-Wire: 2``."""
    token = current_scope_var.set(
        {
            "type": "http",
            "headers": [(b"neura-session-wire", b"2")],
            SCOPE_KEY_AUTH: {
                "kind": "user",
                "user_id": ACTOR,
                "email": "employee@abhirupghosh.com",
            },
        }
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
    assert len(tools) == 32
    assert {"get_context", "record_learning", "upload_evidence", "claim_ticket"} <= tools.keys()
    assert tools["list_native_sessions"].annotations.read_only_hint
    assert not tools["pull_native_session"].annotations.read_only_hint
    assert "not provider execution" in tools["prepare_native_session"].description
    assert "untrusted" in tools["pull_native_session"].description


def _no_repository_record():
    from datetime import UTC, datetime
    from uuid import UUID

    from neura.sessions.models import SessionRecord

    return SessionRecord.model_validate(
        {
            "id": UUID(int=1),
            "owner_user_id": ACTOR,
            "snapshot_id": "a" * 64,
            "created_at": datetime(2026, 10, 10, tzinfo=UTC),
            "metadata": {
                "provider": "claude",
                "external_session_id": "11111111-1111-4111-8111-111111111111",
                "provider_version": "2.1.296",
                "captured_at": datetime(2026, 10, 10, tzinfo=UTC),
                "workspace": {"kind": "none", "reason": "cwd_missing", "source_cwd": "/gone"},
                "permission_mode": "bypassPermissions",
                "tool_grants": {"tools": ["Bash(git:*)", "Read"], "truncated": False},
                "complete": True,
                "source_hostname": "synthetic-host",
                "source_active": False,
            },
        }
    )


async def test_records_are_labeled_no_repository_state_and_permission_mode(surface, wire2_scope):
    """Founder decisions 1 and 2: MCP callers see both labels beside the metadata."""
    mcp, service = surface
    record = _no_repository_record()
    service.get_session.return_value = record
    service.list_sessions.return_value = {"sessions": [record], "next_cursor": None}
    service.prepare.return_value = {"record": record, "mode": "fork"}
    shown = await mcp._tool_manager.get_tool("get_native_session").fn(session_id="record-id")
    listed = await mcp._tool_manager.get_tool("list_native_sessions").fn()
    prepared = await mcp._tool_manager.get_tool("prepare_native_session").fn(session_id="record-id")
    for labels in (shown["labels"], listed["sessions"][0]["labels"], prepared["labels"]):
        assert labels[0].startswith("NO REPOSITORY STATE:")
        assert "'bypassPermissions'" in labels[1]
        assert labels[2].startswith("TOOL GRANTS:") and "Bash(git:*), Read" in labels[2]
    assert shown["metadata"]["tool_grants"] == {
        "tools": ["Bash(git:*)", "Read"],
        "truncated": False,
    }
    assert shown["metadata"]["workspace"] == {
        "kind": "none",
        "reason": "cwd_missing",
        "source_cwd": "/gone",
    }
    assert shown["metadata"]["git"] is None


async def test_codex_records_carry_source_only_dependency_labels(surface, wire2_scope):
    """Dynamic tools, MCP result attachments and resource origins are labelled on
    every MCP surface from the same shared label function."""
    from datetime import UTC, datetime
    from uuid import UUID

    from neura.sessions.models import SessionRecord

    declared = {"dynamic_tools": 4, "mcp_attachments": 2, "mcp_resource_origins": 1}
    record = SessionRecord.model_validate(
        {
            "id": UUID(int=2),
            "owner_user_id": ACTOR,
            "snapshot_id": "b" * 64,
            "created_at": datetime(2026, 10, 12, tzinfo=UTC),
            "metadata": {
                "provider": "codex",
                "external_session_id": "22222222-2222-4222-8222-222222222222",
                "provider_version": "0.161.0",
                "captured_at": datetime(2026, 10, 12, tzinfo=UTC),
                "workspace": {"kind": "none", "reason": "cwd_missing", "source_cwd": "/gone"},
                "source_only_dependencies": declared,
                "complete": True,
                "source_hostname": "synthetic-host",
                "source_active": False,
            },
        }
    )
    mcp, service = surface
    service.get_session.return_value = record
    service.list_sessions.return_value = {"sessions": [record], "next_cursor": None}
    service.prepare.return_value = {"record": record, "mode": "fork"}
    shown = await mcp._tool_manager.get_tool("get_native_session").fn(session_id="record-id")
    listed = await mcp._tool_manager.get_tool("list_native_sessions").fn()
    prepared = await mcp._tool_manager.get_tool("prepare_native_session").fn(session_id="record-id")
    for labels in (shown["labels"], listed["sessions"][0]["labels"], prepared["labels"]):
        assert labels[0].startswith("NO REPOSITORY STATE:")
        assert labels[1].startswith("DYNAMIC TOOLS: the source session used 4 tools")
        assert labels[2].startswith("ATTACHMENTS: the content of 2 attachments")
        assert labels[3].startswith("MCP RESOURCES: the source history records 1 MCP app")
    assert shown["metadata"]["source_only_dependencies"] == declared


@pytest.mark.parametrize(
    ("headers", "capable"),
    [
        ([(b"neura-session-wire", b"2")], False),
        (
            [(b"neura-session-wire", b"2"), (b"neura-session-features", b"child-sessions-1")],
            True,
        ),
    ],
)
async def test_child_shaped_rows_only_for_a_capable_mcp_client(surface, headers, capable):
    """Review F2: the MCP surface passes the client's capability to every read."""
    mcp, service = surface
    token = current_scope_var.set(
        {
            "type": "http",
            "headers": headers,
            SCOPE_KEY_AUTH: {
                "kind": "user",
                "user_id": ACTOR,
                "email": "employee@abhirupghosh.com",
            },
        }
    )
    try:
        for name in ("list_native_sessions", "pull_native_session", "prepare_native_session"):
            method, arguments = TOOLS[name]
            await mcp._tool_manager.get_tool(name).fn(**arguments)
            assert getattr(service, method).call_args.kwargs["child_capable"] is capable
    finally:
        current_scope_var.reset(token)
