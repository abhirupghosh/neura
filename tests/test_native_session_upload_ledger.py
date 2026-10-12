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
from neura.sessions.wire import CURRENT_WIRE, WIRE_HEADER
from tests._session_capture_helpers import Store, claude
from tests._session_capture_helpers import store as capture_store
from tests.test_native_session_object_transport import FakeRepo, FakeStore

store = capture_store
TOKEN = "personal-fixture-token"
API = client_module.DEFAULT_API_URL
OWNER = "Owner_AbC0123456789"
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
    counting calls per route. ``exists_route=False`` is a server that predates it."""

    def __init__(self, service: EmployeeSessionService, actor: str, *, exists_route=True):
        self.service = service
        self.actor = actor
        self.exists_route = exists_route
        self.calls: Counter[str] = Counter()

    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self.handler)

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
