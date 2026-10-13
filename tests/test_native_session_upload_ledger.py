"""Persistent upload ledger and batch existence check for native-session publication.

Before the ledger, every backfill run and every restart of ``sessions sync --watch``
sent ``POST /v2/uploads`` for every native session on disk just to hear ``exists``.
Synthetic stores and in-memory server only: no provider processes, network or
production reads; every ledger lives under ``tmp_path``.
"""

from __future__ import annotations

import asyncio
import json
import stat
from collections import Counter
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import httpx
import pytest
from cryptography.fernet import Fernet
from fastapi import FastAPI, Request
from fastapi.testclient import TestClient

from neura.server import api_auth
from neura.server import api_employee_sessions as api
from neura.server.mcp_auth import SCOPE_KEY_AUTH, current_scope_var
from neura.sessions import capture, cli, ledger
from neura.sessions import client as client_module
from neura.sessions.ledger import UploadLedger, ledger_identity, open_upload_ledger
from neura.sessions.publication import NativePublisher, ServerUpgradeRequiredNotice
from neura.sessions.security import SnapshotError, validate_manifest
from neura.sessions.service import EmployeeSessionService, SessionServiceError
from neura.sessions.wire import (
    ADMISSION_HEADER,
    CURRENT_WIRE,
    WIRE_HEADER,
    admission_identity,
)
from tests._session_capture_helpers import Store, claude, skip_provider_preflight
from tests._session_capture_helpers import store as capture_store
from tests.test_native_session_object_transport import FakeRepo, FakeStore

store = capture_store
TOKEN = "personal-fixture-token"
API = client_module.DEFAULT_API_URL
OWNER = "Owner_AbC0123456789"
# This build's admission identity (neura.sessions.wire.ADMISSION_HEADER): the API
# bridge and the in-process finalize worker run the same code.
SERVER = admission_identity()
OTHER_OWNER = "Recipient_ZyX987654"


def fp(index: int) -> str:
    return f"{index:064x}"


def sid(index: int) -> str:
    return f"44444444-4444-4444-8444-{index:012d}"


@pytest.fixture
def ledger_home(tmp_path: Path) -> Path:
    home = tmp_path / "ledger-home"
    home.mkdir()
    return home


def open_ledger(home: Path, *, api: str = API, token: str = TOKEN, seed: bool = True):
    return UploadLedger(api_url=api, identity=ledger_identity(token), home=home, seed=seed)


def ledger_file(home: Path) -> Path:
    return home / ".neura" / "native-uploads" / "ledger.json"


# ---------------------------------------------------------------------------
# Ledger file: round trip, restart, corruption, permissions, scoping, bounds
# ---------------------------------------------------------------------------


def test_round_trip_survives_restart_and_is_private(ledger_home: Path) -> None:
    first = open_ledger(ledger_home)
    for index in range(3):
        first.record(fp(index), provider="claude", external_session_id=sid(index))
    first.set_owner(OWNER)
    assert not ledger_file(ledger_home).exists()  # debounced: nothing written yet
    assert first.flush()
    restarted = open_ledger(ledger_home)
    assert restarted.fingerprints() == {fp(0), fp(1), fp(2)}
    assert restarted.owner_user_id == OWNER
    directory = ledger_file(ledger_home).parent
    assert stat.S_IMODE(directory.stat().st_mode) == 0o700
    assert stat.S_IMODE(ledger_file(ledger_home).stat().st_mode) == 0o600
    text = ledger_file(ledger_home).read_text()
    # Never the token itself; the scope identity is a one-way digest of it.
    assert TOKEN not in text and ledger_identity(TOKEN) in text
    assert ledger_identity(TOKEN) != ledger_identity(TOKEN + "x")


def test_writes_are_debounced_by_count_and_time(ledger_home: Path, monkeypatch) -> None:
    now = [100.0]
    instance = UploadLedger(
        api_url=API, identity=ledger_identity(TOKEN), home=ledger_home, monotonic=lambda: now[0]
    )
    for index in range(ledger.FLUSH_EVERY_ENTRIES - 1):
        instance.record(fp(index), provider="codex", external_session_id=sid(index))
    assert not ledger_file(ledger_home).exists()
    instance.record(fp(999), provider="codex", external_session_id=sid(999))
    assert len(open_ledger(ledger_home)) == ledger.FLUSH_EVERY_ENTRIES
    instance.record(fp(1000), provider="codex", external_session_id=sid(1000))
    assert len(open_ledger(ledger_home)) == ledger.FLUSH_EVERY_ENTRIES
    now[0] += ledger.FLUSH_EVERY_SECONDS
    instance.record(fp(1001), provider="codex", external_session_id=sid(1001))
    assert len(open_ledger(ledger_home)) == ledger.FLUSH_EVERY_ENTRIES + 2


@pytest.mark.parametrize(
    "content",
    [b"", b"{not json", b"[]", b'{"format":"other","version":1,"scopes":[]}', b"\xff\xfe"],
)
def test_corrupt_file_starts_empty_and_is_replaced(ledger_home: Path, content: bytes) -> None:
    open_ledger(ledger_home)  # creates the private directory
    path = ledger_file(ledger_home)
    path.write_bytes(content)
    path.chmod(0o600)
    instance = open_ledger(ledger_home)
    assert instance.fingerprints() == frozenset()
    instance.record(fp(1), provider="grok", external_session_id=sid(1))
    assert instance.flush()
    assert open_ledger(ledger_home).fingerprints() == {fp(1)}


def test_malformed_entries_are_dropped_and_the_rest_kept(ledger_home: Path) -> None:
    instance = open_ledger(ledger_home)
    instance.record(fp(1), provider="claude", external_session_id=sid(1))
    instance.flush()
    document = json.loads(ledger_file(ledger_home).read_text())
    entries = document["scopes"][0]["entries"]
    good = entries[0]
    entries.extend(
        [
            {**good, "fingerprint": "A" * 64},
            {**good, "fingerprint": fp(2), "provider": "other"},
            {**good, "fingerprint": fp(3), "session": "../x"},
            {**good, "fingerprint": fp(4), "at": "now"},
            {**good, "fingerprint": fp(5), "extra": True},
            "not an entry",
        ]
    )
    ledger_file(ledger_home).write_text(json.dumps(document))
    assert open_ledger(ledger_home).fingerprints() == {fp(1)}


def test_oversized_file_is_ignored(ledger_home: Path, monkeypatch) -> None:
    instance = open_ledger(ledger_home)
    for index in range(10):
        instance.record(fp(index), provider="claude", external_session_id=sid(index))
    instance.flush()
    monkeypatch.setattr(ledger, "MAX_LEDGER_BYTES", 64)
    assert open_ledger(ledger_home).fingerprints() == frozenset()


def test_group_or_world_accessible_file_is_not_trusted(ledger_home: Path) -> None:
    instance = open_ledger(ledger_home)
    instance.record(fp(1), provider="claude", external_session_id=sid(1))
    instance.flush()
    ledger_file(ledger_home).chmod(0o644)
    reopened = open_ledger(ledger_home)
    assert reopened.fingerprints() == frozenset()
    reopened.record(fp(2), provider="claude", external_session_id=sid(2))
    reopened.flush()
    # Replaced with a private file holding only what this process confirmed.
    assert stat.S_IMODE(ledger_file(ledger_home).stat().st_mode) == 0o600
    assert open_ledger(ledger_home).fingerprints() == {fp(2)}


def test_public_directory_refuses_the_ledger(ledger_home: Path) -> None:
    open_ledger(ledger_home)
    ledger_file(ledger_home).parent.chmod(0o755)
    assert open_upload_ledger(api_url=API, token=TOKEN, home=ledger_home) is None
    ledger_file(ledger_home).parent.chmod(0o700)
    assert open_upload_ledger(api_url=API, token=TOKEN, home=ledger_home) is not None
    (ledger_home / ".neura").chmod(0o777)
    assert open_upload_ledger(api_url=API, token=TOKEN, home=ledger_home) is None


@pytest.mark.parametrize("link", [".neura", ".neura/native-uploads"])
def test_symlinked_directory_refuses_the_ledger(ledger_home: Path, tmp_path: Path, link) -> None:
    elsewhere = tmp_path / "elsewhere"
    (elsewhere / "native-uploads").mkdir(parents=True, mode=0o700)
    elsewhere.chmod(0o700)
    if link == ".neura":
        (ledger_home / ".neura").symlink_to(elsewhere)
    else:
        (ledger_home / ".neura").mkdir(mode=0o700)
        (ledger_home / link).symlink_to(elsewhere / "native-uploads")
    assert open_upload_ledger(api_url=API, token=TOKEN, home=ledger_home) is None
    assert not (elsewhere / "native-uploads" / "ledger.json").exists()


def test_symlinked_file_is_never_followed(ledger_home: Path, tmp_path: Path) -> None:
    open_ledger(ledger_home)
    target = tmp_path / "victim.json"
    target.write_text("do not touch")
    ledger_file(ledger_home).symlink_to(target)
    instance = open_ledger(ledger_home)
    assert instance.fingerprints() == frozenset()
    instance.record(fp(7), provider="claude", external_session_id=sid(7))
    assert instance.flush()
    assert target.read_text() == "do not touch"
    assert not ledger_file(ledger_home).is_symlink()
    assert open_ledger(ledger_home).fingerprints() == {fp(7)}


def test_missing_home_means_no_ledger(tmp_path: Path) -> None:
    assert open_upload_ledger(api_url=API, token=TOKEN, home=tmp_path / "missing") is None


def test_entries_are_scoped_by_api_origin_and_token(ledger_home: Path) -> None:
    production = open_ledger(ledger_home)
    production.record(fp(1), provider="claude", external_session_id=sid(1))
    production.set_owner(OWNER)
    production.flush()
    preview = open_ledger(ledger_home, api="https://preview.neura.example")
    assert preview.fingerprints() == frozenset() and preview.owner_user_id is None
    preview.record(fp(2), provider="claude", external_session_id=sid(2))
    preview.flush()
    other_account = open_ledger(ledger_home, token="another-personal-token")
    assert other_account.fingerprints() == frozenset() and other_account.owner_user_id is None
    assert open_ledger(ledger_home).fingerprints() == {fp(1)}
    assert open_ledger(ledger_home, api="https://preview.neura.example").fingerprints() == {fp(2)}


def test_size_bounds_keep_the_newest(ledger_home: Path, monkeypatch) -> None:
    clock = [1_000.0]
    instance = UploadLedger(
        api_url=API, identity=ledger_identity(TOKEN), home=ledger_home, clock=lambda: clock[0]
    )
    # One active session goes through many captures: only its newest few can match.
    for index in range(ledger.MAX_ENTRIES_PER_SESSION + 3):
        clock[0] += 1
        instance.record(fp(index), provider="claude", external_session_id=sid(1))
    instance.flush()
    newest = {fp(index) for index in range(3, ledger.MAX_ENTRIES_PER_SESSION + 3)}
    assert open_ledger(ledger_home).fingerprints() == newest
    # Whole-file cap: the oldest entries across sessions go first.
    monkeypatch.setattr(ledger, "MAX_ENTRIES", 5)
    for index in range(100, 108):
        clock[0] += 1
        instance.record(fp(index), provider="codex", external_session_id=sid(index))
    instance.flush()
    assert open_ledger(ledger_home).fingerprints() == {fp(index) for index in range(103, 108)}
    # Scope cap: the least recently written scopes are dropped.
    monkeypatch.setattr(ledger, "MAX_SCOPES", 2)
    for name in ("a", "b"):
        clock[0] += 1
        other = UploadLedger(
            api_url=f"https://{name}.example",
            identity=ledger_identity(TOKEN),
            home=ledger_home,
            clock=lambda: clock[0],
        )
        other.record(fp(200), provider="grok", external_session_id=sid(200))
        other.flush()
    assert open_ledger(ledger_home).fingerprints() == frozenset()
    assert open_ledger(ledger_home, api="https://b.example").fingerprints() == {fp(200)}


def test_two_writers_merge_instead_of_overwriting(ledger_home: Path) -> None:
    watcher, backfill = open_ledger(ledger_home), open_ledger(ledger_home)
    watcher.record(fp(1), provider="claude", external_session_id=sid(1))
    backfill.record(fp(2), provider="codex", external_session_id=sid(2))
    assert watcher.flush() and backfill.flush()
    assert open_ledger(ledger_home).fingerprints() == {fp(1), fp(2)}


def test_rescan_forgets_this_scope_and_keeps_only_what_it_reconfirms(ledger_home: Path) -> None:
    instance = open_ledger(ledger_home)
    instance.record(fp(1), provider="claude", external_session_id=sid(1))
    instance.set_owner(OWNER)
    instance.flush()
    other_server = open_ledger(ledger_home, api="https://preview.neura.example")
    other_server.record(fp(9), provider="claude", external_session_id=sid(9))
    other_server.flush()
    rescan = open_ledger(ledger_home, seed=False)
    assert rescan.fingerprints() == frozenset() and rescan.owner_user_id == OWNER
    # Cleared on disk at open, so a rescan that stops here leaves no unchecked claim.
    assert open_ledger(ledger_home).fingerprints() == frozenset()
    rescan.record(fp(2), provider="claude", external_session_id=sid(2))
    rescan.flush()
    assert open_ledger(ledger_home).fingerprints() == {fp(2)}
    assert open_ledger(ledger_home).owner_user_id == OWNER
    # Other scopes are untouched.
    assert open_ledger(ledger_home, api="https://preview.neura.example").fingerprints() == {fp(9)}


def test_invalid_input_is_never_recorded(ledger_home: Path) -> None:
    instance = open_ledger(ledger_home)
    instance.record("not-a-fingerprint", provider="claude", external_session_id=sid(1))
    instance.record(fp(1), provider="claude", external_session_id="bad id")
    instance.record(fp(2), provider="claude", external_session_id=sid(2), snapshot_id="x")
    instance.set_owner("not an owner id!")
    assert instance.fingerprints() == frozenset() and instance.owner_user_id is None


def test_a_failed_write_never_raises_and_is_retried(ledger_home: Path, monkeypatch) -> None:
    instance = open_ledger(ledger_home)
    instance.record(fp(1), provider="claude", external_session_id=sid(1))
    original = ledger._write
    monkeypatch.setattr(ledger, "_write", Mock(side_effect=OSError(28, "No space left")))
    assert instance.flush() is False
    monkeypatch.setattr(ledger, "_write", original)
    assert instance.flush() is False  # backing off: no I/O until the retry time
    assert instance.flush(force=True) is True
    assert open_ledger(ledger_home).fingerprints() == {fp(1)}


# ---------------------------------------------------------------------------
# Server: owner-scoped batch existence check
# ---------------------------------------------------------------------------


class LedgerRepo(FakeRepo):
    def __init__(self) -> None:
        super().__init__()
        self.existence_queries: list[tuple[str, list[str]]] = []

    async def existing_snapshot_ids(self, owner, snapshot_ids):
        wanted = list(snapshot_ids)
        self.existence_queries.append((owner, wanted))
        return {
            record.snapshot_id
            for record, _ in self.records.values()
            if record.owner_user_id == owner and record.snapshot_id in wanted
        }


def make_service() -> EmployeeSessionService:
    users = AsyncMock()
    users.get_by_id.side_effect = lambda user_id: SimpleNamespace(
        id=user_id, is_active=True, role="member", agent_slot=None, deleted_at=None
    )
    return EmployeeSessionService(
        LedgerRepo(),  # type: ignore[arg-type]
        users,
        Fernet.generate_key().decode("ascii"),
        object_store=FakeStore(),  # type: ignore[arg-type]
    )


@pytest.fixture
def service() -> EmployeeSessionService:
    return make_service()


def as_actor(actor: str):
    return current_scope_var.set({SCOPE_KEY_AUTH: {"kind": "user", "user_id": actor}})


def run_as(actor: str, coro):
    token = as_actor(actor)
    try:
        return asyncio.run(coro)
    finally:
        current_scope_var.reset(token)


class Bridge:
    """MockTransport speaking the v2 REST shape (wire-stamped) to the real service,
    counting calls per route. ``exists_route=False`` is a server that predates it.
    ``admission``: the admission identity stamped on every API answer (None: a server
    built before admission identities)."""

    def __init__(
        self,
        service: EmployeeSessionService,
        actor: str,
        *,
        exists_route=True,
        admission: str | None = SERVER,
    ):
        self.service = service
        self.actor = actor
        self.exists_route = exists_route
        self.admission = admission
        self.calls: Counter[str] = Counter()

    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self._stamped)

    def _stamped(self, request: httpx.Request) -> httpx.Response:
        response = self.handler(request)
        if (
            self.admission is not None
            and request.url.host != "objects.example.test"
            and WIRE_HEADER in response.headers
        ):
            response.headers[ADMISSION_HEADER] = self.admission
        return response

    def _json(self, coro) -> httpx.Response:
        from fastapi.encoders import jsonable_encoder

        try:
            value = run_as(self.actor, coro)
        except (SessionServiceError, SnapshotError) as exc:
            status = getattr(exc, "status_code", 422)
            return httpx.Response(
                status,
                json={"detail": {"code": exc.code, "message": exc.message}},
                headers={WIRE_HEADER: str(CURRENT_WIRE)},
            )
        return httpx.Response(
            200, json=jsonable_encoder(value), headers={WIRE_HEADER: str(CURRENT_WIRE)}
        )

    def handler(self, request: httpx.Request) -> httpx.Response:
        store: FakeStore = self.service.object_store  # type: ignore[assignment]
        path = request.url.path
        if request.url.host == "objects.example.test":
            key = path.split("/", 2)[2]
            if request.method == "PUT":
                store.objects[key] = request.read()
                return httpx.Response(200)
            return httpx.Response(200, content=store.objects[key])
        assert request.headers[WIRE_HEADER] == str(CURRENT_WIRE)
        parts = path.removeprefix("/api/employee/sessions/").split("/")
        service = self.service
        if parts == ["v2", "uploads", "exists"]:
            self.calls["exists"] += 1
            if not self.exists_route:
                return httpx.Response(404, json={"detail": "Not Found"})  # unstamped
            return self._json(service.existing_snapshots(self.actor, json.loads(request.content)))
        if parts == ["v2", "uploads"]:
            self.calls["begin"] += 1
            return self._json(service.begin_upload(self.actor, json.loads(request.content)))
        if parts[-1] == "presign":
            self.calls["presign"] += 1
            return self._json(service.presign_artifact_upload(self.actor, parts[2], int(parts[4])))
        if parts[-1] == "complete":
            self.calls["complete"] += 1
            return self._json(service.complete_artifact(self.actor, parts[2], int(parts[4])))
        if parts[-1] == "finalize":
            self.calls["finalize"] += 1
            if request.method == "GET":
                return self._json(service.finalize_status(self.actor, parts[2]))
            return self._json(service.request_finalize(self.actor, parts[2]))
        raise AssertionError(path)


@pytest.fixture(autouse=True)
def token_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("NEURA_API_TOKEN", TOKEN)
    import neura.sessions.providers as providers

    # Synthetic fixtures are not real provider versions; keep the foundation checks.
    monkeypatch.setattr(providers, "validate_provider_files", lambda m, f: validate_manifest(m, f))
    skip_provider_preflight(monkeypatch)


def test_existence_is_owner_scoped_and_never_reveals_other_owners(service, tmp_path: Path) -> None:
    repo: LedgerRepo = service.repo  # type: ignore[assignment]
    from tests.test_native_session_object_transport import big_files, spool

    bridge = Bridge(service, OWNER)
    with (
        spool(tmp_path, big_files()) as spooled,
        client_module.SessionClient(transport=bridge.transport()) as api,
    ):
        record = api.upload_snapshot(spooled)
    unknown = fp(12345)
    asked = {"snapshot_ids": [unknown, record.snapshot_id]}
    assert run_as(OWNER, service.existing_snapshots(OWNER, asked)) == {
        "owner_user_id": OWNER,
        "existing": [record.snapshot_id],
    }
    # Another employee asking about the owner's ID learns nothing.
    assert run_as(OTHER_OWNER, service.existing_snapshots(OTHER_OWNER, asked)) == {
        "owner_user_id": OTHER_OWNER,
        "existing": [],
    }
    # One query per call, always bound to the authenticated caller.
    assert [owner for owner, _ in repo.existence_queries] == [OWNER, OTHER_OWNER]
    # The empty check only learns the caller's own ID, without a query.
    assert run_as(OWNER, service.existing_snapshots(OWNER, {"snapshot_ids": []})) == {
        "owner_user_id": OWNER,
        "existing": [],
    }
    assert len(repo.existence_queries) == 2


@pytest.mark.parametrize(
    "payload",
    [
        {"snapshot_ids": [fp(index) for index in range(501)]},
        {"snapshot_ids": [fp(1), fp(1)]},
        {"snapshot_ids": ["A" * 64]},
        {"snapshot_ids": [fp(1)[:63]]},
        {"snapshot_ids": [1]},
        {"snapshot_ids": fp(1)},
        {"snapshot_ids": [fp(1)], "owner_user_id": OTHER_OWNER},
        {},
        [],
    ],
)
def test_existence_check_bounds_and_shape(service, payload) -> None:
    with pytest.raises(SessionServiceError) as caught:
        run_as(OWNER, service.existing_snapshots(OWNER, payload))
    assert (caught.value.code, caught.value.status_code) == ("invalid_existence_check", 422)


def test_existence_check_at_the_limit_is_accepted(service) -> None:
    ids = [fp(index) for index in range(500)]
    result = run_as(OWNER, service.existing_snapshots(OWNER, {"snapshot_ids": ids}))
    assert result == {"owner_user_id": OWNER, "existing": []}


def test_existence_check_requires_a_verified_employee(service) -> None:
    with pytest.raises(SessionServiceError) as caught:
        asyncio.run(service.existing_snapshots(OWNER, {"snapshot_ids": []}))
    assert caught.value.code == "employee_required"


# ---------------------------------------------------------------------------
# Route: POST /api/employee/sessions/v2/uploads/exists (auth, wire, limits)
# ---------------------------------------------------------------------------

EXISTS = "/api/employee/sessions/v2/uploads/exists"


@pytest.fixture
def route(monkeypatch):
    monkeypatch.setattr(api_auth, "_employee_sessions_rate_limiter", None)
    monkeypatch.setattr(api_auth, "_employee_sessions_route_limiters", {})
    stub = AsyncMock()
    stub.existing_snapshots.return_value = {"owner_user_id": OWNER, "existing": []}
    app = FastAPI()
    app.include_router(api.employee_sessions_router)
    app.state.ctx = SimpleNamespace(employee_sessions_service=stub)

    async def auth(request: Request):
        request.state.user = SimpleNamespace(id=OWNER, is_active=True, auth_user_id=None)
        request.state.identity_link_unverified = False
        return OWNER

    app.dependency_overrides[api_auth.api_auth_dependency] = auth
    shared = {"value": False}
    monkeypatch.setattr(api, "verify_api_token", lambda value: shared["value"])
    return SimpleNamespace(http=TestClient(app), service=stub, shared=shared)


WIRE2 = {WIRE_HEADER: "2"}


def test_route_answers_wire2_clients_and_passes_the_body(route) -> None:
    response = route.http.post(EXISTS, json={"snapshot_ids": [fp(1)]}, headers=WIRE2)
    assert response.status_code == 200
    assert response.json() == {"owner_user_id": OWNER, "existing": []}
    assert response.headers[WIRE_HEADER] == "2"
    assert route.service.existing_snapshots.await_args.args == (
        OWNER,
        {"snapshot_ids": [fp(1)]},
    )


@pytest.mark.parametrize("headers", [{}, {WIRE_HEADER: "1"}, {WIRE_HEADER: "two"}])
def test_route_refuses_wire1_clients(route, headers) -> None:
    response = route.http.post(EXISTS, json={"snapshot_ids": []}, headers=headers)
    assert response.status_code == 409
    assert response.json()["detail"]["code"] == "client_upgrade_required"
    assert response.headers[WIRE_HEADER] == "2"  # a new server, never "no such route"
    route.service.existing_snapshots.assert_not_awaited()


def test_route_requires_a_personal_employee_token(route) -> None:
    route.shared["value"] = True  # the shared service token
    response = route.http.post(
        EXISTS,
        json={"snapshot_ids": []},
        headers={**WIRE2, "Authorization": "Bearer synthetic-shared-token"},
    )
    assert response.status_code == 403
    route.service.existing_snapshots.assert_not_awaited()


def test_route_bounds_the_body(route) -> None:
    big = {"snapshot_ids": [fp(index) for index in range(2000)]}
    assert route.http.post(EXISTS, json=big, headers=WIRE2).status_code == 413
    plain = route.http.post(EXISTS, content=b"{}", headers={**WIRE2, "content-type": "text/plain"})
    assert plain.status_code == 415
    broken = route.http.post(
        EXISTS, content=b"{", headers={**WIRE2, "content-type": "application/json"}
    )
    assert broken.status_code == 422
    route.service.existing_snapshots.assert_not_awaited()


def test_route_spends_its_own_small_bucket_with_retry_after(route, monkeypatch) -> None:
    limiters = {"check_existing_uploads": api_auth.RateLimiter(2)}
    monkeypatch.setattr(api_auth, "_employee_sessions_route_limiters", limiters)
    for _ in range(2):
        assert route.http.post(EXISTS, json={"snapshot_ids": []}, headers=WIRE2).status_code == 200
    limited = route.http.post(EXISTS, json={"snapshot_ids": []}, headers=WIRE2)
    assert limited.status_code == 429
    assert limited.json()["detail"]["code"] == "rate_limited"
    assert 1 <= int(limited.headers["Retry-After"]) <= 60
    assert route.service.existing_snapshots.await_count == 2


def test_exists_sub_limit_default_and_floor(monkeypatch) -> None:
    from neura.config import Settings

    monkeypatch.setenv("GITHUB_WEBHOOK_SECRET", "test-secret")
    monkeypatch.delenv("EMPLOYEE_SESSIONS_EXISTS_RATE_LIMIT_PER_MINUTE", raising=False)
    assert Settings(_env_file=None).EMPLOYEE_SESSIONS_EXISTS_RATE_LIMIT_PER_MINUTE == 30
    monkeypatch.setenv("EMPLOYEE_SESSIONS_EXISTS_RATE_LIMIT_PER_MINUTE", "0")
    with pytest.raises(ValueError):
        Settings(_env_file=None)


# ---------------------------------------------------------------------------
# Client: response validation and old-server detection
# ---------------------------------------------------------------------------


def _client_answering(response: httpx.Response) -> client_module.SessionClient:
    return client_module.SessionClient(transport=httpx.MockTransport(lambda _: response))


@pytest.mark.parametrize(
    "body",
    [
        {"owner_user_id": OWNER, "existing": [fp(9)]},  # never asked about
        {"owner_user_id": OWNER, "existing": [fp(1), fp(1)]},
        {"owner_user_id": "bad owner!", "existing": []},
        {"owner_user_id": OWNER, "existing": [], "extra": 1},
        {"owner_user_id": OWNER, "existing": "all"},
        [],
    ],
)
def test_client_rejects_answers_it_did_not_ask_for(body) -> None:
    stamped = httpx.Response(200, json=body, headers={WIRE_HEADER: "2"})
    with _client_answering(stamped) as api, pytest.raises(client_module.SessionClientError) as e:
        api.existing_snapshots([fp(1)])
    assert e.value.code == "invalid_response"


def test_client_maps_an_old_server_to_server_upgrade_required() -> None:
    old_server = httpx.Response(404, json={"detail": "Not Found"})
    with (
        _client_answering(old_server) as api,
        pytest.raises(client_module.SessionClientError) as caught,
    ):
        api.existing_snapshots([fp(1)])
    assert caught.value.code == "server_upgrade_required"


@pytest.mark.parametrize(
    "ids", [[fp(index) for index in range(501)], [fp(1), fp(1)], ["A" * 64], "x"]
)
def test_client_refuses_to_send_invalid_ids(ids) -> None:
    answer = httpx.Response(200, json={"owner_user_id": OWNER, "existing": []})
    with _client_answering(answer) as api, pytest.raises(client_module.SessionClientError) as e:
        api.existing_snapshots(ids)
    assert e.value.code == "invalid_arguments"


# ---------------------------------------------------------------------------
# Publisher: ledger + batch check end to end (real capture, client and service)
# ---------------------------------------------------------------------------


def sessions(store: Store, count: int, start: int = 0) -> list[Path]:
    return [
        claude(store, sid=sid(index), message={"role": "user", "content": f"session {index}"})
        for index in range(start, start + count)
    ]


def publish(
    store: Store,
    bridge: Bridge,
    ledger_instance: UploadLedger | None,
    *,
    reuse_signatures: bool = False,
    polls: int = 1,
    notices: list | None = None,
    raise_upgrade_required: bool = True,
    check_existing: bool = True,
) -> list[dict]:
    with client_module.SessionClient(transport=bridge.transport()) as api:
        publisher = NativePublisher(
            api,
            reuse_signatures=reuse_signatures,
            home=store.home,
            provider_roots=store.roots,
            retry_sleep=lambda _: None,
            ledger=ledger_instance,
            check_existing=check_existing,
        )
        results = [
            publisher.poll(
                on_notice=(notices.append if notices is not None else None),
                raise_upgrade_required=raise_upgrade_required,
            )
            for _ in range(polls)
        ]
    if ledger_instance is not None:
        ledger_instance.close()
    return results


def test_second_run_over_already_uploaded_sessions_makes_no_calls(
    store: Store, service, ledger_home: Path, capsys
) -> None:
    """The measurement: N already-uploaded sessions, a second run makes 0 begin calls
    (and 0 requests at all); losing the ledger costs 1 + ceil(N / batch) existence
    calls instead of N begins."""
    count = 40
    sessions(store, count)
    first = Bridge(service, OWNER)
    assert publish(store, first, open_ledger(ledger_home)) == [
        {"uploaded": count, "skipped": 0, "failed": 0}
    ]
    assert first.calls["begin"] == count
    # Owner handshake + one batch of 32: no hit, so the probe stops and uploads directly.
    assert first.calls["exists"] == 2

    second = Bridge(service, OWNER)
    assert publish(store, second, open_ledger(ledger_home)) == [
        {"uploaded": 0, "skipped": 0, "failed": 0}
    ]
    assert sum(second.calls.values()) == 0

    lost = ledger_home.parent / "fresh-machine"
    lost.mkdir()
    third = Bridge(service, OWNER)
    assert publish(store, third, open_ledger(lost)) == [
        {"uploaded": 0, "skipped": count, "failed": 0}
    ]
    assert third.calls["begin"] == 0
    assert third.calls["exists"] == 3  # handshake, batch of 32, then the remaining 8
    # ...and the batch answer was recorded: the next run is silent again.
    fourth = Bridge(service, OWNER)
    publish(store, fourth, open_ledger(lost))
    assert sum(fourth.calls.values()) == 0

    before = Bridge(service, OWNER)  # the behaviour this change replaces
    assert publish(store, before, None, check_existing=False) == [
        {"uploaded": count, "skipped": 0, "failed": 0}
    ]
    assert before.calls["begin"] == count and before.calls["exists"] == 0
    without = Bridge(service, OWNER)
    publish(store, without, None)
    with capsys.disabled():
        print(
            f"\nnative upload ledger, {count} already-uploaded sessions: "
            f"before (no ledger, no batch check) = {before.calls['begin']} begins; "
            f"second run with ledger = {second.calls['begin']} begins / "
            f"{sum(second.calls.values())} requests; lost ledger = "
            f"{third.calls['begin']} begins / {third.calls['exists']} existence checks; "
            f"no ledger, batch check only = {without.calls['begin']} begins / "
            f"{without.calls['exists']} existence checks"
        )
    assert without.calls["begin"] == 0 and without.calls["exists"] == 3


def test_changed_content_invalidates_its_entry(store: Store, service, ledger_home: Path) -> None:
    sessions(store, 3)
    publish(store, Bridge(service, OWNER), open_ledger(ledger_home))
    claude(store, sid=sid(1), message={"role": "user", "content": "grown history"})
    again = Bridge(service, OWNER)
    assert publish(store, again, open_ledger(ledger_home)) == [
        {"uploaded": 1, "skipped": 0, "failed": 0}
    ]
    # The owner ID is already in the ledger: no handshake, one batch, one begin.
    assert (again.calls["exists"], again.calls["begin"]) == (1, 1)


def test_batch_check_then_begin_only_the_missing(store: Store, service, ledger_home) -> None:
    sessions(store, 6)
    publish(store, Bridge(service, OWNER), None)
    sessions(store, 6, start=6)
    mixed = Bridge(service, OWNER)
    assert publish(store, mixed, open_ledger(ledger_home)) == [
        {"uploaded": 6, "skipped": 6, "failed": 0}
    ]
    assert mixed.calls["begin"] == 6
    assert mixed.calls["exists"] == 2
    assert len(open_ledger(ledger_home)) == 12


def test_old_server_falls_back_to_begin_silently(store: Store, service, ledger_home) -> None:
    sessions(store, 5)
    publish(store, Bridge(service, OWNER), None)
    old = Bridge(service, OWNER, exists_route=False)
    notices: list = []
    assert publish(store, old, open_ledger(ledger_home), notices=notices) == [
        {"uploaded": 5, "skipped": 0, "failed": 0}
    ]
    assert old.calls["exists"] == 1 and old.calls["begin"] == 5
    assert not any(isinstance(notice, ServerUpgradeRequiredNotice) for notice in notices)
    # The begin answers ("exists") were recorded: the next run sends nothing.
    after = Bridge(service, OWNER, exists_route=False)
    publish(store, after, open_ledger(ledger_home))
    assert sum(after.calls.values()) == 0


def test_another_owners_uploads_are_never_skipped(store: Store, service, ledger_home) -> None:
    sessions(store, 4)
    publish(store, Bridge(service, OTHER_OWNER), None)
    mine = Bridge(service, OWNER)
    assert publish(store, mine, open_ledger(ledger_home)) == [
        {"uploaded": 4, "skipped": 0, "failed": 0}
    ]
    assert mine.calls["begin"] == 4


def test_watcher_restart_skips_known_sessions_and_reuses_signatures(
    store: Store, service, ledger_home: Path, monkeypatch
) -> None:
    """A daemon restart is a new publisher: the ledger answers for every unchanged
    session (no request at all), and its second poll reads no native bytes."""
    sessions(store, 3)
    publish(store, Bridge(service, OWNER), open_ledger(ledger_home), reuse_signatures=True)
    read = Mock(wraps=capture._native_chunks)
    monkeypatch.setattr(capture, "_native_chunks", read)
    reads: list[int] = []
    restarted = Bridge(service, OWNER)
    with client_module.SessionClient(transport=restarted.transport()) as api:
        publisher = NativePublisher(
            api,
            reuse_signatures=True,
            home=store.home,
            provider_roots=store.roots,
            ledger=open_ledger(ledger_home),
            check_existing=True,
        )
        for _ in range(2):
            assert publisher.poll() == {"uploaded": 0, "skipped": 0, "failed": 0}
            reads.append(read.call_count)
    assert sum(restarted.calls.values()) == 0
    assert reads[0] > 0 and reads[1] == reads[0]


def test_watcher_batch_hits_seed_the_signature_cache(
    store: Store, service, ledger_home: Path, monkeypatch
) -> None:
    sessions(store, 3)
    publish(store, Bridge(service, OWNER), None)
    read = Mock(wraps=capture._native_chunks)
    monkeypatch.setattr(capture, "_native_chunks", read)
    calls: list[int] = []
    bridge = Bridge(service, OWNER)
    with client_module.SessionClient(transport=bridge.transport()) as api:
        publisher = NativePublisher(
            api,
            reuse_signatures=True,
            home=store.home,
            provider_roots=store.roots,
            ledger=open_ledger(ledger_home),
            check_existing=True,
        )
        assert publisher.poll() == {"uploaded": 0, "skipped": 3, "failed": 0}
        calls.append(read.call_count)
        assert publisher.poll() == {"uploaded": 0, "skipped": 0, "failed": 0}
        calls.append(read.call_count)
    assert calls[0] > 0 and calls[1] == calls[0]  # second poll read nothing
    assert bridge.calls["begin"] == 0


# ---------------------------------------------------------------------------
# CLI wiring: --rescan / --no-ledger and the private default location
# ---------------------------------------------------------------------------


def _parse(argv: list[str]):
    parser = cli.argparse.ArgumentParser()
    cli.register_sessions_parser(parser.add_subparsers(dest="command"))
    return parser.parse_args(argv)


@pytest.mark.parametrize("command", ["publish", "backfill", "sync"])
def test_cli_opens_the_ledger_in_the_private_home_directory(
    tmp_path: Path, monkeypatch, command
) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    created = []

    class FakePublisher:
        def __init__(self, client, *, reuse_signatures, ledger, check_existing):
            created.append((ledger, check_existing))

        def poll(self, *, on_notice, raise_upgrade_required):
            return {"uploaded": 0, "skipped": 0, "failed": 0}

    monkeypatch.setattr(cli, "NativePublisher", FakePublisher)
    client = SimpleNamespace(api_url=API)
    assert cli._sync(client, _parse(["sessions", command])) == 0
    assert isinstance(created[0][0], UploadLedger) and created[0][1] is True
    assert (tmp_path / ".neura" / "native-uploads").is_dir()
    assert cli._sync(client, _parse(["sessions", command, "--no-ledger"])) == 0
    assert created[1][0] is None
    seeded = open_ledger(tmp_path)
    seeded.record(fp(1), provider="claude", external_session_id=sid(1))
    seeded.flush()
    assert cli._sync(client, _parse(["sessions", command])) == 0
    assert created[2][0].fingerprints() == {fp(1)}
    assert cli._sync(client, _parse(["sessions", command, "--rescan"])) == 0
    assert created[3][0].fingerprints() == frozenset()
    with pytest.raises(SystemExit):
        _parse(["sessions", command, "--rescan", "--no-ledger"])


def test_cli_runs_without_a_ledger_when_the_directory_is_unsafe(
    tmp_path: Path, monkeypatch, capsys
) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    (tmp_path / ".neura").mkdir(mode=0o700)
    (tmp_path / ".neura" / "native-uploads").mkdir(mode=0o755)
    (tmp_path / ".neura" / "native-uploads").chmod(0o755)
    created = []

    class FakePublisher:
        def __init__(self, client, *, reuse_signatures, ledger, check_existing):
            created.append(ledger)

        def poll(self, *, on_notice, raise_upgrade_required):
            return {"uploaded": 0, "skipped": 0, "failed": 0}

    monkeypatch.setattr(cli, "NativePublisher", FakePublisher)
    assert cli._sync(SimpleNamespace(api_url=API), _parse(["sessions", "backfill"])) == 0
    assert created == [None]
    assert "ledger_unavailable" in capsys.readouterr().err


# ---------------------------------------------------------------------------
# Adversarial review of this change (ADV-1..ADV-5)
# ---------------------------------------------------------------------------


def test_partial_rescan_never_leaves_stale_claims(store: Store, ledger_home, monkeypatch) -> None:
    """ADV-1: a --rescan that fails part-way (quota, 5xx, cap, Ctrl-C) must not keep the
    old claims for the sessions it did not re-confirm, or the next normal run skips them
    forever with zero requests."""
    from neura.sessions import publication

    sessions(store, 3)
    publish(store, Bridge(make_service(), OWNER), open_ledger(ledger_home))
    reset = make_service()  # the server lost its data; same origin and token
    original = publication.NativePublisher._upload
    attempts = {"n": 0}

    def flaky(self, snapshot):
        attempts["n"] += 1
        if attempts["n"] == 2:
            raise client_module.SessionClientError("request_failed")
        return original(self, snapshot)

    monkeypatch.setattr(publication.NativePublisher, "_upload", flaky)
    rescan = publish(
        store, Bridge(reset, OWNER), open_ledger(ledger_home, seed=False), check_existing=False
    )
    assert rescan == [{"uploaded": 2, "skipped": 0, "failed": 1}]
    monkeypatch.setattr(publication.NativePublisher, "_upload", original)
    rerun = Bridge(reset, OWNER)
    assert publish(store, rerun, open_ledger(ledger_home)) == [
        {"uploaded": 1, "skipped": 0, "failed": 0}
    ]
    assert len(reset.repo.records) == 3  # type: ignore[attr-defined]


def test_deleting_the_file_under_a_running_watcher_is_not_undone(
    store: Store, service, ledger_home: Path
) -> None:
    """ADV-2: a running watcher must write back only what it confirmed itself, never
    the entries it was seeded with (and it must not hold them as pending in memory)."""
    sessions(store, 3)
    publish(store, Bridge(service, OWNER), open_ledger(ledger_home))
    watcher_ledger = open_ledger(ledger_home)
    bridge = Bridge(service, OWNER)
    with client_module.SessionClient(transport=bridge.transport()) as api:
        watcher = NativePublisher(
            api,
            reuse_signatures=True,
            home=store.home,
            provider_roots=store.roots,
            ledger=watcher_ledger,
            check_existing=True,
        )
        assert watcher.poll() == {"uploaded": 0, "skipped": 0, "failed": 0}
        ledger_file(ledger_home).unlink()  # the runbook's reset
        sessions(store, 1, start=10)
        assert watcher.poll() == {"uploaded": 1, "skipped": 0, "failed": 0}
    assert open_ledger(ledger_home).fingerprints() == {
        capture.capture_fingerprint(snapshot)
        for snapshot in store.snapshots()
        if snapshot.external_session_id == sid(10)
    }
    assert len(watcher_ledger._scope.entries) == 0  # nothing pending once written


def test_repeated_write_failures_back_off(ledger_home: Path, monkeypatch, caplog) -> None:
    """ADV-3: a full or read-only disk must not cost a lock, a full read and a write
    (and a warning) per recorded entry."""
    now = [0.0]
    instance = UploadLedger(
        api_url=API, identity=ledger_identity(TOKEN), home=ledger_home, monotonic=lambda: now[0]
    )
    writes = Mock(side_effect=OSError(28, "No space left"))
    monkeypatch.setattr(ledger, "_write", writes)
    for index in range(200):
        instance.record(fp(index), provider="claude", external_session_id=sid(index))
        instance.flush()  # the end of a poll
        now[0] += 0.5
    assert writes.call_count <= 8
    assert sum("ledger_write_failed" in record.message for record in caplog.records) == 1
    monkeypatch.setattr(ledger, "_write", _real_write)
    instance.close()  # forced
    assert len(open_ledger(ledger_home)) == 200


_real_write = ledger._write


def _bridge_failing_begin(service, code: str) -> Bridge:
    bridge = Bridge(service, OWNER)
    handler = bridge.handler

    def failing(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/v2/uploads"):
            bridge.calls["begin"] += 1
            if code == "server_upgrade_required":
                return httpx.Response(404, json={"detail": "Not Found"})
            return httpx.Response(503, headers={WIRE_HEADER: "2"})
        return handler(request)

    bridge.handler = failing  # type: ignore[method-assign]
    return bridge


def test_upgrade_required_from_a_recapture_stops_the_poll(store: Store, service, ledger_home):
    sessions(store, 3)
    notices: list = []
    watch = _bridge_failing_begin(service, "server_upgrade_required")
    assert publish(
        store, watch, open_ledger(ledger_home), notices=notices, raise_upgrade_required=False
    ) == [{"uploaded": 0, "skipped": 0, "failed": 1}]
    assert watch.calls["begin"] == 1  # stopped after the first
    assert any(isinstance(notice, ServerUpgradeRequiredNotice) for notice in notices)
    one_shot = _bridge_failing_begin(service, "server_upgrade_required")
    with pytest.raises(client_module.SessionClientError) as caught:
        publish(store, one_shot, open_ledger(ledger_home))
    assert caught.value.code == "server_upgrade_required"


def test_a_failed_recapture_counts_as_failed(store: Store, service, ledger_home, monkeypatch):
    """ADV-4: the deferred capture's spool is gone; if capturing it again fails, a
    one-shot backfill must not report success with nothing uploaded."""
    from neura.sessions import publication

    sessions(store, 2)
    monkeypatch.setattr(
        publication, "capture_spooled", Mock(side_effect=SnapshotError("unstable_capture"))
    )
    bridge = Bridge(service, OWNER)
    assert publish(store, bridge, open_ledger(ledger_home)) == [
        {"uploaded": 0, "skipped": 0, "failed": 2}
    ]
    assert len(open_ledger(ledger_home)) == 0


def test_a_transient_check_failure_rearms_on_the_next_poll(
    store: Store, service, ledger_home: Path
) -> None:
    """ADV-5: an offline or throttled first poll must not disable the batch check for
    the watcher's whole life; an old server (no route) does."""
    sessions(store, 4)
    publish(store, Bridge(service, OWNER), None)
    bridge = Bridge(service, OWNER)
    handler = bridge.handler
    outage = {"left": 1}

    def flaky(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/exists") and outage["left"]:
            outage["left"] -= 1
            bridge.calls["exists"] += 1
            return httpx.Response(400, headers={WIRE_HEADER: "2"})
        return handler(request)

    bridge.handler = flaky  # type: ignore[method-assign]
    with client_module.SessionClient(transport=bridge.transport()) as api:
        watcher = NativePublisher(
            api,
            reuse_signatures=True,
            home=store.home,
            provider_roots=store.roots,
            ledger=open_ledger(ledger_home),
            check_existing=True,
        )
        assert watcher._probe is not None
        watcher.poll()  # the handshake fails: begin for all four (they exist)
        assert watcher._probe is not None  # re-armed for the next poll
        sessions(store, 2, start=20)
        watcher.poll()
        assert watcher._probe is None  # answered once: done
    # The failed handshake, then one batch (the owner ID came with the begin answers).
    assert bridge.calls["exists"] == 2


def test_deferral_at_the_capture_cap_is_still_checked(
    store: Store, service, ledger_home, monkeypatch
) -> None:
    sessions(store, 5)
    publish(store, Bridge(service, OWNER), None)
    monkeypatch.setattr("neura.sessions.publication.MAX_CAPTURES_PER_POLL", 3)
    bridge = Bridge(service, OWNER)
    assert publish(store, bridge, open_ledger(ledger_home)) == [
        {"uploaded": 0, "skipped": 4, "failed": 0}
    ]
    assert bridge.calls["begin"] == 0
    assert len(open_ledger(ledger_home)) == 3


# ---------------------------------------------------------------------------
# Permanent server refusals: a separate, versioned, bounded ledger section
# ---------------------------------------------------------------------------


def test_refusals_round_trip_in_their_own_versioned_section(ledger_home: Path) -> None:
    first = open_ledger(ledger_home)
    first.record(fp(1), provider="claude", external_session_id=sid(1))
    first.reject(
        fp(2),
        provider="codex",
        external_session_id=sid(2),
        code="incomplete_snapshot",
        server=SERVER,
    )
    assert first.flush()
    document = json.loads(ledger_file(ledger_home).read_text())
    # The confirmed section keeps version 1, so an older CLI still reads it.
    assert document["version"] == ledger.LEDGER_VERSION == 1
    assert document["rejections_version"] == ledger.REJECTIONS_VERSION
    (scope,) = document["scopes"]
    assert [entry["fingerprint"] for entry in scope["entries"]] == [fp(1)]
    assert [(entry["fingerprint"], entry["code"]) for entry in scope["rejected"]] == [
        (fp(2), "incomplete_snapshot")
    ]
    restarted = open_ledger(ledger_home)
    assert restarted.fingerprints() == {fp(1)}
    code, expires, server = restarted.rejections()[fp(2)]
    assert server == SERVER
    assert code == "incomplete_snapshot"
    assert expires == pytest.approx(
        scope["rejected"][0]["at"] + ledger.REJECTION_TTL_SECONDS, abs=1
    )


def test_a_v1_file_without_refusals_is_read_and_extended(ledger_home: Path) -> None:
    """Migration: the ledger the previous CLI wrote is read as is."""
    open_ledger(ledger_home)  # the private directory
    v1 = {
        "format": ledger.LEDGER_FORMAT,
        "version": 1,
        "scopes": [
            {
                "api": API,
                "identity": ledger_identity(TOKEN),
                "owner_user_id": OWNER,
                "entries": [
                    {
                        "fingerprint": fp(1),
                        "snapshot_id": None,
                        "provider": "claude",
                        "session": sid(1),
                        "at": 1_700_000_000,
                    }
                ],
            }
        ],
    }
    ledger_file(ledger_home).write_text(json.dumps(v1))
    ledger_file(ledger_home).chmod(0o600)
    instance = open_ledger(ledger_home)
    assert instance.fingerprints() == {fp(1)}
    assert instance.owner_user_id == OWNER
    assert instance.rejections() == {}
    instance.reject(
        fp(2), provider="codex", external_session_id=sid(2), code="external_history", server=SERVER
    )
    assert instance.flush()
    reopened = open_ledger(ledger_home)
    assert reopened.fingerprints() == {fp(1)}
    assert set(reopened.rejections()) == {fp(2)}


def test_a_refusal_section_of_another_version_is_ignored(ledger_home: Path) -> None:
    instance = open_ledger(ledger_home)
    instance.reject(
        fp(1), provider="codex", external_session_id=sid(1), code="unsafe_state", server=SERVER
    )
    instance.flush()
    document = json.loads(ledger_file(ledger_home).read_text())
    document["rejections_version"] = ledger.REJECTIONS_VERSION + 1
    ledger_file(ledger_home).write_text(json.dumps(document))
    assert open_ledger(ledger_home).rejections() == {}
    del document["rejections_version"]
    ledger_file(ledger_home).write_text(json.dumps(document))
    assert open_ledger(ledger_home).rejections() == {}


@pytest.mark.parametrize(
    "code",
    [
        "retryable_request",
        "rate_limited",
        "upload_quota_exceeded",
        "integrity_mismatch",
        "object_storage_unavailable",
        "unstable_capture",
        "subagent_rollout",
        "server_upgrade_required",
        "",
    ],
)
def test_only_permanent_codes_are_remembered(ledger_home: Path, code: str) -> None:
    instance = open_ledger(ledger_home)
    instance.reject(fp(1), provider="codex", external_session_id=sid(1), code=code, server=SERVER)
    assert instance.rejections() == {}
    instance.reject(
        "A" * 64, provider="codex", external_session_id=sid(1), code="unsafe_state", server=SERVER
    )
    instance.reject(
        fp(2), provider="other", external_session_id=sid(2), code="unsafe_state", server=SERVER
    )
    instance.reject(
        fp(3), provider="codex", external_session_id="../x", code="unsafe_state", server=SERVER
    )
    assert instance.rejections() == {}


def test_malformed_refusals_are_dropped_and_the_rest_kept(ledger_home: Path) -> None:
    instance = open_ledger(ledger_home)
    instance.reject(
        fp(1), provider="codex", external_session_id=sid(1), code="unsafe_state", server=SERVER
    )
    instance.flush()
    document = json.loads(ledger_file(ledger_home).read_text())
    rejected = document["scopes"][0]["rejected"]
    good = rejected[0]
    rejected.extend(
        [
            {**good, "fingerprint": fp(2), "code": "retryable_request"},
            {**good, "fingerprint": fp(3), "at": "now"},
            {**good, "fingerprint": fp(4), "extra": True},
            "not an entry",
        ]
    )
    ledger_file(ledger_home).write_text(json.dumps(document))
    assert set(open_ledger(ledger_home).rejections()) == {fp(1)}


def test_refusals_expire_and_are_dropped_on_the_next_write(ledger_home: Path) -> None:
    now = [1_800_000_000.0]
    instance = UploadLedger(
        api_url=API, identity=ledger_identity(TOKEN), home=ledger_home, clock=lambda: now[0]
    )
    instance.reject(
        fp(1), provider="codex", external_session_id=sid(1), code="unsafe_state", server=SERVER
    )
    instance.flush()
    now[0] += ledger.REJECTION_TTL_SECONDS - 1
    later = UploadLedger(
        api_url=API, identity=ledger_identity(TOKEN), home=ledger_home, clock=lambda: now[0]
    )
    assert set(later.rejections()) == {fp(1)}
    now[0] += 2
    assert later.rejections() == {}  # expired while the process ran
    expired = UploadLedger(
        api_url=API, identity=ledger_identity(TOKEN), home=ledger_home, clock=lambda: now[0]
    )
    assert expired.rejections() == {}
    expired.record(fp(9), provider="codex", external_session_id=sid(9))
    expired.flush()
    assert json.loads(ledger_file(ledger_home).read_text())["scopes"][0]["rejected"] == []
    # A refusal recorded in the reader's future (a clock that went back) is not trusted.
    future = UploadLedger(
        api_url=API,
        identity=ledger_identity(TOKEN),
        home=ledger_home,
        clock=lambda: now[0] + 3600,
    )
    future.reject(
        fp(2), provider="codex", external_session_id=sid(2), code="unsafe_state", server=SERVER
    )
    future.flush()
    reader = UploadLedger(
        api_url=API, identity=ledger_identity(TOKEN), home=ledger_home, clock=lambda: now[0]
    )
    assert reader.rejections() == {}


def test_a_confirmation_voids_a_refusal_in_any_process(ledger_home: Path) -> None:
    refusing = open_ledger(ledger_home)
    refusing.reject(
        fp(1), provider="codex", external_session_id=sid(1), code="unsafe_state", server=SERVER
    )
    refusing.reject(
        fp(2), provider="codex", external_session_id=sid(2), code="unsafe_state", server=SERVER
    )
    refusing.flush()
    confirming = open_ledger(ledger_home)
    assert set(confirming.rejections()) == {fp(1), fp(2)}
    confirming.record(fp(1), provider="codex", external_session_id=sid(1))
    assert set(confirming.rejections()) == {fp(2)}
    confirming.flush()
    reopened = open_ledger(ledger_home)
    assert set(reopened.rejections()) == {fp(2)}
    assert reopened.fingerprints() == {fp(1)}
    # A confirmed fingerprint is never refused afterwards in the same process.
    confirming.record(fp(3), provider="codex", external_session_id=sid(3))
    confirming.reject(
        fp(3), provider="codex", external_session_id=sid(3), code="unsafe_state", server=SERVER
    )
    assert fp(3) not in confirming.rejections()


def test_rescan_forgets_refusals_too(ledger_home: Path) -> None:
    instance = open_ledger(ledger_home)
    instance.record(fp(1), provider="codex", external_session_id=sid(1))
    instance.reject(
        fp(2), provider="codex", external_session_id=sid(2), code="unsafe_state", server=SERVER
    )
    instance.flush()
    rescan = open_ledger(ledger_home, seed=False)
    assert rescan.rejections() == {} and rescan.fingerprints() == frozenset()
    assert open_ledger(ledger_home).rejections() == {}


def test_refusals_are_scoped_by_api_origin_and_token(ledger_home: Path) -> None:
    mine = open_ledger(ledger_home)
    mine.reject(
        fp(1), provider="codex", external_session_id=sid(1), code="unsafe_state", server=SERVER
    )
    mine.flush()
    assert open_ledger(ledger_home, token=TOKEN + "x").rejections() == {}
    assert open_ledger(ledger_home, api="https://other.example").rejections() == {}
    assert set(open_ledger(ledger_home).rejections()) == {fp(1)}


def test_refusal_bounds_keep_the_newest(ledger_home: Path, monkeypatch) -> None:
    monkeypatch.setattr(ledger, "MAX_REJECTIONS", 3)
    now = [1_800_000_000.0]
    instance = UploadLedger(
        api_url=API, identity=ledger_identity(TOKEN), home=ledger_home, clock=lambda: now[0]
    )
    # Three captures of one session: only the newest MAX_REJECTIONS_PER_SESSION stay.
    for index in range(3):
        now[0] += 1
        instance.reject(
            fp(index),
            provider="codex",
            external_session_id=sid(0),
            code="unsafe_state",
            server=SERVER,
        )
    for index in range(10, 13):
        now[0] += 1
        instance.reject(
            fp(index),
            provider="codex",
            external_session_id=sid(index),
            code="unsafe_state",
            server=SERVER,
        )
    instance.flush()
    kept = UploadLedger(
        api_url=API, identity=ledger_identity(TOKEN), home=ledger_home, clock=lambda: now[0]
    ).rejections()
    assert set(kept) == {fp(10), fp(11), fp(12)}


@pytest.mark.parametrize(
    ("error", "expected"),
    [
        (client_module.FinalizeRejectedError("incomplete_snapshot"), "incomplete_snapshot"),
        (client_module.FinalizeRejectedError("external_history"), "external_history"),
        (client_module.FinalizeRejectedError("integrity_mismatch"), None),
        # The catch-all a server answers for a field it does not know (a newer CLI's
        # metadata against an older server) is never a content verdict.
        (client_module.FinalizeRejectedError("invalid_snapshot"), None),
        (
            client_module.SessionClientError("request_failed", server_code="invalid_snapshot"),
            None,
        ),
        (
            client_module.SessionClientError("request_failed", server_code="unsupported_schema"),
            "unsupported_schema",
        ),
        (
            client_module.SessionClientError("request_failed", server_code="payload_too_large"),
            "payload_too_large",
        ),
        (
            client_module.SessionClientError("request_failed", server_code="upload_not_found"),
            None,
        ),
        (
            client_module.SessionClientError("retryable_request", server_code="unsafe_state"),
            None,
        ),
        (client_module.SessionClientError("request_failed"), None),
        (client_module.SessionClientError("not_authorized", server_code="unsafe_state"), None),
        # A local verdict (the client's own check, a spool read) is never remembered.
        (SnapshotError("incomplete_snapshot"), None),
        (SnapshotError("invalid_snapshot"), None),
    ],
)
def test_only_server_content_verdicts_are_permanent(error, expected) -> None:
    from neura.sessions.publication import permanent_rejection

    assert permanent_rejection(error) == expected


def _bridge_refusing_begin(service, status: int, code: str | None, headers=None) -> Bridge:
    bridge = Bridge(service, OWNER)
    handler = bridge.handler

    def refusing(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/v2/uploads"):
            bridge.calls["begin"] += 1
            body = {"detail": {"code": code, "message": "refused"}} if code else {}
            return httpx.Response(status, json=body, headers={WIRE_HEADER: "2", **(headers or {})})
        return handler(request)

    bridge.handler = refusing  # type: ignore[method-assign]
    return bridge


def test_a_permanent_refusal_is_not_uploaded_again_until_it_changes(
    store: Store, service, ledger_home: Path
) -> None:
    sessions(store, 2)
    notices: list = []
    refused = _bridge_refusing_begin(service, 422, "incomplete_snapshot")
    assert publish(store, refused, open_ledger(ledger_home), notices=notices) == [
        {"uploaded": 0, "skipped": 0, "failed": 2}
    ]
    assert refused.calls["begin"] == 2
    assert {code for code, *_ in open_ledger(ledger_home).rejections().values()} == {
        "incomplete_snapshot"
    }
    # Next run: the same bytes are a capture gap, with no request at all.
    quiet = Bridge(service, OWNER)
    notices = []
    assert publish(store, quiet, open_ledger(ledger_home), notices=notices) == [
        {"uploaded": 0, "skipped": 2, "failed": 0}
    ]
    # One empty existence check learns the server's admission identity; no upload.
    assert dict(quiet.calls) == {"exists": 1}
    gaps = [(notice.provider, notice.code) for notice in notices if hasattr(notice, "code")]
    assert [gap for gap in gaps if gap[0] != "devin"] == [
        ("claude", "incomplete_snapshot"),
        ("claude", "incomplete_snapshot"),
    ]
    # A changed session is a new fingerprint: uploaded again.
    claude(store, sid=sid(1), message={"role": "user", "content": "grown history"})
    again = Bridge(service, OWNER)
    assert publish(store, again, open_ledger(ledger_home)) == [
        {"uploaded": 1, "skipped": 1, "failed": 0}
    ]
    assert again.calls["begin"] == 1


def test_a_finalize_refusal_is_remembered(store: Store, ledger_home: Path) -> None:
    from neura.sessions.security import NativeSessionCheck

    class Refusing(NativeSessionCheck):
        def finish(self) -> None:
            super().finish()
            raise SnapshotError("external_history")

    users = AsyncMock()
    users.get_by_id.side_effect = lambda user_id: SimpleNamespace(
        id=user_id, is_active=True, role="member", agent_slot=None, deleted_at=None
    )
    refusing = EmployeeSessionService(
        LedgerRepo(),  # type: ignore[arg-type]
        users,
        Fernet.generate_key().decode("ascii"),
        object_store=FakeStore(),  # type: ignore[arg-type]
        manifest_checker=Refusing,
    )
    sessions(store, 1)
    first = Bridge(refusing, OWNER)
    assert publish(store, first, open_ledger(ledger_home)) == [
        {"uploaded": 0, "skipped": 0, "failed": 1}
    ]
    assert first.calls["finalize"] >= 1
    assert [code for code, *_ in open_ledger(ledger_home).rejections().values()] == [
        "external_history"
    ]
    second = Bridge(refusing, OWNER)
    assert publish(store, second, open_ledger(ledger_home)) == [
        {"uploaded": 0, "skipped": 1, "failed": 0}
    ]
    assert dict(second.calls) == {"exists": 1}


@pytest.mark.parametrize(
    ("status", "code", "headers"),
    [
        (503, None, None),
        (429, "rate_limited", {"Retry-After": "0"}),
        (429, "upload_quota_exceeded", None),
        (409, "integrity_mismatch", None),
        (422, "upload_not_found", None),
        (401, "unsafe_state", None),
    ],
)
def test_transient_and_non_content_failures_are_retried(
    store: Store, service, ledger_home: Path, status: int, code, headers, monkeypatch
) -> None:
    monkeypatch.setattr(client_module.time, "sleep", lambda _: None)
    sessions(store, 1)
    failing = _bridge_refusing_begin(service, status, code, headers)
    [counters] = publish(store, failing, open_ledger(ledger_home), raise_upgrade_required=False)
    assert counters["failed"] == 1
    assert open_ledger(ledger_home).rejections() == {}
    retry = Bridge(service, OWNER)
    assert publish(store, retry, open_ledger(ledger_home)) == [
        {"uploaded": 1, "skipped": 0, "failed": 0}
    ]
    assert retry.calls["begin"] == 1


def test_an_expired_or_rescanned_refusal_is_uploaded_again(
    store: Store, service, ledger_home: Path
) -> None:
    sessions(store, 1)
    publish(store, _bridge_refusing_begin(service, 422, "unsafe_state"), open_ledger(ledger_home))
    rescan = Bridge(service, OWNER)
    assert publish(store, rescan, open_ledger(ledger_home, seed=False)) == [
        {"uploaded": 1, "skipped": 0, "failed": 0}
    ]
    sessions(store, 1, start=5)
    publish(store, _bridge_refusing_begin(service, 422, "unsafe_state"), open_ledger(ledger_home))
    document = json.loads(ledger_file(ledger_home).read_text())
    for scope in document["scopes"]:
        for entry in scope["rejected"]:
            entry["at"] -= ledger.REJECTION_TTL_SECONDS
    ledger_file(ledger_home).write_text(json.dumps(document))
    expired = Bridge(service, OWNER)
    assert publish(store, expired, open_ledger(ledger_home)) == [
        {"uploaded": 1, "skipped": 0, "failed": 0}
    ]
    assert expired.calls["begin"] == 1


def test_refused_sessions_never_take_a_capture_slot(
    store: Store, service, ledger_home: Path, monkeypatch
) -> None:
    from neura.sessions.publication import CaptureLimitNotice

    sessions(store, 3)
    publish(store, _bridge_refusing_begin(service, 422, "unsafe_state"), open_ledger(ledger_home))
    monkeypatch.setattr("neura.sessions.publication.MAX_CAPTURES_PER_POLL", 3)
    sessions(store, 2, start=10)
    notices: list = []
    bridge = Bridge(service, OWNER)
    assert publish(store, bridge, open_ledger(ledger_home), notices=notices) == [
        {"uploaded": 2, "skipped": 3, "failed": 0}
    ]
    assert not any(isinstance(notice, CaptureLimitNotice) for notice in notices)


def test_a_watcher_does_not_upload_a_refused_session_again(
    store: Store, service, ledger_home: Path
) -> None:
    """In memory too: a watcher without a ledger stops after one refusal."""
    sessions(store, 1)
    bridge = _bridge_refusing_begin(service, 422, "missing_dependency")
    results = publish(store, bridge, None, reuse_signatures=True, polls=3)
    assert results == [
        {"uploaded": 0, "skipped": 0, "failed": 1},
        {"uploaded": 0, "skipped": 1, "failed": 0},
        {"uploaded": 0, "skipped": 1, "failed": 0},
    ]
    assert bridge.calls["begin"] == 1


# ---------------------------------------------------------------------------
# Refusals are bound to the admission identity of the server that issued them
# ---------------------------------------------------------------------------


def test_a_refusal_is_not_honored_once_the_server_identity_changes(
    store: Store, service, ledger_home: Path
) -> None:
    """A deploy or a rollback: the next server may admit what the last one refused."""
    sessions(store, 1)
    refused = _bridge_refusing_begin(service, 422, "unsupported_schema")
    publish(store, refused, open_ledger(ledger_home))
    [(code, _, server)] = open_ledger(ledger_home).rejections().values()
    assert (code, server) == ("unsupported_schema", SERVER)
    redeployed = Bridge(service, OWNER, admission="7a" * 16)
    assert publish(store, redeployed, open_ledger(ledger_home)) == [
        {"uploaded": 1, "skipped": 0, "failed": 0}
    ]
    assert redeployed.calls["begin"] == 1
    assert open_ledger(ledger_home).rejections() == {}  # confirmed: the refusal is void


def test_a_refusal_is_not_honored_when_the_server_names_no_identity(
    store: Store, service, ledger_home: Path
) -> None:
    """A rollback to a server built before admission identities: no stored verdict."""
    sessions(store, 1)
    publish(store, _bridge_refusing_begin(service, 422, "unsafe_state"), open_ledger(ledger_home))
    assert len(open_ledger(ledger_home).rejections()) == 1
    older = Bridge(service, OWNER, admission=None)
    assert publish(store, older, open_ledger(ledger_home)) == [
        {"uploaded": 1, "skipped": 0, "failed": 0}
    ]


@pytest.mark.parametrize("code", ["incomplete_snapshot", "invalid_snapshot"])
def test_an_older_servers_refusal_is_never_remembered(
    store: Store, service, ledger_home: Path, code: str
) -> None:
    """Version skew: a server without an admission identity (one built before this
    CLI) refuses what it does not understand. Not remembered, so the upgraded server
    gets the capture on the next run."""
    sessions(store, 1)
    old = _bridge_refusing_begin(service, 422, code)
    old.admission = None
    assert publish(store, old, open_ledger(ledger_home)) == [
        {"uploaded": 0, "skipped": 0, "failed": 1}
    ]
    assert open_ledger(ledger_home).rejections() == {}
    upgraded = Bridge(service, OWNER)
    assert publish(store, upgraded, open_ledger(ledger_home)) == [
        {"uploaded": 1, "skipped": 0, "failed": 0}
    ]


def test_invalid_snapshot_from_a_current_server_is_not_remembered(
    store: Store, service, ledger_home: Path
) -> None:
    sessions(store, 1)
    publish(
        store, _bridge_refusing_begin(service, 422, "invalid_snapshot"), open_ledger(ledger_home)
    )
    assert open_ledger(ledger_home).rejections() == {}


def test_a_watcher_reuses_the_learned_identity_within_the_refresh_window(
    store: Store, service, ledger_home: Path, monkeypatch
) -> None:
    sessions(store, 1)
    publish(store, _bridge_refusing_begin(service, 422, "unsafe_state"), open_ledger(ledger_home))
    watcher = Bridge(service, OWNER)
    assert (
        publish(store, watcher, open_ledger(ledger_home), reuse_signatures=True, polls=3)
        == [{"uploaded": 0, "skipped": 1, "failed": 0}] * 3
    )
    assert dict(watcher.calls) == {"exists": 1}
    monkeypatch.setattr("neura.sessions.publication.ADMISSION_REFRESH_SECONDS", 0.0)
    asking = Bridge(service, OWNER)
    publish(store, asking, open_ledger(ledger_home), reuse_signatures=True, polls=2)
    assert dict(asking.calls) == {"exists": 2}


def test_a_stored_refusal_needs_a_well_formed_server_identity(ledger_home: Path) -> None:
    instance = open_ledger(ledger_home)
    for server in ("", "5E" * 16, "5e" * 15, "5e" * 17, None):
        instance.reject(
            fp(1),
            provider="codex",
            external_session_id=sid(1),
            code="unsafe_state",
            server=server,  # type: ignore[arg-type]
        )
    assert instance.rejections() == {}
    instance.reject(
        fp(1), provider="codex", external_session_id=sid(1), code="unsafe_state", server=SERVER
    )
    instance.flush()
    document = json.loads(ledger_file(ledger_home).read_text())
    assert document["rejections_version"] == 2
    # An entry without a server identity (the previous section version) is dropped.
    del document["scopes"][0]["rejected"][0]["server"]
    ledger_file(ledger_home).write_text(json.dumps(document))
    assert open_ledger(ledger_home).rejections() == {}
    document["rejections_version"] = 1
    ledger_file(ledger_home).write_text(json.dumps(document))
    assert open_ledger(ledger_home).rejections() == {}


def test_the_rejection_lifetime_is_a_day_and_invalid_snapshot_is_not_permanent() -> None:
    assert ledger.REJECTION_TTL_SECONDS == 24 * 3600
    assert "invalid_snapshot" not in ledger.PERMANENT_REJECTION_CODES


# ---------------------------------------------------------------------------
# Round 2: a finalize verdict is the worker's, not the reporting API's
# ---------------------------------------------------------------------------


def _refusing_finalize_service():
    from neura.sessions.security import NativeSessionCheck

    class Refusing(NativeSessionCheck):
        def finish(self) -> None:
            super().finish()
            raise SnapshotError("external_history")

    users = AsyncMock()
    users.get_by_id.side_effect = lambda user_id: SimpleNamespace(
        id=user_id, is_active=True, role="member", agent_slot=None, deleted_at=None
    )
    return EmployeeSessionService(
        LedgerRepo(),  # type: ignore[arg-type]
        users,
        Fernet.generate_key().decode("ascii"),
        object_store=FakeStore(),  # type: ignore[arg-type]
        manifest_checker=Refusing,
    )


def test_a_finalize_verdict_is_remembered_under_the_workers_identity(
    store: Store, ledger_home: Path, monkeypatch
) -> None:
    """API-then-worker deploy: an old worker refuses, the new API reports it under its
    own header identity. The refusal is stored under the worker's identity (from the
    failed finalize payload), so it is not honored once the worker's build differs
    from the API's, and honored when they agree."""
    old_worker = "0d" * 16
    monkeypatch.setattr("neura.sessions.service.admission_identity", lambda: old_worker)
    refusing = _refusing_finalize_service()
    sessions(store, 1)
    new_api = Bridge(refusing, OWNER, admission="ae" * 16)
    assert publish(store, new_api, open_ledger(ledger_home)) == [
        {"uploaded": 0, "skipped": 0, "failed": 1}
    ]
    [(code, _, server)] = open_ledger(ledger_home).rejections().values()
    assert (code, server) == ("external_history", old_worker)  # never the header's
    # Worker updated (now the API's build): the old worker's verdict is not honored.
    monkeypatch.setattr("neura.sessions.service.admission_identity", lambda: "ae" * 16)
    updated = Bridge(_refusing_finalize_service(), OWNER, admission="ae" * 16)
    publish(store, updated, open_ledger(ledger_home))
    assert updated.calls["begin"] == 1
    # The new worker's verdict agrees with the API's identity: honored next run.
    quiet = Bridge(_refusing_finalize_service(), OWNER, admission="ae" * 16)
    assert publish(store, quiet, open_ledger(ledger_home)) == [
        {"uploaded": 0, "skipped": 1, "failed": 0}
    ]
    assert quiet.calls["begin"] == 0


def test_a_finalize_verdict_without_a_worker_identity_is_not_remembered(
    store: Store, ledger_home: Path, monkeypatch
) -> None:
    """An older worker records no identity: the failed payload names none."""
    from neura.sessions.repository import FinalizeState

    real = FinalizeState.__init__

    def unnamed(self, *args, **kwargs):
        real(self, *args, **{**kwargs, "admission": None})

    monkeypatch.setattr(FinalizeState, "__init__", unnamed)
    sessions(store, 1)
    publish(store, Bridge(_refusing_finalize_service(), OWNER), open_ledger(ledger_home))
    assert open_ledger(ledger_home).rejections() == {}


def test_a_server_without_an_identity_is_asked_once_then_refusals_are_dropped(
    store: Store, service, ledger_home: Path, monkeypatch
) -> None:
    """Round 2: refusals can never be honored by a server that names no identity, so
    a watcher drops them after one check instead of asking every poll."""
    sessions(store, 2)
    publish(store, _bridge_refusing_begin(service, 422, "unsafe_state"), open_ledger(ledger_home))
    assert len(open_ledger(ledger_home).rejections()) == 2
    monkeypatch.setattr("neura.sessions.publication.ADMISSION_REFRESH_SECONDS", 0.0)
    older = Bridge(service, OWNER, admission=None)
    results = publish(
        store,
        older,
        open_ledger(ledger_home),
        reuse_signatures=True,
        polls=3,
        check_existing=False,  # only the identity check asks the existence route
    )
    assert results[0] == {"uploaded": 2, "skipped": 0, "failed": 0}
    assert older.calls["exists"] == 1  # never again, even with no refresh window


def test_a_failed_identity_check_is_not_repeated_within_the_window(
    store: Store, service, ledger_home: Path
) -> None:
    """Round 2: the check runs at most once per ADMISSION_REFRESH_SECONDS whatever its
    outcome, so a short --interval never hammers the existence route."""
    sessions(store, 1)
    publish(store, _bridge_refusing_begin(service, 422, "unsafe_state"), open_ledger(ledger_home))
    flaky = Bridge(service, OWNER)
    handler = flaky.handler

    def no_answer(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/v2/uploads/exists"):
            flaky.calls["exists"] += 1
            raise httpx.ConnectError("synthetic outage")
        return handler(request)

    flaky.handler = no_answer  # type: ignore[method-assign]
    publish(
        store,
        flaky,
        open_ledger(ledger_home),
        reuse_signatures=True,
        polls=3,
        raise_upgrade_required=False,
        check_existing=False,
    )
    assert flaky.calls["exists"] == 1
