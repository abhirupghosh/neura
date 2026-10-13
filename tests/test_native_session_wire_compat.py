"""Native-session wire negotiation: all four CLI/server version combinations.

* old CLI (frozen 25a76608 models, no ``Neura-Session-Wire`` header) -> new server
* new CLI (sends the header) -> new server
* new CLI -> old server (no ``/v2`` routes, no response header)
* old CLI -> old server (baseline: the shapes it was built for)

The "new server" is the real router and EmployeeSessionService over an in-memory
repository that mirrors the repository's wire-1 rules (the SQL itself is pinned in
tests/test_employee_sessions_integration.py). The "old server" is a FastAPI app with
only the version-one routes, so its 404s are FastAPI's own. Synthetic data only.
"""

from __future__ import annotations

import argparse
import base64
import functools
import hashlib
import json
from collections.abc import Iterator
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, Mock
from uuid import UUID, uuid4

import httpx
import pytest
from cryptography.fernet import Fernet
from fastapi import FastAPI, HTTPException, Request
from fastapi.testclient import TestClient

from neura.server import api_employee_sessions as api
from neura.server.api_auth import api_auth_dependency, employee_sessions_rate_limit_dependency
from neura.server.mcp_auth import SCOPE_KEY_AUTH, current_scope_var
from neura.sessions import cli, client
from neura.sessions.models import (
    GitBinding,
    NativeArtifact,
    NoWorkspace,
    SessionRecord,
    SessionSnapshot,
    ToolGrants,
)
from neura.sessions.repository import (
    EmployeeSessionTransportError,
    EmployeeSessionWireError,
    ObjectState,
)
from neura.sessions.security import encrypt_snapshot
from neura.sessions.service import EmployeeSessionService, SessionServiceError, _owned_snapshot_id
from neura.sessions.wire import (
    CHILD_SESSIONS_FEATURE,
    CURRENT_WIRE,
    FEATURES_HEADER,
    LEGACY_WIRE,
    WIRE_HEADER,
    child_capable,
    legacy_compatible,
    legacy_representable,
    negotiate,
    scope_child_capable,
    scope_wire,
)
from tests import _session_wire_v1 as v1

OWNER = "NativeOwner_AbC0123456789"
RECIPIENT = "NativeRecipient_ZyX987654"
SID = "33333333-3333-4333-8333-333333333333"
NOW = datetime(2026, 10, 7, tzinfo=UTC)
BASE = "/api/employee/sessions"
ORIGIN = "https://api.fixture.example.com"
FIXTURE_TOKEN = "fixture-personal-token"
GIT = GitBinding(
    repo_url="https://github.com/example/sample.git",
    commit_sha="a" * 40,
    source_cwd="/synthetic/sample",
    dirty=False,
)


# Claude file-history paths outside the workspace (a wire-2 metadata field).
HISTORY = {"source_home": "/synthetic/.claude", "provider_home": 17, "other": 1}
# Codex dynamic tools / MCP attachments / resource origins (a wire-2 metadata field).
SOURCE_ONLY = {"dynamic_tools": 225, "mcp_attachments": 59, "mcp_resource_origins": 1}


def codex_snapshot(**metadata: Any) -> SessionSnapshot:
    # A session_meta Codex 0.161 decodes (security.codex_session_meta admits no other).
    meta = {
        "id": SID,
        "timestamp": "2026-10-07T12:00:00Z",
        "cwd": GIT.source_cwd,
        "originator": "codex_cli_rs",
        "cli_version": "0.161.0",
    }
    row = {"timestamp": "2026-10-07T12:00:00Z", "type": "session_meta", "payload": meta}
    data = (json.dumps(row) + "\n").encode()
    return SessionSnapshot(
        provider="codex",
        external_session_id=SID,
        provider_version="0.161.0",
        captured_at=NOW,
        complete=True,
        source_hostname="synthetic-host",
        source_active=False,
        git=GIT,
        artifacts=[
            NativeArtifact(
                path=f"sessions/2026/10/07/rollout-2026-10-07T12-00-00-{SID}.jsonl",
                data_base64=base64.b64encode(data).decode("ascii"),
                sha256=hashlib.sha256(data).hexdigest(),
            )
        ],
        **metadata,
    )


def snapshot(*, permission_mode: str | None = None, **binding: Any) -> SessionSnapshot:
    rows = [{"type": "user", "sessionId": SID, "message": {"role": "user", "content": "x"}}]
    if permission_mode:
        rows.insert(
            0, {"type": "permission-mode", "sessionId": SID, "permissionMode": permission_mode}
        )
    data = b"".join((json.dumps(row) + "\n").encode() for row in rows)
    return SessionSnapshot(
        provider="claude",
        external_session_id=SID,
        provider_version="synthetic-v1",
        captured_at=NOW,
        complete=True,
        source_hostname="synthetic-host",
        source_active=False,
        permission_mode=permission_mode,
        artifacts=[
            NativeArtifact(
                path=f"projects/-synthetic-sample/{SID}.jsonl",
                data_base64=base64.b64encode(data).decode("ascii"),
                sha256=hashlib.sha256(data).hexdigest(),
            )
        ],
        **(binding or {"git": GIT}),
    )


def record_of(value: SessionSnapshot, created: int) -> SessionRecord:
    return SessionRecord(
        id=uuid4(),
        owner_user_id=OWNER,
        snapshot_id=_owned_snapshot_id(OWNER, value),
        metadata=value.metadata(),
        created_at=NOW.replace(minute=created),
    )


def _fake_child_shaped(record, state) -> bool:
    """Mirror of repository._child_shaped over a fake row."""
    from neura.sessions.repository import _child_shaped

    artifacts = state.artifacts if isinstance(state, ObjectState) else ()
    return _child_shaped(record, list(artifacts))


class WireRepo:
    """In-memory repository mirroring the wire-1 rules of the real SQL repository."""

    def __init__(self, key: str) -> None:
        self.rows: dict[UUID, tuple[SessionRecord, Any]] = {}
        self.audit: list[tuple[str, str, UUID]] = []
        self.key = key

    def add_inline(self, value: SessionSnapshot, created: int) -> SessionRecord:
        record = record_of(value, created)
        self.rows[record.id] = (record, encrypt_snapshot(value, key=self.key))
        return record

    def add_object(self, value: SessionSnapshot, created: int) -> SessionRecord:
        record = record_of(value, created)
        self.rows[record.id] = (record, ObjectState(uuid4(), OWNER, b"wrapped", ()))
        return record

    async def is_verified_employee(self, actor: str, domain: str) -> bool:
        return True

    @staticmethod
    def _legacy(record: SessionRecord, state: Any) -> None:
        if isinstance(state, ObjectState):
            raise EmployeeSessionTransportError
        if not legacy_compatible(record.metadata):
            raise EmployeeSessionWireError

    async def list_records(
        self, *, limit: int, legacy_wire: bool = False, child_capable: bool = True, **_: Any
    ):
        rows = sorted(self.rows.values(), key=lambda row: row[0].created_at, reverse=True)
        if not child_capable:
            rows = [row for row in rows if not _fake_child_shaped(*row)]
        if legacy_wire:
            rows = [
                row
                for row in rows
                if not isinstance(row[1], ObjectState) and legacy_compatible(row[0].metadata)
            ]
        return [record for record, _ in rows[:limit]]

    async def get(self, session_id: UUID, *, legacy_wire: bool = False, child_capable: bool = True):
        found = self.rows.get(session_id)
        if found is None:
            return None
        if legacy_wire:
            self._legacy(*found)
        if not child_capable and _fake_child_shaped(*found):
            raise EmployeeSessionWireError
        return found[0]

    async def access_snapshot(
        self,
        actor,
        session_id,
        *,
        action,
        domain,
        accept_objects=False,
        legacy_wire=False,
        child_capable=True,
    ):
        found = self.rows.get(session_id)
        if found is None:
            return None
        record, state = found
        if isinstance(state, ObjectState) and not accept_objects and action == "pull":
            raise EmployeeSessionTransportError
        if legacy_wire:
            self._legacy(record, state)
        if not child_capable and _fake_child_shaped(record, state):
            raise EmployeeSessionWireError
        self.audit.append((action, actor, session_id))
        return record, state


@pytest.fixture
def server() -> SimpleNamespace:
    key = Fernet.generate_key().decode("ascii")
    repo = WireRepo(key)
    users = AsyncMock()
    users.get_by_id.side_effect = lambda user_id: SimpleNamespace(
        id=user_id, is_active=True, role="member", agent_slot=None, deleted_at=None
    )
    service = EmployeeSessionService(repo, users, key)  # type: ignore[arg-type]
    records = SimpleNamespace(
        legacy=repo.add_inline(snapshot(), 1),
        no_repo=repo.add_inline(
            snapshot(
                workspace=NoWorkspace(
                    kind="none", reason="cwd_missing", source_cwd="/synthetic/gone"
                )
            ),
            2,
        ),
        bypass=repo.add_inline(snapshot(permission_mode="bypassPermissions"), 3),
        objects=repo.add_object(snapshot(), 4),
        history=repo.add_inline(snapshot(git=GIT, out_of_workspace_file_history=HISTORY), 5),
        sources=repo.add_inline(codex_snapshot(source_only_dependencies=SOURCE_ONLY), 6),
    )
    app = FastAPI()
    app.include_router(api.employee_sessions_router)
    app.state.ctx = SimpleNamespace(employee_sessions_service=service)

    async def auth(request: Request) -> str:
        request.state.user = SimpleNamespace(id=RECIPIENT, is_active=True, auth_user_id=None)
        request.state.identity_link_unverified = False
        return RECIPIENT

    app.dependency_overrides[api_auth_dependency] = auth
    app.dependency_overrides[employee_sessions_rate_limit_dependency] = lambda: None
    return SimpleNamespace(app=app, http=TestClient(app), repo=repo, records=records)


def old_server(records: list[dict[str, Any]]) -> FastAPI:
    """The pre-version-two server: version-one routes only, no wire header."""
    app = FastAPI()

    @app.get(BASE)
    async def listing() -> dict[str, Any]:
        return {"sessions": records, "next_cursor": None}

    @app.get(BASE + "/{session_id}")
    async def show(session_id: str) -> dict[str, Any]:
        for item in records:
            if item["id"] == session_id:
                return item
        raise HTTPException(404, {"code": "not_found", "message": "Session snapshot not found."})

    @app.post(BASE + "/{session_id}/pull")
    async def pull(session_id: str) -> dict[str, Any]:
        raise AssertionError("a wire-2 CLI never pulls through the version-one route")

    return app


def bridge(app: FastAPI, seen: list[httpx.Request] | None = None) -> httpx.MockTransport:
    """Sync MockTransport forwarding SessionClient requests into an ASGI app."""
    http = TestClient(app)

    def handler(request: httpx.Request) -> httpx.Response:
        if seen is not None:
            seen.append(request)
        response = http.request(
            request.method,
            request.url.raw_path.decode("ascii"),
            headers={key: value for key, value in request.headers.items() if key.lower() != "host"},
            content=request.content,
        )
        return httpx.Response(
            response.status_code, headers=response.headers, content=response.content
        )

    return httpx.MockTransport(handler)


@pytest.fixture(autouse=True)
def own_token(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("NEURA_API_TOKEN", FIXTURE_TOKEN)


def new_client(app: FastAPI, seen: list[httpx.Request] | None = None) -> client.SessionClient:
    return client.SessionClient(ORIGIN, transport=bridge(app, seen))


# ---------------------------------------------------------------------------
# Negotiation primitives
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "values,expected",
    [
        ([], LEGACY_WIRE),
        (["1"], LEGACY_WIRE),
        (["0"], LEGACY_WIRE),
        (["2"], CURRENT_WIRE),
        ([" 2 "], CURRENT_WIRE),
        (["3"], CURRENT_WIRE),  # a newer client still gets what this server speaks
        (["2", "2"], LEGACY_WIRE),  # repeated: ambiguous, never guess up
        (["two"], LEGACY_WIRE),
        (["-2"], LEGACY_WIRE),
        (["²"], LEGACY_WIRE),  # Unicode digit
        (["99999"], LEGACY_WIRE),
    ],
)
def test_negotiation_only_guesses_down(values: list[str], expected: int) -> None:
    assert negotiate(values) == expected


def test_mcp_scope_wire_reads_request_headers() -> None:
    assert scope_wire(None) == LEGACY_WIRE
    assert scope_wire({SCOPE_KEY_AUTH: {}}) == LEGACY_WIRE  # synthetic scope, no headers
    assert scope_wire({"headers": [(b"neura-session-wire", b"2")]}) == CURRENT_WIRE
    assert scope_wire({"headers": [(b"Neura-Session-Wire", b"2")]}) == CURRENT_WIRE
    assert scope_wire({"headers": [(b"x-other", b"2")]}) == LEGACY_WIRE


def test_wire2_field_list_is_exactly_what_the_deployed_cli_lacks() -> None:
    """Adding an optional metadata field (e.g. ``tool_grants``) without listing it in
    WIRE2_METADATA_FIELDS would let it reach wire-1 clients: this pins the list."""
    from neura.sessions.models import SnapshotMetadata
    from neura.sessions.wire import WIRE2_METADATA_FIELDS

    added = set(SnapshotMetadata.model_fields) - set(v1.SnapshotMetadata.model_fields)
    assert added == set(WIRE2_METADATA_FIELDS)


def test_legacy_representable_walks_payloads(server: SimpleNamespace) -> None:
    legacy, no_repo = server.records.legacy, server.records.no_repo
    assert legacy_representable({"sessions": [legacy], "next_cursor": None})
    assert not legacy_representable({"sessions": [legacy, no_repo]})
    assert not legacy_representable({"record": server.records.bypass, "provenance": {}})
    assert not legacy_representable(snapshot(permission_mode="bypassPermissions"))
    grants = ToolGrants(tools=("Skill(review)",), truncated=False)
    assert not legacy_representable(
        legacy.model_copy(
            update={"metadata": legacy.metadata.model_copy(update={"tool_grants": grants})}
        )
    )
    assert not legacy_representable(server.records.history)
    assert server.records.history.metadata.out_of_workspace_file_history is not None
    assert not legacy_representable(server.records.sources)
    assert server.records.sources.metadata.source_only_dependencies is not None
    # A Codex session without source-only state stays wire-1 representable.
    assert legacy_representable(record_of(codex_snapshot(), 7))


# ---------------------------------------------------------------------------
# 1. Old CLI (no header, frozen 25a76608 models) -> new server
# ---------------------------------------------------------------------------


def test_old_cli_list_gets_only_records_it_parses_with_identical_meaning(server) -> None:
    response = server.http.get(BASE)
    assert response.status_code == 200
    body = response.json()
    assert [item["id"] for item in body["sessions"]] == [str(server.records.legacy.id)]
    for item in body["sessions"]:
        parsed = v1.SessionRecord.model_validate(item)  # extra="forbid", Git required
        assert parsed.model_dump(mode="json") == item
    for field in (
        "workspace",
        "permission_mode",
        "out_of_workspace_file_history",
        "source_only_dependencies",
        "labels",
    ):
        assert field not in response.text


@pytest.mark.parametrize(
    "name,code",
    [
        ("no_repo", "client_upgrade_required"),
        ("bypass", "client_upgrade_required"),
        ("history", "client_upgrade_required"),
        ("sources", "client_upgrade_required"),
        ("objects", "transport_upgrade_required"),
    ],
)
@pytest.mark.parametrize("route", ["show", "pull", "prepare"])
def test_old_cli_by_id_gets_an_explicit_upgrade_code_and_no_audit(server, name, code, route):
    record = getattr(server.records, name)
    path = f"{BASE}/{record.id}" + ("" if route == "show" else f"/{route}")
    response = server.http.get(path) if route == "show" else server.http.post(path)
    assert response.status_code == 409
    assert response.json()["detail"]["code"] == code
    assert "permission" not in response.json()["detail"]["code"]
    for field in (
        "workspace",
        "permission_mode",
        "bypassPermissions",
        "/synthetic/gone",
        "out_of_workspace_file_history",
        "/synthetic/.claude",
        "source_only_dependencies",
    ):
        assert field not in response.text
    assert server.repo.audit == []


def test_old_cli_still_shows_pulls_and_prepares_records_it_understands(server) -> None:
    record = server.records.legacy
    shown = server.http.get(f"{BASE}/{record.id}")
    assert v1.SessionRecord.model_validate(shown.json()).id == record.id
    pulled = server.http.post(f"{BASE}/{record.id}/pull")
    assert pulled.status_code == 200, pulled.text
    v1.SessionRecord.model_validate(pulled.json()["record"])
    assert v1.SessionSnapshot.model_validate(pulled.json()["snapshot"]).git is not None
    prepared = server.http.post(f"{BASE}/{record.id}/prepare")
    assert prepared.status_code == 200 and prepared.json()["mode"] == "fork"
    v1.SessionRecord.model_validate(prepared.json()["record"])
    assert [action for action, *_ in server.repo.audit] == ["pull", "prepare"]


@pytest.mark.parametrize("header", [{}, {WIRE_HEADER: "1"}, {WIRE_HEADER: "nonsense"}])
def test_every_response_is_stamped_so_new_clients_can_detect_this_server(server, header):
    missing = server.http.get(f"{BASE}/{uuid4()}", headers=header)
    assert missing.status_code == 404 and missing.headers[WIRE_HEADER] == "2"
    upgrade = server.http.get(f"{BASE}/{server.records.no_repo.id}", headers=header)
    assert upgrade.status_code == 409 and upgrade.headers[WIRE_HEADER] == "2"
    listing = server.http.get(BASE, headers=header)
    assert listing.status_code == 200 and listing.headers[WIRE_HEADER] == "2"
    bad_filter = server.http.get(BASE + "?unexpected=1", headers=header)
    assert bad_filter.status_code == 422 and bad_filter.headers[WIRE_HEADER] == "2"
    v2_missing = server.http.post(f"{BASE}/v2/{uuid4()}/artifacts/x/download", headers=header)
    assert v2_missing.status_code == 404 and v2_missing.headers[WIRE_HEADER] == "2"


def test_auth_failures_are_stamped_too(server, monkeypatch) -> None:
    async def anonymous(request: Request) -> str:
        raise HTTPException(401, "Bearer token required.")

    server.app.dependency_overrides[api_auth_dependency] = anonymous
    response = server.http.get(BASE)
    assert response.status_code == 401 and response.headers[WIRE_HEADER] == "2"


def test_boundary_guard_never_sends_a_legacy_client_new_fields(monkeypatch) -> None:
    """Even if a service path forgot the wire check, the REST boundary refuses."""
    leaked = SessionRecord(
        id=uuid4(),
        owner_user_id=OWNER,
        snapshot_id="a" * 64,
        created_at=NOW,
        metadata=snapshot(
            workspace=NoWorkspace(kind="none", reason="no_commits", source_cwd="/synthetic/x")
        ).metadata(),
    )
    service = AsyncMock()
    service.get_session.return_value = leaked
    service.list_sessions.return_value = {"sessions": [leaked], "next_cursor": None}
    app = FastAPI()
    app.include_router(api.employee_sessions_router)
    app.state.ctx = SimpleNamespace(employee_sessions_service=service)

    async def auth(request: Request) -> str:
        request.state.user = SimpleNamespace(id=RECIPIENT, is_active=True, auth_user_id=None)
        request.state.identity_link_unverified = False
        return RECIPIENT

    app.dependency_overrides[api_auth_dependency] = auth
    app.dependency_overrides[employee_sessions_rate_limit_dependency] = lambda: None
    http = TestClient(app)
    for response in (http.get(BASE), http.get(f"{BASE}/{leaked.id}")):
        assert response.status_code == 409
        assert response.json()["detail"]["code"] == "client_upgrade_required"
        assert "workspace" not in response.text
    wire2 = http.get(f"{BASE}/{leaked.id}", headers={WIRE_HEADER: "2"})
    assert wire2.status_code == 200 and wire2.json()["metadata"]["workspace"]["kind"] == "none"


# ---------------------------------------------------------------------------
# 2. New CLI (sends the header) -> new server
# ---------------------------------------------------------------------------


def test_new_cli_sends_the_header_and_sees_every_record(server) -> None:
    seen: list[httpx.Request] = []
    with new_client(server.app, seen) as connection:
        page = connection.list_sessions(limit=10)
        by_id = {record.id: record for record in page["sessions"]}
        assert set(by_id) == {r.id for r in vars(server.records).values()}
        assert by_id[server.records.no_repo.id].metadata.workspace is not None
        assert by_id[server.records.bypass.id].metadata.permission_mode == "bypassPermissions"
        shown = connection.show_session(str(server.records.no_repo.id))
        assert shown == server.records.no_repo
        connection.prepare_continuation(server.records.objects)  # object rows prepare
    assert seen and all(request.headers[WIRE_HEADER] == "2" for request in seen)


def test_new_cli_missing_session_on_new_server_is_not_found_not_upgrade(server) -> None:
    missing = server.records.legacy.model_copy(update={"id": uuid4()})
    with new_client(server.app) as connection:
        with pytest.raises(client.SessionClientError) as caught:
            connection.show_session(str(missing.id))
        assert caught.value.code == "not_found"
        with pytest.raises(client.SessionClientError) as caught:
            connection.pull_snapshot(missing)  # a /v2 path, stamped 404
        assert caught.value.code == "not_found"


# ---------------------------------------------------------------------------
# 3. New CLI -> old server (no /v2 routes, no response header)
# ---------------------------------------------------------------------------


@pytest.fixture
def legacy_payloads(server) -> list[dict[str, Any]]:
    return [json.loads(server.records.legacy.model_dump_json())]


def test_new_cli_reads_an_old_server_and_names_the_missing_upgrade(legacy_payloads) -> None:
    app = old_server(legacy_payloads)
    record_id = legacy_payloads[0]["id"]
    with client.SessionClient(ORIGIN, transport=bridge(app)) as connection:
        page = connection.list_sessions()
        assert [str(record.id) for record in page["sessions"]] == [record_id]
        record = connection.show_session(record_id)
        with pytest.raises(client.SessionClientError) as caught:
            connection.pull_snapshot(record)
        assert caught.value.code == "server_upgrade_required"
        with pytest.raises(client.SessionClientError) as caught:
            connection._request("POST", f"{client.SESSION_PATH}/v2/uploads", body={})
        assert caught.value.code == "server_upgrade_required"
        with pytest.raises(client.SessionClientError) as caught:
            connection.show_session(str(uuid4()))  # a real missing session stays not_found
        assert caught.value.code == "not_found"


def _parser():
    import argparse

    root = argparse.ArgumentParser()
    commands = root.add_subparsers(dest="command", required=True)
    cli.register_sessions_parser(commands)
    return root


def test_new_cli_pull_against_old_server_prints_a_clear_error_not_a_traceback(
    legacy_payloads, monkeypatch, capsys
) -> None:
    app = old_server(legacy_payloads)
    monkeypatch.setattr(
        cli, "SessionClient", functools.partial(client.SessionClient, transport=bridge(app))
    )
    args = _parser().parse_args(
        [
            "sessions",
            "pull",
            legacy_payloads[0]["id"],
            "--api-url",
            ORIGIN,
            "--repo",
            "/fixture",
            "--workspace",
            "/fixture-new",
        ]
    )
    assert cli.run_sessions_command(args) == 1
    err = capsys.readouterr().err
    assert err.startswith("error: The Neura server has not been upgraded")
    assert "Traceback" not in err


def test_new_cli_backfill_against_old_server_stops_with_the_reason(monkeypatch, capsys) -> None:
    import argparse

    from neura.sessions import publication

    def captured() -> SimpleNamespace:
        # Git-bound captures: the no-repository dedupe lookup never runs for them.
        return SimpleNamespace(workspace=None, provider="claude")

    class Scan:
        def __init__(self) -> None:
            self.offers = [SimpleNamespace(snapshot=captured()) for _ in range(2)]

        def _next_offer(self):
            return self.offers.pop(0) if self.offers else None

        def _abandon(self, offer) -> None:
            pass

        def _acknowledge(self, offer) -> None:
            pass

        def close(self) -> None:
            pass

    def scan(_self, **_options) -> Scan:
        monkeypatch.setattr(
            publication, "capture_fingerprint", Mock(side_effect=["d" * 64, "e" * 64])
        )
        return Scan()

    monkeypatch.setattr(publication._NativeCapture, "_scan", scan)
    api_client = Mock()
    api_client.upload_snapshot.side_effect = client.SessionClientError("server_upgrade_required")
    with pytest.raises(client.SessionClientError) as caught:
        cli._sync(api_client, argparse.Namespace(sessions_command="backfill"))
    assert caught.value.code == "server_upgrade_required"
    assert api_client.upload_snapshot.call_count == 1  # no point trying the rest
    api_client.find_repository_capture.assert_not_called()
    # A watching daemon keeps running (the server may be upgraded later) and says why.
    monkeypatch.setattr(cli.time, "sleep", Mock(side_effect=KeyboardInterrupt))
    with pytest.raises(KeyboardInterrupt):
        cli._sync(api_client, argparse.Namespace(sessions_command="sync", watch=True, interval=30))
    output = capsys.readouterr()
    assert json.loads(output.out.splitlines()[-1])["failed"] == 1
    assert api_client.upload_snapshot.call_count == 2
    assert "has not been upgraded" in output.err


# ---------------------------------------------------------------------------
# 4. Old CLI -> old server (baseline) and identity stability
# ---------------------------------------------------------------------------


def test_old_cli_against_old_server_baseline(legacy_payloads) -> None:
    http = TestClient(old_server(legacy_payloads))
    listing = http.get(BASE)
    assert WIRE_HEADER not in listing.headers
    for item in listing.json()["sessions"]:
        assert v1.SessionRecord.model_validate(item).model_dump(mode="json") == item


def test_legacy_records_dump_identically_under_both_model_versions(server) -> None:
    """Records without the new fields are byte-identical on both wires, so their
    stored snapshot identities and the old CLI's integrity checks are unchanged."""
    record = server.records.legacy
    assert v1.SessionRecord.model_validate_json(record.model_dump_json()).model_dump_json() == (
        record.model_dump_json()
    )
    value = snapshot()
    old = v1.SessionSnapshot.model_validate(value.model_dump(mode="json"))
    assert old.model_dump(mode="json") == value.model_dump(mode="json")


# ---------------------------------------------------------------------------
# MCP: the same negotiation from request headers
# ---------------------------------------------------------------------------


@pytest.fixture
def mcp_surface(monkeypatch, server):
    from neura.workbench import workbench_mcp

    service = SimpleNamespace(
        list_sessions=AsyncMock(
            return_value={"sessions": [server.records.legacy], "next_cursor": None}
        ),
        get_session=AsyncMock(return_value=server.records.no_repo),
        pull=AsyncMock(return_value={"synthetic": "pull"}),
        prepare=AsyncMock(return_value={"synthetic": "prepare"}),
        upload=AsyncMock(return_value=server.records.no_repo),
    )
    monkeypatch.setattr(
        workbench_mcp, "_app_ctx", lambda: SimpleNamespace(employee_sessions_service=service)
    )
    return workbench_mcp._build_mcp(), service


def _scope(headers: list[tuple[bytes, bytes]]) -> Iterator[None]:
    return current_scope_var.set(
        {
            "type": "http",
            "headers": headers,
            SCOPE_KEY_AUTH: {"kind": "user", "user_id": RECIPIENT, "email": "e@abhirupghosh.com"},
        }
    )


@pytest.mark.parametrize(
    "headers,wire", [([], LEGACY_WIRE), ([(b"neura-session-wire", b"2")], CURRENT_WIRE)]
)
async def test_mcp_tools_negotiate_from_request_headers(mcp_surface, headers, wire) -> None:
    mcp, service = mcp_surface
    token = _scope(headers)
    try:
        listed = await mcp._tool_manager.get_tool("list_native_sessions").fn()
        assert service.list_sessions.call_args.kwargs["wire"] == wire
        assert ("labels" in listed["sessions"][0]) is (wire == CURRENT_WIRE)
        shown = await mcp._tool_manager.get_tool("get_native_session").fn(session_id="x")
        assert service.get_session.call_args.kwargs["wire"] == wire
        published = await mcp._tool_manager.get_tool("publish_native_snapshot").fn(snapshot={})
        assert "wire" not in service.upload.call_args.kwargs
    finally:
        current_scope_var.reset(token)
    if wire == LEGACY_WIRE:
        # The guard refuses rather than handing an old client a workspace record.
        for result in (shown, published):
            assert result["error"]["code"] == "client_upgrade_required"
            assert "workspace" not in json.dumps(result)
    else:
        assert shown["metadata"]["workspace"]["kind"] == "none"
        assert shown["labels"][0].startswith("NO REPOSITORY STATE:")


async def test_mcp_service_codes_reach_legacy_clients(mcp_surface) -> None:
    mcp, service = mcp_surface
    service.pull.side_effect = SessionServiceError("client_upgrade_required")
    token = _scope([])
    try:
        result = await mcp._tool_manager.get_tool("pull_native_session").fn(session_id="x")
    finally:
        current_scope_var.reset(token)
    assert result["error"]["code"] == "client_upgrade_required"
    assert "upgrade the Neura CLI" in result["error"]["message"]


def test_installer_probe_still_sees_405_on_the_upload_route(server) -> None:
    """code-telemetry#17's installer GETs /v2/uploads without a token and needs 405."""

    async def anonymous(request: Request) -> str:
        raise HTTPException(401, "Bearer token required.")

    server.app.dependency_overrides[api_auth_dependency] = anonymous
    assert server.http.get(f"{BASE}/v2/uploads").status_code == 405


# ---------------------------------------------------------------------------
# Child-shaped rows (review F2): a client without the child-session capability
# ---------------------------------------------------------------------------
#
# A CLI built after wire 2 but before child sessions sends ``Neura-Session-Wire: 2``
# and no ``Neura-Session-Features``. It cannot parse ``parent_session`` and refuses an
# interrupted Codex rollout or carried Claude Workflow sidecars after an audited pull,
# so the server never offers those rows to it.


@pytest.fixture
def child_rows(server: SimpleNamespace) -> SimpleNamespace:
    from neura.sessions.models import ParentSession, interrupted_tool_calls_gap

    parent = ParentSession(
        session_id="44444444-4444-4444-8444-444444444444",
        kind="spawned_subagent",
        role="Newton the 2nd",
        depth=1,
    )
    repo = server.repo
    workflow = repo.add_object(snapshot(), 10)
    repo.rows[workflow.id] = (
        workflow,
        ObjectState(
            uuid4(),
            OWNER,
            b"wrapped",
            (
                {"path": f"projects/-synthetic-sample/{SID}.jsonl"},
                {"path": f"projects/-synthetic-sample/{SID}/workflows/wf_a1b2c3.json"},
            ),
        ),
    )
    return SimpleNamespace(
        child=repo.add_inline(codex_snapshot(parent_session=parent), 11),
        interrupted=repo.add_inline(codex_snapshot(gaps=(interrupted_tool_calls_gap(2),)), 12),
        workflow=workflow,
    )


WIRE2_ONLY = {WIRE_HEADER: "2"}
CAPABLE = {WIRE_HEADER: "2", FEATURES_HEADER: CHILD_SESSIONS_FEATURE}


def test_capability_header_parsing() -> None:
    assert child_capable([CHILD_SESSIONS_FEATURE])
    assert child_capable([f"other-1, {CHILD_SESSIONS_FEATURE}"])
    assert child_capable(["other-1", CHILD_SESSIONS_FEATURE])
    assert not child_capable([])
    assert not child_capable(["child-sessions-2"])
    assert not child_capable([CHILD_SESSIONS_FEATURE.upper()])
    assert not scope_child_capable(None)
    assert not scope_child_capable({"headers": [(b"neura-session-wire", b"2")]})
    assert scope_child_capable({"headers": [(b"Neura-Session-Features", b"child-sessions-1")]})


def test_a_client_without_the_capability_never_lists_child_shaped_rows(server, child_rows) -> None:
    shaped = {str(record.id) for record in vars(child_rows).values()}
    listed = server.http.get(BASE, params={"limit": 50}, headers=WIRE2_ONLY)
    assert listed.status_code == 200
    ids = {item["id"] for item in listed.json()["sessions"]}
    assert ids and not ids & shaped
    capable = server.http.get(BASE, params={"limit": 50}, headers=CAPABLE)
    assert shaped <= {item["id"] for item in capable.json()["sessions"]}


@pytest.mark.parametrize("name", ["child", "interrupted", "workflow"])
@pytest.mark.parametrize("route", ["show", "pull", "prepare", "v2pull"])
def test_a_client_without_the_capability_gets_upgrade_required_and_no_audit(
    server, child_rows, name, route
) -> None:
    record = getattr(child_rows, name)
    if route == "v2pull" and name != "workflow":
        pytest.skip("the object route serves object rows only")
    path = {
        "show": f"{BASE}/{record.id}",
        "pull": f"{BASE}/{record.id}/pull",
        "prepare": f"{BASE}/{record.id}/prepare",
        "v2pull": f"{BASE}/v2/{record.id}/pull",
    }[route]
    send = server.http.get if route == "show" else server.http.post
    response = send(path, headers=WIRE2_ONLY)
    assert response.status_code == 409, response.text
    # An object row through the inline pull route keeps its own, earlier refusal.
    expected = (
        "transport_upgrade_required"
        if (name, route) == ("workflow", "pull")
        else "client_upgrade_required"
    )
    assert response.json()["detail"]["code"] == expected
    assert "parent_session" not in response.text and "Newton" not in response.text
    assert server.repo.audit == []


def test_the_current_cli_says_it_is_capable_and_sees_child_shaped_rows(server, child_rows) -> None:
    seen: list[httpx.Request] = []
    with new_client(server.app, seen) as connection:
        for record in vars(child_rows).values():
            assert connection.show_session(str(record.id)).id == record.id
    assert seen and all(
        request.headers[FEATURES_HEADER] == CHILD_SESSIONS_FEATURE for request in seen
    )


def test_every_answer_names_the_servers_admission_identity(server) -> None:
    from neura.sessions.wire import ADMISSION_HEADER, admission_identity, parse_admission

    identity = admission_identity()
    assert parse_admission(identity) == identity
    for response in (
        server.http.get(BASE, headers=CAPABLE),
        server.http.get(f"{BASE}/{uuid4()}", headers=CAPABLE),  # an error answer too
    ):
        assert response.headers[ADMISSION_HEADER] == identity
    with new_client(server.app) as connection:
        connection.list_sessions(limit=1)
        assert connection.server_admission == identity
    for value in (None, "", identity.upper(), identity + "0", identity[:-1]):
        assert parse_admission(value) is None


# ---------------------------------------------------------------------------
# Review F6: pull/continue of a Codex session pulls its sub-agent threads
# ---------------------------------------------------------------------------


def _codex_record(external: str, parent: str | None, owner: str = OWNER) -> SessionRecord:
    from neura.sessions.models import ParentSession

    link = (
        ParentSession(session_id=parent, kind="spawned_subagent", role="Newton", depth=1)
        if parent
        else None
    )
    value = codex_snapshot(parent_session=link).model_copy(update={"external_session_id": external})
    return record_of(value, 1).model_copy(update={"owner_user_id": owner})


class _Family:
    """A client double serving one Codex session family (metadata only)."""

    def __init__(self, records: list[SessionRecord], listed: dict[str, list[SessionRecord]]):
        self.records = {str(record.id): record for record in records}
        self.listed = listed
        self.pulled: list[str] = []

    def session_children(self, session_id: str):
        if session_id == str(UUID(int=0)):
            raise client.SessionClientError("retryable_request")
        return {
            "parent": None,
            "children": [
                {"session_id": str(record.id), "carried": False}
                for record in self.listed.get(session_id, [])
            ]
            + [{"id": "carried", "carried": True}, "junk"],
        }

    def show_session(self, session_id: str) -> SessionRecord:
        return self.records[session_id]

    def pull_snapshot(self, record: SessionRecord) -> str:
        self.pulled.append(record.metadata.external_session_id)
        return f"pulled:{record.metadata.external_session_id}"


def test_continue_pulls_the_sub_agent_family_breadth_first() -> None:
    parent = _codex_record("aaaaaaaa-0000-4000-8000-000000000001", None)
    child = _codex_record(
        "aaaaaaaa-0000-4000-8000-000000000002", parent.metadata.external_session_id
    )
    grandchild = _codex_record(
        "aaaaaaaa-0000-4000-8000-000000000003", child.metadata.external_session_id
    )
    other_owner = _codex_record(
        "aaaaaaaa-0000-4000-8000-000000000004",
        parent.metadata.external_session_id,
        owner=RECIPIENT,
    )
    wrong_parent = _codex_record(
        "aaaaaaaa-0000-4000-8000-000000000005", child.metadata.external_session_id
    )
    family = _Family(
        [parent, child, grandchild, other_owner, wrong_parent],
        {
            str(parent.id): [child, other_owner, wrong_parent],
            str(child.id): [grandchild],
        },
    )
    found = cli._discover_subagents(family, parent)
    assert [record.id for record in found] == [child.id, grandchild.id]
    assert family.pulled == []  # discovery is metadata only
    assert cli._pull_subagents(family, found) == (
        [
            f"pulled:{child.metadata.external_session_id}",
            f"pulled:{grandchild.metadata.external_session_id}",
        ],
        0,
    )


def test_sub_agents_are_bounded_and_never_cost_the_session(monkeypatch) -> None:
    parent = _codex_record("aaaaaaaa-0000-4000-8000-000000000001", None)
    children = [
        _codex_record(f"bbbbbbbb-0000-4000-8000-{index:012d}", parent.metadata.external_session_id)
        for index in range(5)
    ]
    family = _Family([parent, *children], {str(parent.id): children})
    monkeypatch.setattr(cli, "MAX_PULLED_SUBAGENTS", 3)
    assert len(cli._discover_subagents(family, parent)) == 3
    broken = parent.model_copy(update={"id": UUID(int=0)})
    assert cli._discover_subagents(family, broken) == []  # the children request failed
    claude = record_of(snapshot(), 1)
    assert cli._discover_subagents(family, claude) == []


@pytest.mark.parametrize(
    "path",
    [
        f"projects/-synthetic-sample/{SID}/workflows/wf_abc123.json",
        f"projects/-synthetic-sample/{SID}/subagents/workflows/wf_abc123/journal.jsonl",
    ],
)
def test_inline_uploads_never_carry_workflow_sidecars(server, path: str, monkeypatch) -> None:
    """Round 2: an inline row keeps no plaintext artifact manifest, so the capability
    gate could not withhold its Workflow sidecars from older clients; the v1 upload
    (REST and MCP publish both call service.upload) refuses them instead. Workflow
    children travel only by object upload."""
    from neura.sessions.security import SnapshotError

    base = snapshot()
    data = b'{"runId": "wf_abc123", "status": "done"}\n'
    extra = NativeArtifact(
        path=path,
        data_base64=base64.b64encode(data).decode("ascii"),
        sha256=hashlib.sha256(data).hexdigest(),
    )
    value = base.model_copy(update={"artifacts": (*base.artifacts, extra)})
    service = server.app.state.ctx.employee_sessions_service
    before = len(server.repo.rows)
    if "/subagents/" in path:
        # Admission of the journal's own records is tested elsewhere: here only the
        # inline-transport rule decides.
        monkeypatch.setattr(service, "_validate", lambda snapshot: snapshot)
    with pytest.raises(SnapshotError) as caught:
        service._prepare_upload(OWNER, value)  # the body of service.upload
    assert caught.value.code == "unsafe_path"
    assert len(server.repo.rows) == before


def test_the_admission_identity_covers_every_module_of_the_package(tmp_path) -> None:
    """Round 2: any change to any session module (service, envelope, ...) is a new
    identity; only an identical package keeps it."""
    from pathlib import Path

    from neura.sessions import wire

    package = Path(wire.__file__).parent
    for module in package.glob("*.py"):
        (tmp_path / module.name).write_bytes(module.read_bytes())
    same = wire.package_identity(tmp_path)
    assert same == wire.admission_identity() == wire.package_identity(package)
    for name in ("service.py", "envelope.py", "models.py"):
        original = (tmp_path / name).read_bytes()
        (tmp_path / name).write_bytes(original + b"\n")
        assert wire.package_identity(tmp_path) != same
        (tmp_path / name).write_bytes(original)
    (tmp_path / "added.py").write_bytes(b"")
    assert wire.package_identity(tmp_path) != same


class _Pulls:
    """Sub-agent pulls: per-child outcomes, sizes and the shared throttle budget."""

    def __init__(self, outcomes: dict[str, Any]):
        self.outcomes = outcomes
        self.budgets = 0
        self.closed: list[str] = []

    def shared_throttle(self):
        import contextlib

        self.budgets += 1
        return contextlib.nullcontext()

    def pull_snapshot(self, record: SessionRecord) -> Any:
        outcome = self.outcomes[record.metadata.external_session_id]
        if isinstance(outcome, BaseException):
            raise outcome
        external = record.metadata.external_session_id
        return SimpleNamespace(
            manifest=SimpleNamespace(artifacts=[SimpleNamespace(size_bytes=outcome)]),
            close=lambda: self.closed.append(external),
            name=external,
        )


def test_one_failing_sub_agent_never_aborts_the_continue(monkeypatch) -> None:
    """Round 2: any failure of one pull (a full disk, a server error) leaves that
    thread out; all pulls share one throttle budget; their bytes are bounded."""
    import errno

    parent = _codex_record("aaaaaaaa-0000-4000-8000-000000000001", None)
    ids = [f"cccccccc-0000-4000-8000-{index:012d}" for index in range(5)]
    records = [_codex_record(i, parent.metadata.external_session_id) for i in ids]
    pulls = _Pulls(
        {
            ids[0]: 10,
            ids[1]: OSError(errno.ENOSPC, "No space left on device"),
            ids[2]: client.SessionClientError("retryable_request"),
            ids[3]: 10,
            ids[4]: 10,
        }
    )
    pulled, left_out = cli._pull_subagents(pulls, records)
    assert [item.name for item in pulled] == [ids[0], ids[3], ids[4]]
    assert left_out == 2 and pulls.budgets == 1
    # The byte bound: the thread that would cross it and every later one are left out.
    monkeypatch.setattr(cli, "MAX_SUBAGENT_BYTES", 15)
    pulls = _Pulls({i: 10 for i in ids})
    pulled, left_out = cli._pull_subagents(pulls, records)
    assert [item.name for item in pulled] == [ids[0]]
    assert left_out == 4 and pulls.closed == [ids[1]]
    # KeyboardInterrupt still stops the walk, and what was pulled is closed.
    pulls = _Pulls({ids[0]: 10, ids[1]: KeyboardInterrupt()})
    with pytest.raises(KeyboardInterrupt):
        cli._pull_subagents(pulls, records[:2])
    assert pulls.closed == [ids[0]]


def test_only_continue_restores_sub_agents_and_the_default_is_one_constant() -> None:
    parser = argparse.ArgumentParser()
    commands = parser.add_subparsers(dest="group")
    cli.register_sessions_parser(commands)
    args = parser.parse_args(["sessions", "continue", SID])
    assert args.with_subagents is cli.CONTINUE_RESTORES_SUBAGENTS is True
    assert (
        parser.parse_args(["sessions", "continue", SID, "--no-with-subagents"]).with_subagents
        is False
    )
    pull = parser.parse_args(["sessions", "pull", SID])
    assert not hasattr(pull, "with_subagents")
    with pytest.raises(SystemExit):
        parser.parse_args(["sessions", "pull", SID, "--with-subagents"])
