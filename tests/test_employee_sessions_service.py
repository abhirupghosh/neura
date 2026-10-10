"""Disposable native fixtures; no provider processes, network or production reads."""

from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import threading
import time
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import UUID, uuid4

import pytest
from cryptography.fernet import Fernet
from fastapi.encoders import jsonable_encoder

from neura.server.mcp_auth import SCOPE_KEY_AUTH, current_scope_var
from neura.sessions import service as service_module
from neura.sessions.models import GitBinding, NativeArtifact, SessionRecord, SessionSnapshot
from neura.sessions.repository import EmployeeSessionAccessDeniedError
from neura.sessions.security import SnapshotError, decrypt_snapshot, encrypt_snapshot
from neura.sessions.service import EmployeeSessionService, SessionServiceError, _owned_snapshot_id

OWNER = "11111111-1111-4111-8111-111111111111"
RECIPIENT = "22222222-2222-4222-8222-222222222222"
SID = "33333333-3333-4333-8333-333333333333"
NOW = datetime(2026, 10, 7, tzinfo=UTC)


def native_snapshot(*, content: str = "synthetic conversation", complete: bool = True):
    data = (
        json.dumps(
            {
                "type": "user",
                "sessionId": SID,
                "message": {"role": "user", "content": content},
            }
        )
        + "\n"
    ).encode()
    return SessionSnapshot(
        provider="claude",
        external_session_id=SID,
        provider_version="synthetic-v1",
        captured_at=NOW,
        complete=complete,
        source_hostname="synthetic-host",
        source_active=True,
        git=GitBinding(
            repo_url="https://github.com/example/sample.git",
            commit_sha="a" * 40,
            source_cwd="/synthetic/sample",
            dirty=True,
        ),
        artifacts=[
            NativeArtifact(
                path=f"projects/-synthetic-sample/{SID}.jsonl",
                data_base64=base64.b64encode(data).decode("ascii"),
                sha256=hashlib.sha256(data).hexdigest(),
            )
        ],
    )


def record(snapshot: SessionSnapshot, owner: str = OWNER) -> SessionRecord:
    return SessionRecord(
        id=uuid4(),
        owner_user_id=owner,
        snapshot_id=_owned_snapshot_id(owner, snapshot),
        metadata=snapshot.metadata(),
        created_at=NOW,
    )


@pytest.fixture
def service():
    repo = AsyncMock()
    repo.is_verified_employee.return_value = True
    user_repo = AsyncMock()
    user_repo.get_by_id.return_value = SimpleNamespace(
        id=OWNER,
        is_active=True,
        role="member",
        agent_slot=None,
        auth_user_id=None,
    )
    return EmployeeSessionService(repo, user_repo, Fernet.generate_key().decode("ascii"))


@pytest.fixture(autouse=True)
def employee_scope():
    token = current_scope_var.set({SCOPE_KEY_AUTH: {"kind": "user", "user_id": OWNER}})
    yield
    current_scope_var.reset(token)


@pytest.mark.parametrize("action", ["upload", "list_sessions", "get_session", "pull", "prepare"])
async def test_opaque_employee_identity_preserves_authorization_and_owner(service, action):
    actor, owner = "NativeRecipient_AbC0123456789", "NativeOwner_ZyX9876543210"
    snapshot = native_snapshot()
    source = record(snapshot, owner)
    service.repo.store.return_value = record(snapshot, actor)
    service.repo.get.return_value = source
    service.repo.list_records.return_value = [source]
    service.repo.access_snapshot.return_value = (
        source,
        encrypt_snapshot(snapshot, key=service.encryption_key),
    )
    token = current_scope_var.set({SCOPE_KEY_AUTH: {"kind": "user", "user_id": actor}})
    try:
        if action == "upload":
            result = await service.upload(actor, snapshot)
            assert result.owner_user_id == actor
            assert service.repo.store.call_args.args[0] == actor
        elif action == "list_sessions":
            result = await service.list_sessions(actor, owner_user_id=owner)
            assert result["sessions"] == [source]
            assert service.repo.list_records.call_args.kwargs["owner_user_id"] == owner
        elif action == "get_session":
            assert await service.get_session(actor, str(source.id)) == source
        else:
            result = await getattr(service, action)(actor, str(source.id))
            assert result["record"].owner_user_id == owner
            assert result["provenance"]["source_owner_user_id"] == owner
            assert service.repo.access_snapshot.call_args.args[0] == actor
        service.user_repo.get_by_id.assert_awaited_once_with(actor)
        service.repo.is_verified_employee.assert_awaited_once_with(actor, "abhirupghosh.com")
    finally:
        current_scope_var.reset(token)


@pytest.mark.parametrize(
    "auth",
    [
        {"kind": "shared", "user_id": "NativeRecipient_AbC0123456789"},
        {"kind": "user", "user_id": "nativerecipient_AbC0123456789"},
        {
            "kind": "user",
            "user_id": "NativeRecipient_AbC0123456789",
            "identity_link_unverified": True,
        },
    ],
)
async def test_opaque_actor_requires_exact_verified_personal_scope(service, auth):
    token = current_scope_var.set({SCOPE_KEY_AUTH: auth})
    try:
        with pytest.raises(SessionServiceError) as exc:
            await service.upload("NativeRecipient_AbC0123456789", native_snapshot())
        assert exc.value.code == "employee_required"
        service.user_repo.get_by_id.assert_not_awaited()
        service.repo.store.assert_not_awaited()
    finally:
        current_scope_var.reset(token)


@pytest.mark.parametrize("action", ["upload", "pull", "prepare"])
async def test_complete_snapshot_cpu_pipeline_off_loop_and_db_on_loop(service, monkeypatch, action):
    snapshot = native_snapshot()
    expected = record(snapshot)
    ciphertext = encrypt_snapshot(snapshot, key=service.encryption_key)
    loop_thread = threading.get_ident()
    calls = []

    def worker_only(name, operation):
        def checked(*args, **kwargs):
            assert threading.get_ident() != loop_thread, name
            calls.append(name)
            return operation(*args, **kwargs)

        return checked

    for name in [
        "validate_snapshot",
        "encrypt_snapshot",
        "decrypt_snapshot",
        "canonical_repo_identity",
        "_owned_snapshot_id",
    ]:
        monkeypatch.setattr(service_module, name, worker_only(name, getattr(service_module, name)))
    service.provider_validator = worker_only("provider", service.provider_validator)

    async def on_loop(*args, **kwargs):
        assert threading.get_ident() == loop_thread
        assert asyncio.get_running_loop()
        assert current_scope_var.get()[SCOPE_KEY_AUTH]["user_id"] == OWNER
        return expected if action == "upload" else (expected, ciphertext)

    service.repo.store.side_effect = on_loop
    service.repo.access_snapshot.side_effect = on_loop
    original_auth = service._require_employee

    async def auth(actor):
        assert threading.get_ident() == loop_thread
        return await original_auth(actor)

    monkeypatch.setattr(service, "_require_employee", auth)
    if action == "upload":
        assert await service.upload(OWNER, snapshot) == expected
        assert set(calls) == {
            "validate_snapshot",
            "provider",
            "encrypt_snapshot",
            "canonical_repo_identity",
            "_owned_snapshot_id",
        }
    else:
        assert (await getattr(service, action)(OWNER, str(expected.id)))["record"] == expected
        assert set(calls) == {
            "validate_snapshot",
            "provider",
            "decrypt_snapshot",
            "_owned_snapshot_id",
        }


async def test_snapshot_workers_bound_concurrency(service):
    lock = threading.Lock()
    active = peak = 0

    def provider(value):
        nonlocal active, peak
        with lock:
            active += 1
            peak = max(peak, active)
        try:
            time.sleep(0.08)
            return value
        finally:
            with lock:
                active -= 1

    service.provider_validator = provider
    snapshot = native_snapshot()
    expected = record(snapshot)
    service.repo.store.return_value = expected
    service.repo.access_snapshot.return_value = (
        expected,
        encrypt_snapshot(snapshot, key=service.encryption_key),
    )
    await asyncio.gather(
        service.upload(OWNER, snapshot),
        service.pull(OWNER, str(expected.id)),
        service.prepare(OWNER, str(expected.id)),
        service.upload(OWNER, snapshot),
        service.pull(OWNER, str(expected.id)),
    )
    assert peak == 2
    assert active == 0


async def test_cancelled_requests_hold_permits_until_threads_finish(service):
    loop = asyncio.get_running_loop()
    unhandled = []
    previous_handler = loop.get_exception_handler()
    loop.set_exception_handler(lambda loop, context: unhandled.append(context))
    release = threading.Event()
    started = threading.Event()
    lock = threading.Lock()
    calls = 0

    def provider(value):
        nonlocal calls
        with lock:
            calls += 1
            if calls == 2:
                started.set()
        if not release.wait(2):
            raise AssertionError("Synthetic worker was not released")
        raise SnapshotError("invalid_snapshot")

    service.provider_validator = provider
    tasks = [asyncio.create_task(service.upload(OWNER, native_snapshot())) for _ in range(2)]
    try:
        assert await asyncio.to_thread(started.wait, 1)
        for task in tasks:
            task.cancel()
        results = await asyncio.gather(*tasks, return_exceptions=True)
        assert all(isinstance(result, asyncio.CancelledError) for result in results)
        queued = asyncio.create_task(service.upload(OWNER, native_snapshot()))
        tasks.append(queued)
        await asyncio.sleep(0.05)
        assert calls == 2 and not queued.done()
        service.repo.store.assert_not_called()
        release.set()
        with pytest.raises(SnapshotError, match="Invalid"):
            await queued
        assert calls == 3
        await asyncio.sleep(0)
        assert not unhandled
    finally:
        release.set()
        await asyncio.gather(*tasks, return_exceptions=True)
        loop.set_exception_handler(previous_handler)


async def test_queued_cancelled_request_never_starts_cpu_work(service):
    release = threading.Event()
    started = threading.Event()
    calls = 0
    lock = threading.Lock()

    def provider(value):
        nonlocal calls
        with lock:
            calls += 1
            if calls == 2:
                started.set()
        assert release.wait(2)
        return value

    service.provider_validator = provider
    tasks = [asyncio.create_task(service.upload(OWNER, native_snapshot())) for _ in range(2)]
    try:
        assert await asyncio.to_thread(started.wait, 1)
        queued = asyncio.create_task(service.upload(OWNER, native_snapshot()))
        tasks.append(queued)
        await asyncio.sleep(0)
        queued.cancel()
        with pytest.raises(asyncio.CancelledError):
            await queued
        release.set()
        await asyncio.gather(*tasks[:2])
        assert calls == 2
    finally:
        release.set()
        await asyncio.gather(*tasks, return_exceptions=True)


@pytest.mark.parametrize("action", ["upload", "pull", "prepare"])
async def test_near_file_limit_snapshot_keeps_heartbeat_and_discovery_responsive(service, action):
    from neura.sessions.providers import validate_provider_snapshot

    snapshot = native_snapshot(content="synthetic " * 100_000)
    rows = [
        {
            "type": role,
            "sessionId": SID,
            "uuid": str(UUID(int=index + 1)),
            "parentUuid": None if index == 0 else str(UUID(int=index)),
            "cwd": snapshot.git.source_cwd,
            "version": "2.1.293",
            "timestamp": NOW.isoformat(),
            "isSidechain": False,
            "userType": "external",
            "message": {"role": role, "content": "synthetic " * 100_000}
            if role == "user"
            else {
                "role": "assistant",
                "id": "msg_synthetic",
                "type": "message",
                "model": "claude-sonnet-4-6",
                "stop_reason": "end_turn",
                "stop_sequence": None,
                "usage": {"input_tokens": 12, "output_tokens": 8},
                "content": [{"type": "text", "text": "Synthetic assistant history."}],
            },
        }
        for index, role in enumerate(("user", "assistant"))
    ]
    data = b"".join((json.dumps(row) + "\n").encode() for row in rows)
    assert 1_000_000 < len(data) < 1024 * 1024
    snapshot = snapshot.model_copy(
        update={
            "provider_version": "2.1.293",
            "artifacts": (
                NativeArtifact(
                    path=snapshot.artifacts[0].path,
                    data_base64=base64.b64encode(data).decode("ascii"),
                    sha256=hashlib.sha256(data).hexdigest(),
                ),
            ),
        }
    )
    service.provider_validator = validate_provider_snapshot
    expected = record(snapshot)
    service.repo.store.return_value = expected
    service.repo.list_records.return_value = []
    if action != "upload":
        service.repo.access_snapshot.return_value = (
            expected,
            encrypt_snapshot(snapshot, key=service.encryption_key),
        )
    loop = asyncio.get_running_loop()
    delays = []
    task = asyncio.create_task(
        service.upload(OWNER, snapshot)
        if action == "upload"
        else getattr(service, action)(OWNER, str(expected.id))
    )
    try:
        while not task.done():
            start = loop.time()
            await asyncio.sleep(0.01)
            assert (await service.list_sessions(OWNER))["sessions"] == []
            delays.append(loop.time() - start)
        await task
        assert max(delays) < 0.5
    finally:
        await asyncio.gather(task, return_exceptions=True)


async def test_upload_encrypted_with_authenticated_owner_and_no_native_metadata(service):
    snapshot = native_snapshot()
    expected = record(snapshot)
    service.repo.store.return_value = expected
    assert await service.upload(OWNER, snapshot) == expected
    args, kwargs = service.repo.store.call_args
    assert args == (OWNER,)
    assert kwargs["snapshot_id"] == expected.snapshot_id
    assert kwargs["repository_identity"] == "github.com/example/sample"
    assert decrypt_snapshot(kwargs["ciphertext"], key=service.encryption_key) == snapshot
    assert b"synthetic conversation" not in kwargs["ciphertext"]
    assert "artifacts" not in kwargs["metadata"].model_dump()
    assert "data_base64" not in json.dumps(jsonable_encoder(expected))


async def test_owner_bound_idempotency_and_full_snapshot_hash(service):
    stored = {}

    async def store(actor, **kwargs):
        key = actor, kwargs["snapshot_id"]
        if key not in stored:
            stored[key] = SessionRecord(
                id=uuid4(),
                owner_user_id=actor,
                snapshot_id=key[1],
                metadata=kwargs["metadata"],
                created_at=NOW,
            )
        return stored[key]

    service.repo.store.side_effect = store
    snapshot = native_snapshot()
    first = await service.upload(OWNER, snapshot)
    assert await service.upload(OWNER, snapshot) == first
    assert (
        await service.upload(OWNER, native_snapshot(content="different native bytes"))
    ).id != first.id
    current_scope_var.set({SCOPE_KEY_AUTH: {"kind": "user", "user_id": RECIPIENT}})
    other = await service.upload(RECIPIENT, snapshot)
    assert other.owner_user_id == RECIPIENT
    assert other.snapshot_id != first.snapshot_id and other.id != first.id
    assert len(stored) == 3


@pytest.mark.parametrize(
    "scope",
    [
        None,
        {},
        {SCOPE_KEY_AUTH: {"kind": "shared"}},
        {SCOPE_KEY_AUTH: {"kind": "user", "user_id": RECIPIENT}},
        {SCOPE_KEY_AUTH: {"kind": "user", "user_id": OWNER, "identity_link_unverified": True}},
    ],
)
async def test_denies_unauthenticated_shared_unverified_or_forged_actor(service, scope):
    current_scope_var.set(scope)
    with pytest.raises(SessionServiceError) as exc:
        await service.upload(OWNER, native_snapshot())
    assert exc.value.code == "employee_required"
    service.repo.store.assert_not_called()


@pytest.mark.parametrize(
    "user",
    [
        None,
        {"is_active": False},
        {"is_active": True, "role": "agent"},
        {"is_active": True, "agent_slot": "service"},
        {"is_active": True, "deleted_at": NOW},
    ],
)
async def test_rechecks_current_user_including_deleted_and_agent(service, user):
    service.user_repo.get_by_id.return_value = user
    with pytest.raises(SessionServiceError, match="verified active employee"):
        await service.list_sessions(OWNER)
    service.repo.list_records.assert_not_called()


async def test_noncompany_employee_and_midtransaction_revocation_deny(service):
    service.repo.is_verified_employee.return_value = False
    with pytest.raises(SessionServiceError):
        await service.get_session(OWNER, str(uuid4()))
    service.repo.is_verified_employee.return_value = True
    service.repo.store.side_effect = EmployeeSessionAccessDeniedError
    with pytest.raises(SessionServiceError):
        await service.upload(OWNER, native_snapshot())


@pytest.mark.parametrize("key", ["", "invalid"])
async def test_key_missing_or_invalid_fails_closed_even_with_environment_key(
    service, monkeypatch, key
):
    monkeypatch.setenv("SESSION_STATE_ENCRYPTION_KEY", Fernet.generate_key().decode("ascii"))
    service.encryption_key = key
    with pytest.raises(SnapshotError) as exc:
        await service.upload(OWNER, native_snapshot())
    assert exc.value.code == "encryption_unavailable"
    service.repo.store.assert_not_called()


@pytest.mark.parametrize(
    "mutation,code",
    [
        ({"complete": False}, "incomplete_snapshot"),
        ({"schema_version": 2}, "invalid_snapshot"),
        ({"artifacts": []}, "incomplete_snapshot"),
        ({"owner_user_id": OWNER}, "invalid_snapshot"),
    ],
)
async def test_server_revalidates_untrusted_snapshot_envelope(service, mutation, code):
    payload = native_snapshot().model_dump(mode="json") | mutation
    with pytest.raises(SnapshotError) as exc:
        await service.upload(OWNER, payload)
    assert exc.value.code == code
    service.repo.store.assert_not_called()


async def test_credentials_rejected_not_redacted_and_error_safe(service):
    # Synthetic detector fixture, not a real credential.
    marker = "ghp_" + "X" * 36
    with pytest.raises(SnapshotError) as exc:
        await service.upload(OWNER, native_snapshot(content=marker))
    assert exc.value.code == "secret_detected" and marker not in str(exc.value)
    service.repo.store.assert_not_called()


@pytest.mark.parametrize(
    "change,code",
    [
        ({"path": "../auth.json"}, "unsafe_path"),
        ({"path": "projects/-synthetic-sample/auth.json"}, "unsafe_path"),
        ({"sha256": "0" * 64}, "integrity_mismatch"),
    ],
)
async def test_path_and_artifact_integrity_revalidated_on_server(service, change, code):
    payload = native_snapshot().model_dump(mode="json")
    payload["artifacts"][0].update(change)
    with pytest.raises(SnapshotError) as exc:
        await service.upload(OWNER, payload)
    assert exc.value.code == code
    service.repo.store.assert_not_called()


async def test_provider_adapter_runs_and_cannot_transform_native_state(service):
    snapshot = native_snapshot()
    service.provider_validator = lambda value: value.model_copy(update={"source_active": False})
    with pytest.raises(SnapshotError, match="Invalid session snapshot"):
        await service.upload(OWNER, snapshot)
    service.repo.store.assert_not_called()


async def test_pull_other_employee_snapshot_preserves_native_bytes_and_provenance(service):
    snapshot = native_snapshot()
    source = record(snapshot, RECIPIENT)
    service.repo.access_snapshot.return_value = (
        source,
        encrypt_snapshot(snapshot, key=service.encryption_key),
    )
    pulled = await service.pull(OWNER, str(source.id))
    assert pulled["snapshot"] == snapshot
    assert pulled["record"] == source
    assert pulled["provenance"]["source_owner_user_id"] == RECIPIENT
    assert pulled["provenance"]["source_session_id"] == SID
    assert service.repo.access_snapshot.call_args.kwargs["action"] == "pull"
    assert (
        jsonable_encoder(pulled)["snapshot"]["artifacts"][0]["sha256"]
        == snapshot.artifacts[0].sha256
    )


async def test_corrupt_ciphertext_and_record_provenance_fail_closed(service):
    snapshot = native_snapshot()
    source = record(snapshot)
    service.repo.access_snapshot.return_value = (source, b"invalid-ciphertext")
    with pytest.raises(SnapshotError) as exc:
        await service.pull(OWNER, str(source.id))
    assert exc.value.code == "invalid_ciphertext"
    service.repo.access_snapshot.return_value = (
        source.model_copy(update={"snapshot_id": "0" * 64}),
        encrypt_snapshot(snapshot, key=service.encryption_key),
    )
    with pytest.raises(SessionServiceError) as exc:
        await service.pull(OWNER, str(source.id))
    assert exc.value.code == "integrity_mismatch"


@pytest.mark.parametrize("hosted", [False, True])
async def test_prepare_never_executes_and_clearly_labels_native_or_same_hosted(service, hosted):
    snapshot = native_snapshot()
    if hosted:
        snapshot = snapshot.model_copy(update={"provider": "devin", "git": None, "artifacts": ()})
    source = record(snapshot)
    service.repo.access_snapshot.return_value = (
        source,
        encrypt_snapshot(snapshot, key=service.encryption_key),
    )
    plan = await service.prepare(OWNER, str(source.id))
    assert "snapshot" not in plan and "data_base64" not in json.dumps(jsonable_encoder(plan))
    assert plan["mode"] == ("same_hosted" if hosted else "fork")
    assert plan["requires_local_confirmation"] is not hosted
    assert plan["requires_recipient_authorization"] is hosted
    assert service.repo.access_snapshot.call_args.kwargs["action"] == "prepare"
    if hosted:
        assert plan["launch_plan"].argv == () and plan["launch_plan"].env == {}
        assert "SAME-HOSTED-SESSION" in plan["warnings"][0]
    else:
        assert plan["launch_plan"] is None


async def test_bounded_discovery_metadata_filters_and_keyset_cursor(service):
    source = record(native_snapshot())
    service.repo.list_records.return_value = [source]
    result = await service.list_sessions(
        OWNER,
        repository="git@github.com:example/sample.git",
        provider="claude",
        owner_user_id=RECIPIENT,
        text="synthetic",
        limit=1,
    )
    assert result["sessions"] == [source] and result["next_cursor"]
    assert "artifacts" not in json.dumps(jsonable_encoder(result))
    kwargs = service.repo.list_records.call_args.kwargs
    assert kwargs["repository_identity"] == "github.com/example/sample"
    assert kwargs["owner_user_id"] == RECIPIENT
    await service.list_sessions(OWNER, limit=1, cursor=result["next_cursor"])
    assert service.repo.list_records.call_args.kwargs["before"] == (NOW, source.id)


@pytest.mark.parametrize(
    "filters",
    [
        {"limit": 0},
        {"limit": 101},
        {"limit": True},
        {"provider": "unknown"},
        {"text": "x" * 257},
        {"owner_user_id": "invalid/id"},
        {"cursor": "not-base64"},
    ],
)
async def test_invalid_discovery_filters_are_safe(service, filters):
    with pytest.raises(SessionServiceError) as exc:
        await service.list_sessions(OWNER, **filters)
    assert exc.value.code == "invalid_filters"
    service.repo.list_records.assert_not_called()
