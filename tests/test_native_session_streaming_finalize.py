"""Streaming, asynchronous finalize of version-two native snapshots.

Plaintext never touches disk, each object is streamed once through the canonical
streaming validator with bounded memory, storage trouble is never mistaken for bad
content, and finalize is an idempotent claim + job + poll. Synthetic fixtures only;
in-memory repository/store.
"""

from __future__ import annotations

import asyncio
import builtins
import io
import json
import os
import tracemalloc
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock
from uuid import UUID

import pytest
from cryptography.fernet import Fernet

from neura.queue.jobs.native_session_finalize import (
    FINALIZE_JOB_TIMEOUT_SEC,
    process_native_session_finalize,
)
from neura.server.mcp_auth import current_scope_var
from neura.sessions import client as client_module
from neura.sessions import envelope
from neura.sessions.object_store import artifact_key
from neura.sessions.repository import FINALIZE_LEASE_SECONDS
from neura.sessions.security import (
    MAX_RECORD_BYTES,
    NativeSessionCheck,
    SnapshotError,
    validate_manifest,
)
from neura.sessions.service import EmployeeSessionService, SessionServiceError
from neura.sessions.streaming import ObjectFiles
from tests.test_native_session_object_transport import (
    OWNER,
    PRIMARY,
    SID,
    FakeRepo,
    FakeStore,
    as_actor,
    http_bridge,
    manifest_for,
    primary_bytes,
    spool,
    tool_result,
)

MIB = 1024 * 1024


class CountingStore(FakeStore):
    def __init__(self) -> None:
        super().__init__()
        self.reads: list[str] = []
        self.fail_on_read: int | None = None  # 1-based read number that raises
        self.fail_after_pieces: int | None = None  # raise after this many pieces

    async def iter_object(self, key: str):
        self.reads.append(key)
        if self.fail_on_read is not None and len(self.reads) == self.fail_on_read:
            raise ConnectionError("synthetic storage outage")
        count = 0
        async for piece in super().iter_object(key):
            if self.fail_after_pieces is not None and count == self.fail_after_pieces:
                raise ConnectionError("synthetic storage outage mid-object")
            count += 1
            yield piece


def make_service(*, manifest_checker=NativeSessionCheck, dispatcher=None):
    users = AsyncMock()
    users.get_by_id.side_effect = lambda user_id: SimpleNamespace(
        id=user_id, is_active=True, role="member", agent_slot=None, deleted_at=None
    )
    return EmployeeSessionService(
        FakeRepo(),  # type: ignore[arg-type]
        users,
        Fernet.generate_key().decode("ascii"),
        object_store=CountingStore(),  # type: ignore[arg-type]
        manifest_checker=manifest_checker,
        finalize_dispatcher=dispatcher,
    )


@pytest.fixture(autouse=True)
def client_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("NEURA_API_TOKEN", "personal-fixture-token")
    # Synthetic fixtures are not real provider versions/shapes; keep foundation checks only.
    import neura.sessions.providers as providers

    monkeypatch.setattr(providers, "validate_provider_files", lambda m, f: validate_manifest(m, f))


@pytest.fixture(autouse=True)
def owner_scope():
    token = as_actor(OWNER)
    yield
    current_scope_var.reset(token)


def big_primary(target_bytes: int) -> bytes:
    """A valid synthetic Claude transcript of roughly ``target_bytes``."""
    filler = (json.dumps({"type": "summary", "summary": "s" * 4000}) + "\n").encode()
    return primary_bytes() + filler * max(1, target_bytes // len(filler))


async def staged(service: EmployeeSessionService, files: dict[str, bytes]) -> str:
    """begin_upload, store each client-encrypted object, complete each artifact."""
    manifest = manifest_for(files)
    started = await service.begin_upload(OWNER, manifest.model_dump(mode="json"))
    upload_id, key = started["upload_id"], envelope.decode_data_key(started["data_key"])
    for index, ref in enumerate(manifest.artifacts):
        data = files[ref.path]
        service.object_store.objects[artifact_key(OWNER, upload_id, index)] = b"".join(  # type: ignore[union-attr]
            envelope.encrypt_stream(
                io.BytesIO(data),
                len(data),
                data_key=key,
                upload_id=upload_id,
                index=index,
                path=ref.path,
            )
        )
        await service.complete_artifact(OWNER, upload_id, index)
    service.object_store.reads.clear()  # type: ignore[union-attr]
    return upload_id


# ---------------------------------------------------------------------------
# ObjectFiles: stream-only, verified view for the canonical streaming validator
# ---------------------------------------------------------------------------


def object_view(service: EmployeeSessionService, upload_id: str, files: dict[str, bytes]):
    upload = service.repo.uploads[UUID(upload_id)]  # type: ignore[attr-defined]
    return ObjectFiles(
        service.object_store,
        asyncio.get_running_loop(),
        owner_user_id=OWNER,
        upload_id=UUID(upload_id),
        data_key=envelope.unwrap_data_key(upload["wrapped"], key=service.encryption_key),
        artifacts=manifest_for(files).artifacts,
    )


async def test_object_files_membership_and_iteration_never_download() -> None:
    service = make_service()
    files = {PRIMARY: primary_bytes(), tool_result(0): b"result"}
    upload_id = await staged(service, files)
    view = object_view(service, upload_id, files)
    assert PRIMARY in view and "projects/other.jsonl" not in view and 5 not in view
    assert list(view) == list(files) and len(view) == 2
    assert service.object_store.reads == []  # type: ignore[union-attr]
    data = await asyncio.get_running_loop().run_in_executor(
        None, lambda: b"".join(view.chunks(PRIMARY))
    )
    assert data == files[PRIMARY]
    with pytest.raises(KeyError):
        view.chunks("projects/other.jsonl")
    with pytest.raises(KeyError):
        view["projects/other.jsonl"]


async def test_object_files_refuse_whole_file_reads() -> None:
    service = make_service()
    files = {PRIMARY: primary_bytes()}
    upload_id = await staged(service, files)
    view = object_view(service, upload_id, files)
    with pytest.raises(NotImplementedError):
        view[PRIMARY]
    assert service.object_store.reads == []  # type: ignore[union-attr]


async def test_object_files_close_releases_an_abandoned_stream() -> None:
    service = make_service()
    files = {PRIMARY: big_primary(3 * MIB)}
    upload_id = await staged(service, files)
    view = object_view(service, upload_id, files)
    closed: list[bool] = []
    real_iter = service.object_store.iter_object  # type: ignore[union-attr]

    async def tracking(key: str):
        try:
            async for piece in real_iter(key):
                yield piece
        finally:
            closed.append(True)

    service.object_store.iter_object = tracking  # type: ignore[union-attr,method-assign]

    def consume_one_then_close() -> None:
        next(iter(view.chunks(PRIMARY)))
        view.close()

    await asyncio.get_running_loop().run_in_executor(None, consume_one_then_close)
    assert closed == [True]


# ---------------------------------------------------------------------------
# Finalize: in memory, one streaming pass, canonical, fail-closed, classified
# ---------------------------------------------------------------------------


async def test_finalize_never_writes_plaintext_to_disk(monkeypatch) -> None:
    service = make_service()
    files = {PRIMARY: big_primary(3 * MIB), tool_result(0): b"tool output"}
    upload_id = await staged(service, files)
    writes: list[Any] = []
    real_os_open, real_open = os.open, builtins.open

    def guarded_os_open(path, flags, *args, **kwargs):
        if flags & (os.O_WRONLY | os.O_RDWR | os.O_CREAT):
            writes.append(path)
        return real_os_open(path, flags, *args, **kwargs)

    def guarded_open(file, mode="r", *args, **kwargs):
        if any(flag in mode for flag in "wax+"):
            writes.append(file)
        return real_open(file, mode, *args, **kwargs)

    monkeypatch.setattr(os, "open", guarded_os_open)
    monkeypatch.setattr(builtins, "open", guarded_open)
    monkeypatch.setattr("tempfile.mkdtemp", lambda *a, **k: pytest.fail("temp dir created"))
    result = await service.request_finalize(OWNER, upload_id)
    assert result["status"] == "finalized"
    assert writes == []


async def test_finalize_downloads_each_object_exactly_once() -> None:
    service = make_service()
    files = {
        PRIMARY: big_primary(18 * MIB),
        tool_result(0): b"small",
        tool_result(1): b"also small",
    }
    upload_id = await staged(service, files)
    result = await service.request_finalize(OWNER, upload_id)
    assert result["status"] == "finalized"
    reads = service.object_store.reads  # type: ignore[union-attr]
    assert sorted(reads) == sorted(artifact_key(OWNER, upload_id, i) for i in range(3))


async def test_finalize_memory_is_independent_of_artifact_size() -> None:
    peaks = []
    for size in (8 * MIB, 32 * MIB):
        service = make_service()
        upload_id = await staged(service, {PRIMARY: big_primary(size)})
        tracemalloc.start()
        try:
            result = await service.request_finalize(OWNER, upload_id)
            _, peak = tracemalloc.get_traced_memory()
        finally:
            tracemalloc.stop()
        assert result["status"] == "finalized"
        peaks.append(peak)
    # One ciphertext piece, one decrypted chunk and one record: a few MiB at most,
    # and a 4x larger artifact must not raise the peak materially.
    assert max(peaks) < 8 * MIB, peaks
    assert peaks[1] < peaks[0] + 2 * MIB, peaks


async def test_finalize_streams_verified_plaintext_through_the_checker() -> None:
    fed: dict[str, bytearray] = {}

    class Spy(NativeSessionCheck):
        def feed(self, path, chunk):
            fed.setdefault(path, bytearray()).extend(chunk)
            super().feed(path, chunk)

    service = make_service(manifest_checker=Spy)
    files = {PRIMARY: primary_bytes(), tool_result(0): b"x"}
    upload_id = await staged(service, files)
    assert (await service.request_finalize(OWNER, upload_id))["status"] == "finalized"
    assert {path: bytes(data) for path, data in fed.items()} == files


async def test_checker_that_is_not_a_security_check_is_refused() -> None:
    class Bypass:
        def __init__(self, metadata, paths) -> None:
            pass

    service = make_service(manifest_checker=Bypass)
    upload_id = await staged(service, {PRIMARY: primary_bytes()})
    result = await service.request_finalize(OWNER, upload_id)
    assert (result["status"], result["code"]) == ("failed", "invalid_snapshot")


def test_production_wiring_uses_the_provider_streaming_check() -> None:
    from neura.sessions.providers import ProviderSessionCheck
    from neura.sessions.service import build_employee_session_service

    settings = SimpleNamespace(
        SESSION_STATE_ENCRYPTION_KEY="", IDENTITY_EMAIL_DOMAIN="abhirupghosh.com"
    )
    service = build_employee_session_service(settings, db_pool=None, user_repo=AsyncMock())
    assert service.manifest_checker is ProviderSessionCheck


async def test_oversized_record_is_rejected_by_finalize() -> None:
    service = make_service()
    huge = b'{"type":"summary","summary":"' + b"x" * MAX_RECORD_BYTES + b'"}\n'
    upload_id = await staged(service, {PRIMARY: primary_bytes() + huge})
    result = await service.request_finalize(OWNER, upload_id)
    assert (result["status"], result["code"]) == ("failed", "payload_too_large")


@pytest.mark.parametrize("fail_on_read", [1, 2])
async def test_storage_outage_is_transient_not_content(fail_on_read: int) -> None:
    service = make_service()
    files = {PRIMARY: big_primary(2 * MIB), tool_result(0): b"x"}
    upload_id = await staged(service, files)
    service.object_store.fail_on_read = fail_on_read  # type: ignore[union-attr]
    result = await service.request_finalize(OWNER, upload_id)
    assert result == {
        "status": "pending",
        "upload_id": upload_id,
        "retry_code": "object_storage_unavailable",
    }
    assert service.repo.released == [  # type: ignore[attr-defined]
        (UUID(upload_id), "object_storage_unavailable")
    ]
    assert service.repo.expired == []  # type: ignore[attr-defined]
    # The owner simply asks again once storage recovers.
    service.object_store.fail_on_read = None  # type: ignore[union-attr]
    assert (await service.request_finalize(OWNER, upload_id))["status"] == "finalized"


async def test_storage_outage_mid_object_is_transient_not_content() -> None:
    service = make_service()
    upload_id = await staged(service, {PRIMARY: big_primary(2 * MIB)})
    service.object_store.fail_after_pieces = 3  # type: ignore[union-attr]
    result = await service.request_finalize(OWNER, upload_id)
    assert (result["status"], result["retry_code"]) == ("pending", "object_storage_unavailable")
    assert service.repo.expired == []  # type: ignore[attr-defined]


async def test_object_replaced_after_complete_fails_closed_and_is_retired() -> None:
    service = make_service()
    upload_id = await staged(service, {PRIMARY: primary_bytes()})
    key = artifact_key(OWNER, upload_id, 0)
    blob = service.object_store.objects[key]  # type: ignore[union-attr]
    service.object_store.objects[key] = blob[:-1] + bytes([blob[-1] ^ 1])  # type: ignore[union-attr]
    result = await service.request_finalize(OWNER, upload_id)
    assert result["status"] == "failed" and result["code"] == "integrity_mismatch"
    assert service.repo.expired == [UUID(upload_id)]  # type: ignore[attr-defined]
    assert not service.repo.records  # type: ignore[attr-defined]
    # Idempotent: asking again reports the same verdict without another job.
    again = await service.request_finalize(OWNER, upload_id)
    assert again["code"] == "integrity_mismatch"
    assert service.repo.claims == [UUID(upload_id)]  # type: ignore[attr-defined]


async def test_invalid_content_is_rejected_by_finalize_and_retired() -> None:
    service = make_service()
    bad = b'{"type":"user","sessionId":"' + SID.encode() + b'","message":{},"hooks":{"a":1}}\n'
    upload_id = await staged(service, {PRIMARY: bad})
    result = await service.request_finalize(OWNER, upload_id)
    assert (result["status"], result["code"]) == ("failed", "unsafe_state")
    assert service.repo.expired == [UUID(upload_id)]  # type: ignore[attr-defined]


async def test_missing_object_after_verification_fails_as_incomplete() -> None:
    service = make_service()
    upload_id = await staged(service, {PRIMARY: primary_bytes()})
    service.object_store.objects.clear()  # type: ignore[union-attr]
    result = await service.request_finalize(OWNER, upload_id)
    assert (result["status"], result["code"]) == ("failed", "upload_incomplete")


async def test_missing_worker_key_releases_instead_of_failing() -> None:
    service = make_service()
    upload_id = await staged(service, {PRIMARY: primary_bytes()})
    service.encryption_key = ""
    result = await service.request_finalize(OWNER, upload_id)
    # The key code (not finalize_unavailable) keeps cleanup away from the objects.
    assert result["status"] == "pending" and result["retry_code"] == "encryption_unavailable"


async def test_wrong_worker_key_releases_instead_of_failing() -> None:
    service = make_service()
    upload_id = await staged(service, {PRIMARY: primary_bytes()})
    service.encryption_key = Fernet.generate_key().decode("ascii")  # valid, but not ours
    result = await service.request_finalize(OWNER, upload_id)
    assert result["status"] == "pending" and result["retry_code"] == "encryption_unavailable"
    assert service.repo.expired == []  # type: ignore[attr-defined]


@pytest.mark.parametrize("api_key", ["original", "worker"])
async def test_key_held_upload_resumes_only_if_the_api_key_can_unwrap_it(api_key: str) -> None:
    """Fixing the worker resumes the held upload; aligning the API to the worker's key
    instead means nothing can ever unwrap it, so it is released and a fresh upload
    starts (it is never resumed forever)."""
    service = make_service()
    files = {PRIMARY: primary_bytes()}
    original = service.encryption_key
    upload_id = await staged(service, files)
    worker = Fernet.generate_key().decode("ascii")
    service.encryption_key = worker
    held = await service.request_finalize(OWNER, upload_id)
    assert held["retry_code"] == "encryption_unavailable"
    service.encryption_key = original if api_key == "original" else worker
    resumed = await service.begin_upload(OWNER, manifest_for(files).model_dump(mode="json"))
    if api_key == "original":
        assert resumed == {"status": "finalizing", "upload_id": upload_id}
    else:
        assert resumed["status"] == "pending" and resumed["upload_id"] != upload_id
        assert service.repo.uploads[UUID(upload_id)]["error"] == "finalize_unavailable"  # type: ignore[attr-defined]


async def test_stale_job_cannot_release_or_finalize_a_newer_claim() -> None:
    dispatched: list[str | None] = []

    async def dispatch(upload_id: str, owner: str, claim: str | None) -> None:
        dispatched.append(claim)

    service = make_service(dispatcher=dispatch)
    upload_id = await staged(service, {PRIMARY: primary_bytes()})
    await service.request_finalize(OWNER, upload_id)
    row = service.repo.uploads[UUID(upload_id)]  # type: ignore[attr-defined]
    row["lease_free"] = True  # the first claim's lease lapsed
    await service.request_finalize(OWNER, upload_id)
    stale, fresh = dispatched
    assert stale != fresh
    # The stale job's transient outcome must not hand the fresh claim back.
    await service.repo.release_finalize(  # type: ignore[attr-defined]
        OWNER, UUID(upload_id), "object_storage_unavailable", claim=datetime.fromisoformat(stale)
    )
    assert row["status"] == "finalizing"
    assert await service.run_finalize(OWNER, upload_id, claim=stale) == "skipped"
    assert await service.run_finalize(OWNER, upload_id, claim=fresh) == "finalized"


# ---------------------------------------------------------------------------
# Async claim + job + poll
# ---------------------------------------------------------------------------


async def test_async_finalize_claims_once_dispatches_and_polls() -> None:
    dispatched: list[tuple[str, str]] = []

    async def dispatch(upload_id: str, owner: str, claim: str | None) -> None:
        dispatched.append((upload_id, owner, claim))

    service = make_service(dispatcher=dispatch)
    upload_id = await staged(service, {PRIMARY: primary_bytes()})
    first = await service.request_finalize(OWNER, upload_id)
    assert first == {"status": "finalizing", "upload_id": upload_id, "poll_after_seconds": 2}
    # A timed-out client asking again never starts a second job.
    assert (await service.request_finalize(OWNER, upload_id))["status"] == "finalizing"
    assert [entry[:2] for entry in dispatched] == [(upload_id, OWNER)]
    claim = dispatched[0][2]
    assert isinstance(claim, str)
    assert (await service.finalize_status(OWNER, upload_id))["status"] == "finalizing"
    # The worker job (arq entry point) does the work, outside any request scope.
    token = current_scope_var.set({})
    try:
        ctx = {"employee_sessions_service": service}
        # A job carrying another claim's token can never act on this claim.
        assert await process_native_session_finalize(
            ctx, upload_id=upload_id, owner_user_id=OWNER, claim="2026-10-07T00:00:00+00:00"
        ) == {"status": "skipped"}
        assert await process_native_session_finalize(
            ctx, upload_id=upload_id, owner_user_id=OWNER, claim=claim
        ) == {"status": "finalized"}
        # A duplicate delivery is a no-op.
        assert await process_native_session_finalize(
            ctx, upload_id=upload_id, owner_user_id=OWNER, claim=claim
        ) == {"status": "skipped"}
    finally:
        current_scope_var.reset(token)
    done = await service.finalize_status(OWNER, upload_id)
    assert done["status"] == "finalized" and done["record"].snapshot_id
    assert len(service.repo.records) == 1  # type: ignore[attr-defined]
    # Re-uploading the same snapshot dedups without moving bytes.
    manifest = manifest_for({PRIMARY: primary_bytes()}).model_dump(mode="json")
    assert (await service.begin_upload(OWNER, manifest))["status"] == "exists"


async def test_begin_upload_resumes_an_in_flight_finalize() -> None:
    async def dispatch(upload_id: str, owner: str, claim: str | None) -> None:
        return None

    service = make_service(dispatcher=dispatch)
    files = {PRIMARY: primary_bytes()}
    upload_id = await staged(service, files)
    await service.request_finalize(OWNER, upload_id)
    resumed = await service.begin_upload(OWNER, manifest_for(files).model_dump(mode="json"))
    assert resumed == {"status": "finalizing", "upload_id": upload_id}


async def test_begin_upload_resumes_a_released_fully_verified_upload() -> None:
    service = make_service()
    files = {PRIMARY: primary_bytes()}
    upload_id = await staged(service, files)
    service.object_store.fail_on_read = 1  # type: ignore[union-attr]
    assert (await service.request_finalize(OWNER, upload_id))["status"] == "pending"
    resumed = await service.begin_upload(OWNER, manifest_for(files).model_dump(mode="json"))
    assert resumed == {"status": "finalizing", "upload_id": upload_id}  # no re-upload


async def test_enqueue_failure_releases_claim_and_reports_unavailable() -> None:
    async def dispatch(upload_id: str, owner: str, claim: str | None) -> None:
        raise ConnectionError("redis down")

    service = make_service(dispatcher=dispatch)
    upload_id = await staged(service, {PRIMARY: primary_bytes()})
    with pytest.raises(SessionServiceError) as caught:
        await service.request_finalize(OWNER, upload_id)
    assert caught.value.code == "finalize_unavailable" and caught.value.status_code == 503
    assert (await service.finalize_status(OWNER, upload_id))["status"] == "pending"


def test_job_timeout_equals_claim_lease() -> None:
    assert FINALIZE_JOB_TIMEOUT_SEC == FINALIZE_LEASE_SECONDS


def test_client_deadline_scales_with_snapshot_size() -> None:
    small = client_module.finalize_deadline_seconds(0)
    large = client_module.finalize_deadline_seconds(512 * MIB)
    assert small == client_module.FINALIZE_BASE_DEADLINE_SECONDS
    assert large == pytest.approx(small + 512)


def test_client_polls_until_the_worker_finishes(tmp_path: Path, monkeypatch) -> None:
    pending: list[tuple[str, str]] = []

    async def dispatch(upload_id: str, owner: str, claim: str | None) -> None:
        pending.append((upload_id, owner, claim))

    service = make_service(dispatcher=dispatch)
    transport, seen = http_bridge(service, OWNER)
    polls = {"count": 0}

    def fake_sleep(seconds: float) -> None:
        assert seconds <= client_module.FINALIZE_MAX_POLL_SECONDS
        polls["count"] += 1
        if polls["count"] == 3 and pending:  # the worker finishes after a few polls
            upload_id, owner, claim = pending.pop()
            asyncio.run(service.run_finalize(owner, upload_id, claim=claim))

    monkeypatch.setattr(
        client_module, "time", SimpleNamespace(sleep=fake_sleep, monotonic=lambda: 0.0)
    )
    files = {PRIMARY: primary_bytes(), tool_result(0): b"x"}
    token = as_actor(OWNER)
    try:
        with (
            spool(tmp_path, files) as spooled,
            client_module.SessionClient(transport=transport) as api,
        ):
            record = api.upload_snapshot(spooled)
    finally:
        current_scope_var.reset(token)
    assert record.owner_user_id == OWNER
    finalize_calls = [line for line in seen if line.endswith("/finalize")]
    assert finalize_calls[0].startswith("POST") and finalize_calls[-1].startswith("GET")
    assert len([line for line in finalize_calls if line.startswith("POST")]) == 1


def test_client_reports_failed_finalize_with_constant_code(tmp_path: Path, monkeypatch) -> None:
    service = make_service()
    monkeypatch.setattr(
        client_module, "time", SimpleNamespace(sleep=lambda s: None, monotonic=lambda: 0.0)
    )
    bad = b'{"type":"user","sessionId":"' + SID.encode() + b'","message":{},"env":{"A":"1"}}\n'
    transport, _ = http_bridge(service, OWNER)
    with (
        spool(tmp_path, {PRIMARY: bad}) as spooled,
        client_module.SessionClient(transport=transport) as api,
        pytest.raises(SnapshotError) as caught,
    ):
        # Local validation would refuse this; skip it to exercise the server verdict.
        monkeypatch.setattr(client_module, "validate_native_files", lambda m, f: m)
        api.upload_snapshot(spooled)
    assert caught.value.code == "unsafe_state"


def test_client_gives_up_at_the_deadline_without_reuploading(tmp_path: Path, monkeypatch) -> None:
    async def dispatch(upload_id: str, owner: str, claim: str | None) -> None:
        return None  # the worker never runs

    service = make_service(dispatcher=dispatch)
    clock = {"now": 0.0}
    monkeypatch.setattr(
        client_module,
        "time",
        SimpleNamespace(
            monotonic=lambda: clock["now"],
            sleep=lambda s: clock.__setitem__("now", clock["now"] + s),
        ),
    )
    transport, seen = http_bridge(service, OWNER)
    files = {PRIMARY: primary_bytes()}
    with (
        spool(tmp_path, files) as spooled,
        client_module.SessionClient(transport=transport) as api,
        pytest.raises(client_module.SessionClientError) as caught,
    ):
        api.upload_snapshot(spooled)
    assert caught.value.code == "finalize_timeout"
    assert clock["now"] <= client_module.finalize_deadline_seconds(len(files[PRIMARY]))
    puts = [line for line in seen if line.startswith("PUT")]
    # Running again resumes polling the same upload: no bytes are uploaded again.
    seen.clear()
    clock["now"] = 0.0
    with (
        spool(tmp_path, files) as spooled,
        client_module.SessionClient(transport=transport) as api,
        pytest.raises(client_module.SessionClientError),
    ):
        api.upload_snapshot(spooled)
    assert puts and not [line for line in seen if line.startswith("PUT")]


async def test_no_repository_session_with_recorded_permission_mode_finalizes() -> None:
    """Founder decisions 1 and 2 through the server's own streaming provider check."""
    from neura.sessions.models import SnapshotManifest
    from neura.sessions.providers import ProviderSessionCheck

    def row(index: int, role: str) -> dict[str, Any]:
        return {
            "type": role,
            "uuid": str(UUID(int=index + 1)),
            "parentUuid": None if index == 0 else str(UUID(int=index)),
            "sessionId": SID,
            "cwd": "/synthetic/gone",
            "version": "2.1.293",
            "timestamp": "2026-10-07T12:00:00Z",
            "isSidechain": False,
            "permissionMode": "bypassPermissions",
            "message": {"role": role, "content": [{"type": "text", "text": "synthetic"}]},
        }

    data = b"".join(
        (json.dumps(row(i, r)) + "\n").encode() for i, r in enumerate(["user", "assistant"])
    )
    base = manifest_for({PRIMARY: data}).model_dump(mode="json")
    base.update(
        git=None,
        workspace={"kind": "none", "reason": "cwd_missing", "source_cwd": "/synthetic/gone"},
        permission_mode="bypassPermissions",
    )
    manifest = SnapshotManifest.model_validate(base)
    service = make_service(manifest_checker=ProviderSessionCheck)
    started = await service.begin_upload(OWNER, manifest.model_dump(mode="json"))
    upload_id, key = started["upload_id"], envelope.decode_data_key(started["data_key"])
    service.object_store.objects[artifact_key(OWNER, upload_id, 0)] = b"".join(  # type: ignore[union-attr]
        envelope.encrypt_stream(
            io.BytesIO(data), len(data), data_key=key, upload_id=upload_id, index=0, path=PRIMARY
        )
    )
    await service.complete_artifact(OWNER, upload_id, 0)
    result = await service.request_finalize(OWNER, upload_id)
    assert result["status"] == "finalized"
    record = result["record"]
    assert record.metadata.workspace is not None and record.metadata.git is None
    assert record.metadata.permission_mode == "bypassPermissions"
    # A metadata lie about the recorded mode is a content verdict, not a transient one.
    base["permission_mode"] = "default"
    service = make_service(manifest_checker=ProviderSessionCheck)
    started = await service.begin_upload(OWNER, base)
    upload_id, key = started["upload_id"], envelope.decode_data_key(started["data_key"])
    service.object_store.objects[artifact_key(OWNER, upload_id, 0)] = b"".join(  # type: ignore[union-attr]
        envelope.encrypt_stream(
            io.BytesIO(data), len(data), data_key=key, upload_id=upload_id, index=0, path=PRIMARY
        )
    )
    await service.complete_artifact(OWNER, upload_id, 0)
    failed = await service.request_finalize(OWNER, upload_id)
    assert (failed["status"], failed["code"]) == ("failed", "unsupported_schema")


async def _finalize_with(metadata: dict[str, Any], data: bytes) -> dict[str, Any]:
    from neura.sessions.providers import ProviderSessionCheck

    service = make_service(manifest_checker=ProviderSessionCheck)
    started = await service.begin_upload(OWNER, metadata)
    upload_id, key = started["upload_id"], envelope.decode_data_key(started["data_key"])
    service.object_store.objects[artifact_key(OWNER, upload_id, 0)] = b"".join(  # type: ignore[union-attr]
        envelope.encrypt_stream(
            io.BytesIO(data), len(data), data_key=key, upload_id=upload_id, index=0, path=PRIMARY
        )
    )
    await service.complete_artifact(OWNER, upload_id, 0)
    return await service.request_finalize(OWNER, upload_id)


async def test_server_recomputes_out_of_workspace_file_history_at_finalize() -> None:
    """The server's own streaming provider check binds the declared counts."""

    def row(index: int, role: str) -> dict[str, Any]:
        return {
            "type": role,
            "uuid": str(UUID(int=index + 1)),
            "parentUuid": None if index == 0 else str(UUID(int=index)),
            "sessionId": SID,
            "cwd": "/synthetic/sample",
            "version": "2.1.293",
            "timestamp": "2026-10-07T12:00:00Z",
            "isSidechain": False,
            "message": {"role": role, "content": [{"type": "text", "text": "synthetic"}]},
        }

    tracked = {
        "src/a.py": {"backupFileName": None, "version": 1},
        "/synthetic/.claude/projects/-synthetic-sample/memory/notes.md": {"version": 1},
        "/tmp/synthetic.txt": {"backupFileName": None, "version": 1},
    }
    history = {"type": "file-history-snapshot", "snapshot": {"trackedFileBackups": tracked}}
    rows = [row(0, "user"), row(1, "assistant"), history]
    data = b"".join((json.dumps(item) + "\n").encode() for item in rows)
    base = manifest_for({PRIMARY: data}).model_dump(mode="json")
    declared = {"source_home": "/synthetic/.claude", "provider_home": 1, "other": 1}
    result = await _finalize_with(base | {"out_of_workspace_file_history": declared}, data)
    assert result["status"] == "finalized"
    assert result["record"].metadata.out_of_workspace_file_history.model_dump() == declared
    # A count the transcript does not support is a content verdict...
    lie = declared | {"other": 3}
    failed = await _finalize_with(base | {"out_of_workspace_file_history": lie}, data)
    assert (failed["status"], failed["code"]) == ("failed", "unsupported_schema")
    # ...and an undeclared outside path is never carried silently.
    failed = await _finalize_with(base, data)
    assert (failed["status"], failed["code"]) == ("failed", "unsafe_state")


async def test_server_recomputes_codex_source_only_dependencies_at_finalize() -> None:
    """Dynamic tools and MCP result attachments are carried only with exactly the
    counts the server's own streaming provider check recomputes; history_base is
    still refused with its own code."""
    from neura.sessions.providers import ProviderSessionCheck

    path = f"sessions/2026/10/07/rollout-2026-10-07T12-00-00-{SID}.jsonl"

    def row(kind: str, payload: dict[str, Any]) -> dict[str, Any]:
        return {"timestamp": "2026-10-07T12:00:00Z", "type": kind, "payload": payload}

    meta = {
        "id": SID,
        "timestamp": "2026-10-07T12:00:00Z",
        "cwd": "/synthetic/sample",
        "originator": "codex_cli_rs",
        "cli_version": "0.161.0",
        "source": "cli",
        "dynamic_tools": [{"type": "function", "name": "t", "description": "x", "inputSchema": {}}],
    }

    def message(role: str) -> dict[str, Any]:
        kind = "input_text" if role == "user" else "output_text"
        return row(
            "response_item",
            {"type": "message", "role": role, "content": [{"type": kind, "text": "synthetic"}]},
        )

    mcp = row(
        "event_msg",
        {
            "type": "item_completed",
            "item": {
                "type": "McpToolCall",
                "result": {"structuredContent": {"attachments": [{"id": "a"}, {"id": "b"}]}},
            },
        },
    )

    def rollout(first: dict[str, Any]) -> bytes:
        rows = [row("session_meta", first), message("user"), mcp, message("assistant")]
        return b"".join((json.dumps(item) + "\n").encode() for item in rows)

    async def finalize(metadata: dict[str, Any], data: bytes) -> dict[str, Any]:
        service = make_service(manifest_checker=ProviderSessionCheck)
        started = await service.begin_upload(OWNER, metadata)
        upload_id, key = started["upload_id"], envelope.decode_data_key(started["data_key"])
        service.object_store.objects[artifact_key(OWNER, upload_id, 0)] = b"".join(  # type: ignore[union-attr]
            envelope.encrypt_stream(
                io.BytesIO(data), len(data), data_key=key, upload_id=upload_id, index=0, path=path
            )
        )
        await service.complete_artifact(OWNER, upload_id, 0)
        return await service.request_finalize(OWNER, upload_id)

    def manifest(data: bytes, **extra: Any) -> dict[str, Any]:
        base = manifest_for({path: data}).model_dump(mode="json")
        return base | {"provider": "codex", "provider_version": "0.161.0"} | extra

    data = rollout(meta)
    declared = {"dynamic_tools": 1, "mcp_attachments": 2, "mcp_resource_origins": 0}
    result = await finalize(manifest(data, source_only_dependencies=declared), data)
    assert result["status"] == "finalized"
    assert result["record"].metadata.source_only_dependencies.model_dump() == declared
    lie = declared | {"mcp_attachments": 1}
    failed = await finalize(manifest(data, source_only_dependencies=lie), data)
    assert (failed["status"], failed["code"]) == ("failed", "unsupported_schema")
    failed = await finalize(manifest(data), data)
    assert (failed["status"], failed["code"]) == ("failed", "missing_dependency")
    base = {"thread_id": SID, "end_ordinal_exclusive": 3, "end_byte_offset": 100}
    referenced = rollout(meta | {"history_base": base})
    failed = await finalize(manifest(referenced, source_only_dependencies=declared), referenced)
    assert (failed["status"], failed["code"]) == ("failed", "external_history")
    # Row 0 Codex cannot decode (a namespace without description): Codex would promote
    # a later copied meta, so the server refuses it (PR #454 adversarial review, F1).
    undecodable = rollout(
        meta | {"dynamic_tools": [{"type": "namespace", "name": "x", "tools": []}]}
    )
    failed = await finalize(manifest(undecodable), undecodable)
    assert (failed["status"], failed["code"]) == ("failed", "unsupported_schema")
