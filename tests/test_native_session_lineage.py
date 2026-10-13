"""Child sessions are uploaded but shown only inside their parent (founder decision).

Codex sub-agent threads are their own snapshots, linked to their parent by the server
from row 0 of their own bytes (never from client metadata). Claude sub-agents,
Workflow runs and workflow agents travel inside their parent's snapshot. Discovery
never lists a child on its own; the parent's detail lists its children. Synthetic
native stores, the real client and the real service over in-memory storage only.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, Mock

import httpx
import pytest
from cryptography.fernet import Fernet
from fastapi import FastAPI, Request
from fastapi.testclient import TestClient

from neura.sessions import capture, cli
from neura.sessions import client as client_module
from neura.sessions.capture import capture_one, capture_spooled, preflight_capture
from neura.sessions.models import SnapshotManifest
from neura.sessions.providers import ProviderSessionCheck, validate_provider_snapshot
from neura.sessions.publication import NativePublisher
from neura.sessions.security import SnapshotError, encrypt_snapshot
from neura.sessions.service import EmployeeSessionService, SessionServiceError
from neura.sessions.wire import CURRENT_WIRE, WIRE_HEADER
from tests._session_capture_helpers import SID, Store, write
from tests._session_capture_helpers import store as capture_store
from tests.test_native_session_object_transport import FakeStore
from tests.test_native_session_preflight import (
    PARENT,
    put,
    rollout,
    sid,
    subagent,
)
from tests.test_native_session_upload_ledger import (
    OTHER_OWNER,
    OWNER,
    TOKEN,
    Bridge,
    LedgerRepo,
    run_as,
)

store = capture_store
TS = "2026-10-07T12:00:00Z"


@pytest.fixture(autouse=True)
def token_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("NEURA_API_TOKEN", TOKEN)


@pytest.fixture
def service() -> EmployeeSessionService:
    users = AsyncMock()
    users.get_by_id.side_effect = lambda user_id: SimpleNamespace(
        id=user_id, is_active=True, role="member", agent_slot=None, deleted_at=None
    )
    return EmployeeSessionService(
        LedgerRepo(),  # type: ignore[arg-type]
        users,
        Fernet.generate_key().decode("ascii"),
        provider_validator=validate_provider_snapshot,
        manifest_checker=ProviderSessionCheck,
        object_store=FakeStore(),  # type: ignore[arg-type]
    )


def publish(store: Store, service: EmployeeSessionService, owner: str = OWNER) -> dict:
    bridge = Bridge(service, owner)
    with client_module.SessionClient(transport=bridge.transport()) as api:
        publisher = NativePublisher(
            api, home=store.home, provider_roots=store.roots, retry_sleep=lambda _: None
        )
        return publisher.poll()


def listed(service: EmployeeSessionService, **filters: Any) -> list:
    return run_as(OWNER, service.list_sessions(OWNER, **filters))["sessions"]


def by_external(service: EmployeeSessionService, external_id: str):
    return next(
        record
        for record, _ in service.repo.records.values()  # type: ignore[attr-defined]
        if record.metadata.external_session_id == external_id
    )


def family(service: EmployeeSessionService, record) -> dict:
    return run_as(OWNER, service.session_children(OWNER, str(record.id)))


# ---------------------------------------------------------------------------
# Codex: separate snapshots, server-derived linkage
# ---------------------------------------------------------------------------


def test_a_child_is_listed_only_inside_its_parent(store: Store, service) -> None:
    put(store, rollout(store), PARENT)
    put(store, subagent(store, SID, multi_agent_version="v2"), sid(1))
    assert publish(store, service) == {"uploaded": 2, "skipped": 0, "failed": 0}
    parent, child = by_external(service, PARENT), by_external(service, sid(1))
    assert [record.id for record in listed(service)] == [parent.id]
    assert listed(service, text=sid(1)) == []  # not even by text search
    assert listed(service, provider="codex", owner_user_id=OWNER) == [parent]
    shown = family(service, parent)
    assert shown["parent"] is None
    assert shown["children"] == [
        {
            "id": sid(1),
            "session_id": str(child.id),
            "kind": "spawned_subagent",
            "parent_id": PARENT,
            "nickname": "Explorer",
            "depth": 1,
            "captured_at": child.metadata.captured_at.isoformat(),
            "carried": False,
        }
    ]
    # Reached from the parent, a child is read, pulled and prepared like any session.
    assert run_as(OWNER, service.get_session(OWNER, str(child.id))) == child
    assert family(service, child)["parent"]["session_id"] == PARENT
    # An exact lookup of one owner's session (a transcript reference) still finds it.
    exact = listed(service, owner_user_id=OWNER, text=sid(1), include_children="true")
    assert [record.id for record in exact] == [child.id]
    for browsing in ({}, {"text": "{"}, {"owner_user_id": OWNER, "text": "spawned subagent"}):
        with pytest.raises(SessionServiceError) as refused:
            listed(service, include_children="true", **browsing)
        assert refused.value.code == "invalid_filters"
    # An exact lookup of the parent is just the parent, not every child naming it.
    exact_parent = listed(service, owner_user_id=OWNER, text=PARENT, include_children="true")
    assert [record.id for record in exact_parent] == [parent.id]


def test_a_child_stored_before_its_parent_appears_once_the_parent_exists(
    store: Store, service
) -> None:
    put(store, subagent(store, SID, multi_agent_version="v2"), sid(1))
    publish(store, service)
    assert listed(service) == []
    put(store, rollout(store), PARENT)
    publish(store, service)
    parent = by_external(service, PARENT)
    assert [record.id for record in listed(service)] == [parent.id]
    assert [child["id"] for child in family(service, parent)["children"]] == [sid(1)]


def test_an_older_cli_child_is_hidden_by_the_servers_own_derivation(
    store: Store, service, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A CLI that never declares the parent: the server derives it from the bytes."""
    original = capture._declared

    def undeclared(manifest, check):
        return original(manifest, check).model_copy(update={"parent_session": None})

    monkeypatch.setattr(capture, "_declared", undeclared)
    put(store, rollout(store), PARENT)
    put(store, subagent(store, SID, multi_agent_version="v2"), sid(1))
    publish(store, service)
    child = by_external(service, sid(1))
    assert child.metadata.parent_session is None
    parent = by_external(service, PARENT)
    assert [record.id for record in listed(service)] == [parent.id]
    assert [item["id"] for item in family(service, parent)["children"]] == [sid(1)]


def test_a_client_cannot_attach_a_session_to_or_hide_it_under_a_parent(
    store: Store, service, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Declaring a parent the bytes do not name is refused at finalize; the
    server's own derivation (a root here) is what decides visibility anyway."""
    original = capture._declared

    def forged(manifest, check):
        declared = original(manifest, check)
        return declared.model_copy(
            update={
                "parent_session": SnapshotManifest.model_validate(
                    {
                        **declared.model_dump(),
                        "parent_session": {"session_id": PARENT, "kind": "spawned_subagent"},
                    }
                ).parent_session
            }
        )

    put(store, rollout(store), sid(2))
    session = store.sessions()[0]
    with capture_spooled(session) as snapshot:
        monkeypatch.setattr(capture, "_declared", forged)
        with pytest.raises(SnapshotError) as caught:
            preflight_capture(session, snapshot)
        assert caught.value.code == "unsupported_schema"


def test_another_employees_child_never_joins_my_parent(store: Store, service) -> None:
    put(store, rollout(store), PARENT)
    publish(store, service, OWNER)
    # The other employee's store: only a child naming the same parent thread ID.
    os.remove(next(store.roots["codex"].rglob(f"*{PARENT}.jsonl")))
    put(store, subagent(store, SID, multi_agent_version="v2"), sid(3))
    publish(store, service, OTHER_OWNER)
    parent = by_external(service, PARENT)
    assert family(service, parent)["children"] == []
    assert [record.id for record in listed(service)] == [parent.id]


def test_inline_uploads_are_linked_from_their_bytes(store: Store, service) -> None:
    put(store, subagent(store, SID, multi_agent_version="v2"), sid(1))
    snapshot = capture_one(store.sessions()[0])
    record = run_as(OWNER, service.upload(OWNER, snapshot))
    lineage = service.repo.lineage[record.id]  # type: ignore[attr-defined]
    assert lineage.parent["session_id"] == PARENT
    assert listed(service) == []


def test_backfill_links_rows_stored_before_the_lineage_existed(
    store: Store, service, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Rows from before revision 085 (no lineage, no declaration) are derived from
    row 0 of their stored bytes: object-stored and inline alike."""
    original = capture._declared
    monkeypatch.setattr(
        capture,
        "_declared",
        lambda manifest, check: original(manifest, check).model_copy(
            update={"parent_session": None}
        ),
    )
    monkeypatch.setattr(service, "_verify_objects", lambda manifest, files: None)
    put(store, rollout(store), PARENT)
    put(store, subagent(store, SID, multi_agent_version="v2"), sid(1))
    publish(store, service)
    put(store, subagent(store, SID, multi_agent_version="v2"), sid(4))
    inline = capture_one(next(s for s in store.sessions() if s.external_session_id == sid(4)))
    repo = service.repo
    run_as(
        OWNER,
        repo.store(  # type: ignore[attr-defined]
            OWNER,
            snapshot_id="c" * 64,
            metadata=inline.metadata(),
            repository_identity=None,
            ciphertext=encrypt_snapshot(inline, key=service.encryption_key),
            domain="abhirupghosh.com",
        ),
    )
    assert len(listed(service)) == 3  # nothing linked yet: every row is listed
    counts = run_as(OWNER, service.backfill_lineage(limit=10))
    assert {key: counts[key] for key in ("checked", "children", "roots", "failed")} == {
        "checked": 3,
        "children": 2,
        "roots": 1,
        "failed": 0,
    }
    parent = by_external(service, PARENT)
    assert [record.id for record in listed(service)] == [parent.id]
    assert sorted(item["id"] for item in family(service, parent)["children"]) == [
        sid(1),
        sid(4),
    ]
    again = run_as(OWNER, service.backfill_lineage(limit=10, after=counts["after"]))
    assert again["checked"] == 0


# ---------------------------------------------------------------------------
# Claude: sub-agents and Workflow runs travel inside their parent
# ---------------------------------------------------------------------------


def _claude_row(kind: str, index: int, **fields: Any) -> dict[str, Any]:
    message = (
        {"role": "user", "content": "Inspect the fixture."}
        if kind == "user"
        else {"role": "assistant", "content": [{"type": "text", "text": "Native answer."}]}
    )
    return {
        "type": kind,
        "uuid": f"00000000-0000-4000-8000-{index:012d}",
        "parentUuid": None if index % 100 == 1 else f"00000000-0000-4000-8000-{index - 1:012d}",
        "sessionId": SID,
        "timestamp": TS,
        "message": message,
        **fields,
    }


def claude_family(store: Store, *, workflow_agent: dict | None = None) -> str:
    """A Claude session carrying one Agent-tool sub-agent and one Workflow run."""
    root = store.roots["claude"]
    prefix = f"projects/-synthetic-repo/{SID}"
    common = {"cwd": str(store.repo), "version": "2.1.293", "isSidechain": False}
    main = [_claude_row("user", 1, **common), _claude_row("assistant", 2, **common)]
    write(root, f"{prefix}.jsonl", main)
    sidechain = {"cwd": str(store.repo), "isSidechain": True}
    write(
        root,
        f"{prefix}/subagents/agent-a1.jsonl",
        [_claude_row("user", 101, agentId="a1", **sidechain)],
    )
    write(root, f"{prefix}/subagents/agent-a1.meta.json", {"agentType": "Explore"})
    run = f"{prefix}/subagents/workflows/wf_abc123"
    write(
        root,
        f"{run}/agent-w1.jsonl",
        [workflow_agent or _claude_row("user", 201, agentId="w1", **sidechain)],
    )
    write(root, f"{run}/agent-w1.meta.json", {"agentType": "workflow"})
    write(root, f"{run}/agent-w1.prefix.json", {"cached": "prefix"})
    write(
        root,
        f"{run}/journal.jsonl",
        [
            {"type": "launched"},
            {"type": "started", "key": "v2:a", "agentId": "w1", "label": "x", "phase": "y"},
            {"type": "result", "key": "v2:a", "agentId": "w1", "result": "done"},
        ],
    )
    write(root, f"{prefix}/workflows/wf_abc123.json", {"runId": "wf_abc123", "status": "done"})
    (root / prefix / "workflows/scripts").mkdir(parents=True)
    (root / prefix / "workflows/scripts/run-wf_abc123.js").write_text("NEVER READ")
    for path in (root / prefix).rglob("*"):
        settled = time.time() - 3600
        os.utime(path, (settled, settled))
    return prefix


def test_claude_carries_workflow_runs_inside_the_parent(store: Store) -> None:
    prefix = claude_family(store)
    session = store.sessions()[0]
    with capture_spooled(session) as snapshot:
        preflight_capture(session, snapshot)
        paths = {ref.path for ref in snapshot.manifest.artifacts}
    assert paths == {
        f"{prefix}.jsonl",
        f"{prefix}/subagents/agent-a1.jsonl",
        f"{prefix}/subagents/agent-a1.meta.json",
        f"{prefix}/subagents/workflows/wf_abc123/agent-w1.jsonl",
        f"{prefix}/subagents/workflows/wf_abc123/agent-w1.meta.json",
        f"{prefix}/subagents/workflows/wf_abc123/journal.jsonl",
        f"{prefix}/workflows/wf_abc123.json",
    }
    assert not any("workflow run records" in gap for gap in snapshot.manifest.gaps)


def test_a_claude_parent_lists_the_children_it_carries(store: Store, service) -> None:
    claude_family(store)
    assert publish(store, service) == {"uploaded": 1, "skipped": 0, "failed": 0}
    parent = by_external(service, SID)
    children = family(service, parent)["children"]
    assert [(child["kind"], child["id"], child["parent_id"]) for child in children] == [
        ("workflow_run", "wf_abc123", SID),
        ("spawned_subagent", "a1", SID),
        ("workflow_agent", "w1", "wf_abc123"),
    ]
    assert all(child["carried"] and child["nickname"] is None for child in children)


def test_a_workflow_the_provider_check_refuses_never_costs_its_parent(store: Store) -> None:
    """Valid JSON the provider check refuses (a non-sidechain workflow transcript):
    the parent is carried as before, without the workflow sidecars, and says so."""
    claude_family(
        store,
        workflow_agent=_claude_row(
            "user", 201, agentId="w1", cwd=str(store.repo), isSidechain=False
        ),
    )
    session = store.sessions()[0]
    snapshot = capture_spooled(session)
    admitted, _ = capture.admit_capture(session, snapshot, [])
    with admitted:
        paths = {ref.path for ref in admitted.manifest.artifacts}
        assert not any("workflows" in path for path in paths)
        assert any("did not pass validation" in gap for gap in admitted.manifest.gaps)
        assert len(paths) == 3


def test_workflows_beyond_the_transfer_limits_are_left_out_not_the_parent(
    store: Store, monkeypatch: pytest.MonkeyPatch
) -> None:
    claude_family(store)
    monkeypatch.setattr(capture, "MAX_ARTIFACTS", 4)
    with capture_spooled(store.sessions()[0]) as snapshot:
        assert not any("workflows" in ref.path for ref in snapshot.manifest.artifacts)
        assert any("transfer limits" in gap for gap in snapshot.manifest.gaps)


# ---------------------------------------------------------------------------
# Surfaces: route, MCP, client and CLI
# ---------------------------------------------------------------------------


def test_the_children_route_is_wire2(monkeypatch: pytest.MonkeyPatch) -> None:
    from neura.server import api_auth
    from neura.server import api_employee_sessions as api

    monkeypatch.setattr(api_auth, "_employee_sessions_rate_limiter", None)
    monkeypatch.setattr(api_auth, "_employee_sessions_route_limiters", {})
    stub = AsyncMock()
    stub.session_children.return_value = {"session_id": "x", "parent": None, "children": []}
    app = FastAPI()
    app.include_router(api.employee_sessions_router)
    app.state.ctx = SimpleNamespace(employee_sessions_service=stub)

    async def auth(request: Request):
        request.state.user = SimpleNamespace(id=OWNER, is_active=True, auth_user_id=None)
        request.state.identity_link_unverified = False
        return OWNER

    app.dependency_overrides[api_auth.api_auth_dependency] = auth
    monkeypatch.setattr(api, "verify_api_token", lambda value: False)
    http = TestClient(app)
    path = "/api/employee/sessions/v2/11111111-1111-4111-8111-111111111111/children"
    capable = {WIRE_HEADER: str(CURRENT_WIRE), "Neura-Session-Features": "child-sessions-1"}
    response = http.get(path, headers=capable)
    assert response.status_code == 200, response.text
    assert response.json()["children"] == []
    assert response.headers[WIRE_HEADER] == str(CURRENT_WIRE)
    assert stub.session_children.await_args.args[0] == OWNER
    assert stub.session_children.await_args.kwargs == {"child_capable": True}
    # Without the capability the service is asked to refuse (round 2).
    http.get(path, headers={WIRE_HEADER: str(CURRENT_WIRE)})
    assert stub.session_children.await_args.kwargs == {"child_capable": False}


async def test_mcp_get_shows_the_children_inside_the_parent(monkeypatch) -> None:
    from neura.server.mcp_auth import SCOPE_KEY_AUTH, current_scope_var
    from neura.workbench import workbench_mcp

    service = SimpleNamespace(
        get_session=AsyncMock(return_value={"id": "parent"}),
        session_children=AsyncMock(
            return_value={"parent": None, "children": [{"id": "child", "carried": False}]}
        ),
    )
    monkeypatch.setattr(
        workbench_mcp, "_app_ctx", lambda: SimpleNamespace(employee_sessions_service=service)
    )
    mcp = workbench_mcp._build_mcp()
    token = current_scope_var.set(
        {
            "type": "http",
            "headers": [
                (b"neura-session-wire", b"2"),
                (b"neura-session-features", b"child-sessions-1"),
            ],
            SCOPE_KEY_AUTH: {"kind": "user", "user_id": OWNER, "email": "e@abhirupghosh.com"},
        }
    )
    try:
        shown = await mcp._tool_manager.get_tool("get_native_session").fn(session_id="parent")
    finally:
        current_scope_var.reset(token)
    assert shown["children"] == [{"id": "child", "carried": False}]
    assert shown["id"] == "parent"
    assert service.session_children.await_args.kwargs == {"child_capable": True}


def test_cli_show_prints_the_children(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    api = Mock()
    api.__enter__ = Mock(return_value=api)
    api.__exit__ = Mock(return_value=None)
    api.show_session.return_value = Mock(model_dump=Mock(return_value={"id": "p"}))
    api.session_children.return_value = {"parent": None, "children": [{"id": "c"}]}
    monkeypatch.setattr(cli, "SessionClient", Mock(return_value=api))
    monkeypatch.setattr(cli, "_record_json", lambda record: {"id": "p"})
    args = argparse.Namespace(
        sessions_command="show",
        session_id="11111111-1111-4111-8111-111111111111",
        api_url="https://api.example.test",
        allow_loopback_http=False,
    )
    assert cli.run_sessions_command(args) == 0
    assert json.loads(capsys.readouterr().out) == {
        "id": "p",
        "parent": None,
        "children": [{"id": "c"}],
    }


def test_client_exact_lookup_falls_back_on_a_server_without_children() -> None:
    seen: list[httpx.URL] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request.url)
        if "include_children" in request.url.params:
            return httpx.Response(422, json={"detail": "Invalid session discovery filters."})
        return httpx.Response(
            200, json={"sessions": [], "next_cursor": None}, headers={WIRE_HEADER: "2"}
        )

    with client_module.SessionClient(transport=httpx.MockTransport(handler)) as api:
        page = api.list_sessions(
            owner_user_id=OWNER, text=SID, provider="codex", include_children=True
        )
    assert page == {"sessions": [], "next_cursor": None}
    assert ["include_children" in url.params for url in seen] == [True, False]


def test_backfill_script_walks_every_batch_once(monkeypatch: pytest.MonkeyPatch, capsys) -> None:
    import importlib.util

    import neura.db.connection as connection
    import neura.sessions.service as service_module

    spec = importlib.util.spec_from_file_location(
        "backfill_native_session_lineage",
        Path(__file__).parents[1] / "scripts/backfill_native_session_lineage.py",
    )
    assert spec is not None and spec.loader is not None
    script = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(script)
    pool = SimpleNamespace(connect=AsyncMock(), disconnect=AsyncMock())
    monkeypatch.setattr(connection, "DatabasePool", lambda **_: pool)
    batches = [
        {"checked": 2, "children": 1, "roots": 1, "failed": 0, "after": ("t1", "a")},
        {"checked": 1, "children": 0, "roots": 0, "failed": 1, "after": ("t2", "b")},
        {"checked": 0, "children": 0, "roots": 0, "failed": 0, "after": None},
    ]
    stub = SimpleNamespace(backfill_lineage=AsyncMock(side_effect=batches))
    monkeypatch.setattr(service_module, "build_employee_session_service", lambda *_: stub)
    assert asyncio.run(script._amain(["--limit", "5"])) == 1
    assert json.loads(capsys.readouterr().out) == {
        "checked": 3,
        "children": 1,
        "roots": 1,
        "failed": 1,
    }
    afters = [call.kwargs["after"] for call in stub.backfill_lineage.await_args_list]
    assert afters == [None, ("t1", "a"), ("t2", "b")]
    pool.disconnect.assert_awaited_once()


def test_a_workflow_link_or_unknown_directory_never_costs_the_parent(store: Store) -> None:
    prefix = claude_family(store)
    root = store.roots["claude"]
    (root / prefix / "subagents/workflows/wf_abc123/unknown-dir").mkdir()
    journal = root / prefix / "subagents/workflows/wf_abc123/journal.jsonl"
    os.link(journal, store.home / "journal-second-link")
    with capture_spooled(store.sessions()[0]) as snapshot:
        assert not any("workflows" in ref.path for ref in snapshot.manifest.artifacts)
        assert len(snapshot.manifest.artifacts) == 3


def test_a_workflow_still_being_written_never_costs_the_parent(
    store: Store, monkeypatch: pytest.MonkeyPatch
) -> None:
    claude_family(store)
    original = capture._inventory
    calls = {"count": 0}

    def changing(session, omitted=None, *, carry_workflows=True):
        inventory = original(session, omitted, carry_workflows=carry_workflows)
        if carry_workflows:
            calls["count"] += 1
            inventory = {**inventory, f"changing-{calls['count']}": (calls["count"],)}
        return inventory

    monkeypatch.setattr(capture, "_inventory", changing)
    with capture_spooled(store.sessions()[0]) as snapshot:
        assert not any("workflows" in ref.path for ref in snapshot.manifest.artifacts)
        assert any("did not pass validation" in gap for gap in snapshot.manifest.gaps)


def test_the_no_repository_dedupe_finds_child_records(store: Store) -> None:
    """A sub-agent thread is never listed on its own, but the exact lookup the
    no-repository dedupe makes still sees its Git-bound record."""
    plain = store.home / "plain-directory"
    plain.mkdir()
    rows = subagent(store, SID, multi_agent_version="v2")
    rows[0]["payload"]["cwd"] = str(plain)
    session = put(store, rows, sid(5))
    seen: list[httpx.URL] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request.url)
        return httpx.Response(
            200, json={"sessions": [], "next_cursor": None}, headers={WIRE_HEADER: "2"}
        )

    with (
        capture_spooled(session) as snapshot,
        client_module.SessionClient(transport=httpx.MockTransport(handler)) as api,
    ):
        assert snapshot.manifest.workspace is not None
        assert api.find_repository_capture(snapshot) is None
    assert seen and seen[0].params["include_children"] == "true"
    assert seen[0].params["text"] == sid(5)


async def test_mcp_get_hides_children_from_a_client_without_the_capability(monkeypatch) -> None:
    """Round 2: the real service refuses child metadata to an older MCP client, so
    get_native_session shows the session itself and no children."""
    from neura.server.mcp_auth import SCOPE_KEY_AUTH, current_scope_var
    from neura.sessions.service import EmployeeSessionService, SessionServiceError
    from neura.workbench import workbench_mcp

    async def children(actor, session_id, *, child_capable=True):
        if not child_capable:
            raise SessionServiceError("client_upgrade_required")
        return {"parent": None, "children": [{"id": "child", "carried": False}]}

    service = SimpleNamespace(
        get_session=AsyncMock(return_value={"id": "parent"}), session_children=children
    )
    monkeypatch.setattr(
        workbench_mcp, "_app_ctx", lambda: SimpleNamespace(employee_sessions_service=service)
    )
    mcp = workbench_mcp._build_mcp()
    token = current_scope_var.set(
        {
            "type": "http",
            "headers": [(b"neura-session-wire", b"2")],
            SCOPE_KEY_AUTH: {"kind": "user", "user_id": OWNER, "email": "e@abhirupghosh.com"},
        }
    )
    try:
        shown = await mcp._tool_manager.get_tool("get_native_session").fn(session_id="parent")
    finally:
        current_scope_var.reset(token)
    assert shown == {"id": "parent"}
    assert EmployeeSessionService.session_children.__kwdefaults__ == {"child_capable": True}


def test_the_service_refuses_child_metadata_without_the_capability(store: Store, service) -> None:
    from neura.sessions.service import SessionServiceError

    with pytest.raises(SessionServiceError) as caught:
        run_as(
            OWNER,
            service.session_children(
                OWNER, "11111111-1111-4111-8111-111111111111", child_capable=False
            ),
        )
    assert caught.value.code == "client_upgrade_required"
