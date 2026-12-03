"""Opt-in two-employee handoff against an explicitly disposable local main DB."""

from __future__ import annotations

import base64
import hashlib
import json
import os
from datetime import UTC, datetime
from types import SimpleNamespace
from urllib.parse import unquote, urlsplit
from uuid import uuid4

import httpx
import pytest
import pytest_asyncio
from cryptography.fernet import Fernet
from fastapi import FastAPI

from neura.db.connection import DatabasePool
from neura.db.repositories.user_api_token_repo import UserApiTokenRepository
from neura.db.repositories.user_repo import UserRepository
from neura.server import api_auth
from neura.server.api_employee_sessions import employee_sessions_router
from neura.sessions.models import GitBinding, NativeArtifact, SessionSnapshot, SnapshotMetadata
from neura.sessions.repository import EmployeeSessionRepository, Lineage
from neura.sessions.service import EmployeeSessionService

DSN = os.environ.get("NEURA_NATIVE_SESSION_TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(not DSN, reason="Requires an explicit disposable local native DB.")


def snapshot() -> SessionSnapshot:
    sid, message_id, assistant_id = str(uuid4()), str(uuid4()), str(uuid4())
    rows = [
        {
            "type": "user",
            "sessionId": sid,
            "uuid": message_id,
            "parentUuid": None,
            "cwd": "/synthetic/repository",
            "version": "2.1.293",
            "timestamp": "2026-10-07T12:00:00Z",
            "isSidechain": False,
            "userType": "external",
            "message": {"role": "user", "content": "synthetic native conversation"},
        },
        {
            "type": "assistant",
            "sessionId": sid,
            "uuid": assistant_id,
            "parentUuid": message_id,
            "cwd": "/synthetic/repository",
            "version": "2.1.293",
            "timestamp": "2026-10-07T12:00:00Z",
            "isSidechain": False,
            "userType": "external",
            "message": {
                "role": "assistant",
                "id": "msg_synthetic",
                "type": "message",
                "model": "claude-sonnet-4-6",
                "stop_reason": "end_turn",
                "stop_sequence": None,
                "usage": {"input_tokens": 12, "output_tokens": 8},
                "content": [{"type": "text", "text": "Synthetic native assistant history."}],
            },
        },
    ]
    data = b"".join((json.dumps(row) + "\n").encode() for row in rows)
    return SessionSnapshot(
        provider="claude",
        external_session_id=sid,
        provider_version="2.1.293",
        captured_at=datetime.now(UTC),
        complete=True,
        source_hostname="synthetic-host",
        source_active=False,
        git=GitBinding(
            repo_url="https://github.com/example/native-fixture.git",
            commit_sha="a" * 40,
            source_cwd="/synthetic/repository",
            dirty=False,
        ),
        artifacts=(
            NativeArtifact(
                path=f"projects/-synthetic-repository/{sid}.jsonl",
                data_base64=base64.b64encode(data).decode("ascii"),
                sha256=hashlib.sha256(data).hexdigest(),
            ),
        ),
    )


@pytest_asyncio.fixture
async def server(monkeypatch):
    from neura.sessions.providers import validate_provider_snapshot

    parsed = urlsplit(DSN or "")
    assert parsed.hostname in {"localhost", "127.0.0.1", "::1"}
    assert parsed.path.removeprefix("/").startswith("neura_native_test")
    pool = DatabasePool(
        host=parsed.hostname,
        port=parsed.port or 5432,
        user=unquote(parsed.username or ""),
        password=unquote(parsed.password or ""),
        db=parsed.path.removeprefix("/"),
        ssl="disable",
    )
    await pool.connect()
    actors = ["NativeOwner_" + uuid4().hex[:20], "NativeRecipient_" + uuid4().hex[:20]]
    tokens = ["synthetic-native-" + uuid4().hex for _ in actors]
    token_repo = UserApiTokenRepository(pool)
    monkeypatch.setattr(api_auth, "_get_api_auth_token", lambda: "synthetic-shared-token")
    try:
        await pool.execute(
            "TRUNCATE employee_session_upload_artifacts, employee_session_uploads, "
            "employee_session_audit, employee_session_lineage, employee_session_snapshots"
        )
        for actor, token in zip(actors, tokens, strict=True):
            await pool.execute(
                "INSERT INTO users (id,email,name,password_hash,role,is_active) "
                "VALUES (%s,%s,%s,%s,%s,TRUE)",
                (
                    actor,
                    f"synthetic-native-{actor}@abhirupghosh.com",
                    "Synthetic employee",
                    "disabled-local-test",
                    "member",
                ),
            )
            await token_repo.create(user_id=actor, raw_token=token, name="Native fixture")
        user_repo = UserRepository(pool)
        service = EmployeeSessionService(
            EmployeeSessionRepository(pool),
            user_repo,
            Fernet.generate_key().decode("ascii"),
            provider_validator=validate_provider_snapshot,
        )
        app = FastAPI()
        app.state.ctx = SimpleNamespace(
            db_pool=pool, user_repo=user_repo, employee_sessions_service=service
        )
        app.include_router(employee_sessions_router)
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://native.test"
        ) as client:
            yield SimpleNamespace(
                client=client, pool=pool, service=service, actors=actors, tokens=tokens
            )
    finally:
        await pool.execute(
            "TRUNCATE employee_session_upload_artifacts, employee_session_uploads, "
            "employee_session_audit, employee_session_lineage, employee_session_snapshots"
        )
        for actor in actors:
            await pool.execute("DELETE FROM user_api_tokens WHERE user_id=%s", (actor,))
            await pool.execute("DELETE FROM users WHERE id=%s", (actor,))
        await pool.disconnect()


def headers(token):
    return {"Authorization": f"Bearer {token}"}


async def test_real_personal_token_two_employee_encrypted_roundtrip_and_audit(server):
    client, value = server.client, snapshot()
    owner = headers(server.tokens[0])
    recipient = headers(server.tokens[1])
    uploaded = await client.post(
        "/api/employee/sessions/snapshots", headers=owner, json=value.model_dump(mode="json")
    )
    assert uploaded.status_code == 200, uploaded.text
    record = uploaded.json()
    assert record["owner_user_id"] == server.actors[0]
    assert "data_base64" not in uploaded.text
    retry = await client.post(
        "/api/employee/sessions/snapshots", headers=owner, json=value.model_dump(mode="json")
    )
    assert retry.json()["id"] == record["id"]
    found = await client.get("/api/employee/sessions", headers=recipient)
    assert found.status_code == 200 and found.json()["sessions"][0] == record
    assert "data_base64" not in found.text
    pulled = await client.post(f"/api/employee/sessions/{record['id']}/pull", headers=recipient)
    assert pulled.status_code == 200, pulled.text
    assert SessionSnapshot.model_validate(pulled.json()["snapshot"]) == value
    assert pulled.json()["provenance"]["source_owner_user_id"] == server.actors[0]
    prepared = await client.post(
        f"/api/employee/sessions/{record['id']}/prepare", headers=recipient
    )
    assert prepared.status_code == 200 and prepared.json()["mode"] == "fork"
    assert prepared.json()["requires_local_confirmation"] is True
    assert "data_base64" not in prepared.text
    rows = await server.pool.execute("SELECT encrypted_snapshot FROM employee_session_snapshots")
    assert b"synthetic native conversation" not in bytes(rows[0]["encrypted_snapshot"])
    audit = await server.pool.execute(
        "SELECT action,actor_user_id,owner_user_id FROM employee_session_audit ORDER BY created_at"
    )
    assert [row["action"] for row in audit] == ["upload", "upload", "pull", "prepare"]
    assert {row["owner_user_id"] for row in audit} == {server.actors[0]}
    assert audit[-1]["actor_user_id"] == server.actors[1]


async def test_inactive_and_shared_identity_cannot_read_native_state(server):
    value = snapshot()
    uploaded = await server.client.post(
        "/api/employee/sessions/snapshots",
        headers=headers(server.tokens[0]),
        json=value.model_dump(mode="json"),
    )
    assert uploaded.status_code == 200, uploaded.text
    target = f"/api/employee/sessions/{uploaded.json()['id']}/pull"
    denied = await server.client.post(target, headers=headers("synthetic-shared-token"))
    assert denied.status_code == 403 and "data_base64" not in denied.text
    await server.pool.execute("UPDATE users SET is_active=FALSE WHERE id=%s", (server.actors[1],))
    denied = await server.client.post(target, headers=headers(server.tokens[1]))
    assert denied.status_code in {401, 403} and "data_base64" not in denied.text
    rows = await server.pool.execute("SELECT action FROM employee_session_audit")
    assert [row["action"] for row in rows] == ["upload"]


async def test_postgres_rejects_snapshot_and_audit_mutation(server):
    value = snapshot()
    result = await server.client.post(
        "/api/employee/sessions/snapshots",
        headers=headers(server.tokens[0]),
        json=value.model_dump(mode="json"),
    )
    assert result.status_code == 200, result.text
    for query in (
        "UPDATE employee_session_snapshots SET metadata=metadata",
        "DELETE FROM employee_session_snapshots",
        "UPDATE employee_session_audit SET action=action",
        "DELETE FROM employee_session_audit",
    ):
        with pytest.raises(Exception, match="immutable"):
            await server.pool.execute(query)


class _ObjectStore:
    """In-memory object store standing in for R2; the DB is the real disposable one."""

    def __init__(self) -> None:
        self.objects: dict[str, bytes] = {}

    async def presign_put(self, key: str, *, content_length: int) -> str:
        return f"https://objects.example.test/{key}"

    async def presign_get(self, key: str) -> str:
        return f"https://objects.example.test/{key}"

    async def iter_object(self, key: str):
        yield self.objects[key]

    async def delete(self, key: str) -> None:
        self.objects.pop(key, None)


async def test_object_transport_two_employee_roundtrip_against_real_schema(server):
    import io

    from neura.sessions import envelope
    from neura.sessions.security import manifest_of

    store = _ObjectStore()
    server.service.object_store = store
    value = snapshot()
    data = base64.b64decode(value.artifacts[0].data_base64)
    manifest = manifest_of(value).model_dump(mode="json")
    owner, recipient = headers(server.tokens[0]), headers(server.tokens[1])
    base = "/api/employee/sessions/v2"
    started = await server.client.post(f"{base}/uploads", headers=owner, json=manifest)
    assert started.status_code == 200, started.text
    upload = started.json()
    assert upload["status"] == "pending"
    upload_id, key = upload["upload_id"], envelope.decode_data_key(upload["data_key"])
    # Another employee cannot address the owner's pending upload.
    stolen = await server.client.post(
        f"{base}/uploads/{upload_id}/artifacts/0/presign", headers=recipient
    )
    assert stolen.status_code == 404
    early = await server.client.post(f"{base}/uploads/{upload_id}/finalize", headers=owner)
    assert early.status_code == 409
    signed = await server.client.post(
        f"{base}/uploads/{upload_id}/artifacts/0/presign", headers=owner
    )
    object_key = signed.json()["url"].removeprefix("https://objects.example.test/")
    assert object_key.startswith(f"employee-sessions/{server.actors[0]}/{upload_id}/")
    store.objects[object_key] = b"".join(
        envelope.encrypt_stream(
            io.BytesIO(data),
            len(data),
            data_key=key,
            upload_id=upload_id,
            index=0,
            path=value.artifacts[0].path,
        )
    )
    done = await server.client.post(
        f"{base}/uploads/{upload_id}/artifacts/0/complete", headers=owner
    )
    assert done.status_code == 200, done.text
    final = await server.client.post(f"{base}/uploads/{upload_id}/finalize", headers=owner)
    assert final.status_code == 200, final.text
    assert final.json()["status"] == "finalized"
    record = final.json()["record"]
    polled = await server.client.get(f"{base}/uploads/{upload_id}/finalize", headers=owner)
    assert polled.json()["record"]["id"] == record["id"]
    foreign = await server.client.get(f"{base}/uploads/{upload_id}/finalize", headers=recipient)
    assert foreign.status_code == 404
    assert b"synthetic native conversation" not in store.objects[object_key]
    rows = await server.pool.execute(
        "SELECT transport, encrypted_snapshot, wrapped_data_key FROM employee_session_snapshots"
    )
    assert rows[0]["transport"] == 2 and rows[0]["encrypted_snapshot"] is None
    assert key not in bytes(rows[0]["wrapped_data_key"])
    legacy = await server.client.post(
        f"/api/employee/sessions/{record['id']}/pull", headers=recipient
    )
    assert legacy.status_code == 409
    assert legacy.json()["detail"]["code"] == "transport_upgrade_required"
    # A ciphertext download needs the actor's own recent audited pull first.
    early = await server.client.post(
        f"{base}/{record['id']}/artifacts/0/download", headers=recipient
    )
    assert early.status_code == 404
    pulled = await server.client.post(f"{base}/{record['id']}/pull", headers=recipient)
    assert pulled.status_code == 200, pulled.text
    body = pulled.json()
    assert body["transport"] == 2 and body["artifacts"][0]["sha256"] == value.artifacts[0].sha256
    assert envelope.decode_data_key(body["data_key"]) == key
    download = await server.client.post(
        f"{base}/{record['id']}/artifacts/0/download", headers=recipient
    )
    assert download.status_code == 200
    audit = await server.pool.execute(
        "SELECT action, actor_user_id FROM employee_session_audit ORDER BY created_at"
    )
    assert [row["action"] for row in audit] == ["upload", "pull"]
    assert audit[-1]["actor_user_id"] == server.actors[1]
    with pytest.raises(Exception, match="immutable"):
        await server.pool.execute("UPDATE employee_session_snapshots SET transport = transport")


# ---------------------------------------------------------------------------
# Async finalize state machine and abandoned-object cleanup against real SQL
# ---------------------------------------------------------------------------


async def _upload(repo, owner, snapshot_id, *, artifacts=1):
    from neura.sessions.repository import EmployeeSessionRepository

    assert isinstance(repo, EmployeeSessionRepository)
    upload_id, _ = await repo.create_upload(
        owner,
        snapshot_id=snapshot_id,
        metadata=snapshot().metadata(),
        repository_identity="github.com/example/sample",
        artifacts=[
            {"path": f"projects/p/x{i}.jsonl", "sha256": "a" * 64, "size_bytes": 1}
            for i in range(artifacts)
        ],
        wrapped_data_key=b"synthetic-wrapped-key",
        ttl_seconds=3600,
        domain="abhirupghosh.com",
    )
    return upload_id


async def _verify_all(repo, owner, upload_id, artifacts=1):
    for index in range(artifacts):
        await repo.mark_artifact_verified(owner, upload_id, index, domain="abhirupghosh.com")


async def test_finalize_claim_is_idempotent_and_owner_scoped(server):
    from neura.sessions.repository import EmployeeSessionRepository, EmployeeSessionTransportError

    repo = EmployeeSessionRepository(server.pool)
    owner, other = server.actors
    upload_id = await _upload(repo, owner, "1" * 64, artifacts=2)
    with pytest.raises(EmployeeSessionTransportError):
        await repo.request_finalize(owner, upload_id, domain="abhirupghosh.com")
    assert await repo.find_finalizing_upload(owner, "1" * 64) is None  # not fully verified
    await _verify_all(repo, owner, upload_id, 2)
    assert await repo.request_finalize(other, upload_id, domain="abhirupghosh.com") is None
    claimed = await repo.request_finalize(owner, upload_id, domain="abhirupghosh.com")
    assert (claimed.status, claimed.dispatch) == ("finalizing", True)
    again = await repo.request_finalize(owner, upload_id, domain="abhirupghosh.com")
    assert (again.status, again.dispatch) == ("finalizing", False)  # no second job
    stale = await repo.request_finalize(
        owner, upload_id, domain="abhirupghosh.com", lease_seconds=0
    )
    assert stale.dispatch is True  # a lapsed lease is re-claimable
    assert claimed.claim is not None and stale.claim is not None
    assert stale.claim != claimed.claim and again.claim is None
    # Fencing: the first claim's job can no longer read, release, fail or finalize.
    assert await repo.load_finalizing(owner, upload_id, claim=claimed.claim) is None
    await repo.release_finalize(owner, upload_id, "object_storage_unavailable", claim=claimed.claim)
    await repo.fail_finalize(owner, upload_id, "unsafe_state", claim=claimed.claim)
    assert (
        await repo.finalize_upload(owner, upload_id, domain="abhirupghosh.com", claim=claimed.claim)
        is None
    )
    assert (await repo.finalize_status(owner, upload_id, domain="abhirupghosh.com")).status == (
        "finalizing"
    )
    assert (await repo.load_finalizing(owner, upload_id, claim=stale.claim)) is not None
    # A claim near the upload TTL keeps the row alive for at least the lease.
    await server.pool.execute(
        "UPDATE employee_session_uploads SET expires_at = CURRENT_TIMESTAMP + "
        "interval '1 minute', finalize_requested_at = CURRENT_TIMESTAMP - interval '1 hour' "
        "WHERE id = %s",
        (upload_id,),
    )
    reclaimed = await repo.request_finalize(owner, upload_id, domain="abhirupghosh.com")
    assert reclaimed.dispatch is True
    rows = await server.pool.execute(
        "SELECT expires_at > CURRENT_TIMESTAMP + interval '29 minutes' AS kept "
        "FROM employee_session_uploads WHERE id = %s",
        (upload_id,),
    )
    assert rows[0]["kept"] is True
    assert await repo.find_finalizing_upload(owner, "1" * 64) == upload_id
    assert (await repo.load_finalizing(owner, upload_id)).verified == frozenset({0, 1})
    assert await repo.load_finalizing(other, upload_id) is None
    await repo.release_finalize(owner, upload_id, "object_storage_unavailable")
    # A released, fully verified upload resumes with finalize, never a re-upload.
    assert await repo.find_finalizing_upload(owner, "1" * 64) == upload_id
    status = await repo.finalize_status(owner, upload_id, domain="abhirupghosh.com")
    assert (status.status, status.error) == ("pending", "object_storage_unavailable")
    assert await repo.finalize_status(other, upload_id, domain="abhirupghosh.com") is None
    await repo.request_finalize(owner, upload_id, domain="abhirupghosh.com")
    await repo.fail_finalize(owner, upload_id, "unsafe_state")
    failed = await repo.request_finalize(owner, upload_id, domain="abhirupghosh.com")
    assert (failed.status, failed.error, failed.dispatch) == ("failed", "unsafe_state", False)
    rows = await server.pool.execute(
        "SELECT expires_at <= CURRENT_TIMESTAMP AS expired FROM employee_session_uploads "
        "WHERE id = %s",
        (upload_id,),
    )
    assert rows[0]["expired"] is True  # cleanup reclaims failed uploads after the grace
    with pytest.raises(Exception, match="finalize_error"):
        await server.pool.execute(
            "UPDATE employee_session_uploads SET finalize_error = 'Bad Text' WHERE id = %s",
            (upload_id,),
        )


async def test_cleanup_selects_only_unreferenced_expired_uploads(server):
    from neura.sessions.cleanup import clean_abandoned_uploads
    from neura.sessions.object_store import NativeObjectStore, artifact_key
    from neura.sessions.repository import EmployeeSessionRepository
    from tests.test_native_session_cleanup import MemoryS3

    repo = EmployeeSessionRepository(server.pool)
    owner = server.actors[0]
    winner = await _upload(repo, owner, "2" * 64)
    loser = await _upload(repo, owner, "2" * 64)  # same snapshot: loses the race
    for upload_id in (winner, loser):
        await _verify_all(repo, owner, upload_id)
        await repo.request_finalize(owner, upload_id, domain="abhirupghosh.com")
        assert await repo.finalize_upload(owner, upload_id, domain="abhirupghosh.com") is not None
    abandoned = await _upload(repo, owner, "3" * 64)
    failed = await _upload(repo, owner, "4" * 64)
    await repo.fail_finalize(owner, failed, "integrity_mismatch")
    in_grace = await _upload(repo, owner, "5" * 64)
    live = await _upload(repo, owner, "6" * 64)
    for upload_id, age in (
        (winner, "48 hours"),
        (loser, "48 hours"),
        (abandoned, "26 hours"),
        (failed, "2 hours"),
        (in_grace, "30 minutes"),
    ):
        await server.pool.execute(
            "UPDATE employee_session_uploads SET expires_at = CURRENT_TIMESTAMP - "
            f"interval '{age}' WHERE id = %s",
            (upload_id,),
        )
    async with repo.abandoned_uploads(grace_seconds=3600, limit=10) as batch:
        assert {u.id for u in batch.uploads} == {loser, abandoned, failed}
        # A concurrent run skips the locked rows instead of waiting or double-claiming.
        async with repo.abandoned_uploads(grace_seconds=3600, limit=10) as other:
            assert other.uploads == []
    assert await repo.known_upload_ids({winner, loser, live}) == {winner, loser, live}

    s3 = MemoryS3()
    keys = {u: artifact_key(owner, u, 0) for u in (winner, loser, abandoned, failed, live)}
    for key in keys.values():
        s3.put(key)
    report = await clean_abandoned_uploads(repo, NativeObjectStore(s3))  # type: ignore[arg-type]
    assert report.uploads_removed == 3 and report.objects_deleted == 3
    assert set(s3.objects) == {keys[winner], keys[live]}
    remaining = await server.pool.execute("SELECT id FROM employee_session_uploads")
    assert {row["id"] for row in remaining} == {winner, in_grace, live}
    snapshots = await server.pool.execute("SELECT upload_id FROM employee_session_snapshots")
    assert [row["upload_id"] for row in snapshots] == [winner]


# ---------------------------------------------------------------------------
# Wire negotiation (neura.sessions.wire) and key-released uploads, against real SQL
# ---------------------------------------------------------------------------


async def test_wire1_discovery_and_by_id_reads_exclude_what_old_clis_cannot_parse(server):
    from neura.sessions.models import NoWorkspace, ToolGrants
    from neura.sessions.repository import (
        EmployeeSessionRepository,
        EmployeeSessionTransportError,
        EmployeeSessionWireError,
    )

    repo = EmployeeSessionRepository(server.pool)
    owner, other = server.actors
    base = snapshot().metadata()
    variants = {
        "legacy": base,
        "no_repo": base.model_copy(
            update={
                "git": None,
                "workspace": NoWorkspace(
                    kind="none", reason="cwd_missing", source_cwd="/synthetic/repository"
                ),
            }
        ),
        "bypass": base.model_copy(update={"permission_mode": "bypassPermissions"}),
        "grants": base.model_copy(
            update={"tool_grants": ToolGrants(tools=("Bash(git status)",), truncated=False)}
        ),
    }
    stored = {}
    for index, (name, metadata) in enumerate(variants.items()):
        stored[name] = await repo.store(
            owner,
            snapshot_id=str(index) * 64,
            metadata=metadata,
            repository_identity=None,
            ciphertext=b"synthetic-ciphertext",
            domain="abhirupghosh.com",
        )
    upload_id = await _upload(repo, owner, "9" * 64)
    await _verify_all(repo, owner, upload_id)
    await repo.request_finalize(owner, upload_id, domain="abhirupghosh.com")
    stored["objects"] = await repo.finalize_upload(owner, upload_id, domain="abhirupghosh.com")

    every = await repo.list_records(limit=10)
    assert {record.id for record in every} == {record.id for record in stored.values()}
    legacy = await repo.list_records(limit=10, legacy_wire=True)
    assert [record.id for record in legacy] == [stored["legacy"].id]
    # Filtered in SQL: a one-row wire-1 page is the legacy row, not an empty page.
    assert [r.id for r in await repo.list_records(limit=1, legacy_wire=True)] == [
        stored["legacy"].id
    ]

    assert await repo.get(stored["legacy"].id, legacy_wire=True) == stored["legacy"]
    for name, error in (
        ("no_repo", EmployeeSessionWireError),
        ("bypass", EmployeeSessionWireError),
        ("grants", EmployeeSessionWireError),
        ("objects", EmployeeSessionTransportError),
    ):
        assert await repo.get(stored[name].id) == stored[name]
        with pytest.raises(error):
            await repo.get(stored[name].id, legacy_wire=True)
        for action in ("pull", "prepare"):
            with pytest.raises(error):
                await repo.access_snapshot(
                    other,
                    stored[name].id,
                    action=action,
                    domain="abhirupghosh.com",
                    accept_objects=True,
                    legacy_wire=True,
                )
    audit = await server.pool.execute(
        "SELECT action FROM employee_session_audit WHERE actor_user_id = %s", (other,)
    )
    assert audit == []  # refused before any audit row


async def test_key_released_upload_is_kept_and_resumable_until_superseded(server):
    from neura.sessions.cleanup import clean_abandoned_uploads
    from neura.sessions.object_store import NativeObjectStore, artifact_key
    from neura.sessions.repository import KEY_RELEASE_CODE, EmployeeSessionRepository
    from tests.test_native_session_cleanup import MemoryS3

    repo = EmployeeSessionRepository(server.pool)
    owner = server.actors[0]
    held = await _upload(repo, owner, "7" * 64)
    other_reason = await _upload(repo, owner, "8" * 64)
    for upload_id, code in ((held, KEY_RELEASE_CODE), (other_reason, "finalize_unavailable")):
        await _verify_all(repo, owner, upload_id)
        claim = await repo.request_finalize(owner, upload_id, domain="abhirupghosh.com")
        await repo.release_finalize(owner, upload_id, code, claim=claim.claim)
        await server.pool.execute(
            "UPDATE employee_session_uploads SET expires_at = CURRENT_TIMESTAMP - "
            "interval '48 hours' WHERE id = %s",
            (upload_id,),
        )
    s3 = MemoryS3()
    for upload_id in (held, other_reason):
        s3.put(artifact_key(owner, upload_id, 0))
    report = await clean_abandoned_uploads(repo, NativeObjectStore(s3))  # type: ignore[arg-type]
    # Only the upload released for an unrelated reason is reclaimed.
    assert report.uploads_removed == 1
    assert set(s3.objects) == {artifact_key(owner, held, 0)}

    # Only the owner sees the hold (and its wrapped key, for the API's unwrap check).
    assert await repo.key_hold(owner, held) is not None
    assert await repo.key_hold(server.actors[1], held) is None
    assert await repo.key_hold(owner, other_reason) is None
    # Once the worker key is fixed the owner's next sync resumes it, even past expiry.
    assert await repo.find_finalizing_upload(owner, "7" * 64) == held
    status = await repo.finalize_status(owner, held, domain="abhirupghosh.com")
    assert (status.status, status.error) == ("pending", KEY_RELEASE_CODE)
    claim = await repo.request_finalize(owner, held, domain="abhirupghosh.com")
    assert claim.dispatch is True
    # The resumed claim gets a fresh upload TTL, not just the lease: one routine
    # release afterwards must not leave it moments from cleanup.
    fresh = await server.pool.execute(
        "SELECT expires_at > CURRENT_TIMESTAMP + interval '23 hours' AS fresh "
        "FROM employee_session_uploads WHERE id = %s",
        (held,),
    )
    assert fresh[0]["fresh"] is True
    assert (await repo.load_finalizing(owner, held, claim=claim.claim)) is not None
    await repo.release_finalize(owner, held, KEY_RELEASE_CODE, claim=claim.claim)
    await server.pool.execute(
        "UPDATE employee_session_uploads SET expires_at = CURRENT_TIMESTAMP - "
        "interval '48 hours' WHERE id = %s",
        (held,),
    )

    # Superseded: the same snapshot finalized under another upload. Now nothing can
    # ever read the held upload's objects, so cleanup reclaims them.
    winner = await _upload(repo, owner, "7" * 64)
    await _verify_all(repo, owner, winner)
    await repo.request_finalize(owner, winner, domain="abhirupghosh.com")
    assert await repo.finalize_upload(owner, winner, domain="abhirupghosh.com") is not None
    report = await clean_abandoned_uploads(repo, NativeObjectStore(s3))  # type: ignore[arg-type]
    assert report.uploads_removed == 1 and s3.objects == {}


async def test_key_released_upload_is_reclaimed_once_the_hold_lapses(server):
    """An outage, or a key that is never fixed, cannot pin storage forever."""
    from neura.sessions.cleanup import clean_abandoned_uploads
    from neura.sessions.object_store import NativeObjectStore, artifact_key
    from neura.sessions.repository import (
        KEY_HOLD_DAYS,
        KEY_RELEASE_CODE,
        EmployeeSessionRepository,
    )
    from tests.test_native_session_cleanup import MemoryS3

    repo = EmployeeSessionRepository(server.pool)
    owner = server.actors[0]
    lapsed = await _upload(repo, owner, "6" * 64)
    await _verify_all(repo, owner, lapsed)
    claim = await repo.request_finalize(owner, lapsed, domain="abhirupghosh.com")
    await repo.release_finalize(owner, lapsed, KEY_RELEASE_CODE, claim=claim.claim)
    await server.pool.execute(
        "UPDATE employee_session_uploads SET expires_at = CURRENT_TIMESTAMP - "
        "make_interval(days => %s, hours => 1) WHERE id = %s",
        (KEY_HOLD_DAYS, lapsed),
    )
    # No longer resumable...
    assert await repo.find_finalizing_upload(owner, "6" * 64) is None
    # ...and cleanup takes it like any abandoned upload.
    s3 = MemoryS3()
    s3.put(artifact_key(owner, lapsed, 0))
    report = await clean_abandoned_uploads(repo, NativeObjectStore(s3))  # type: ignore[arg-type]
    assert report.uploads_removed == 1 and s3.objects == {}


async def test_dropped_key_hold_is_never_resumed_and_is_reclaimed(server):
    """A hold no current key can satisfy is released: not resumable, cleaned up."""
    from neura.sessions.cleanup import clean_abandoned_uploads
    from neura.sessions.object_store import NativeObjectStore, artifact_key
    from neura.sessions.repository import KEY_RELEASE_CODE, EmployeeSessionRepository
    from tests.test_native_session_cleanup import MemoryS3

    repo = EmployeeSessionRepository(server.pool)
    owner = server.actors[0]
    upload_id = await _upload(repo, owner, "5" * 64)
    await _verify_all(repo, owner, upload_id)
    claim = await repo.request_finalize(owner, upload_id, domain="abhirupghosh.com")
    await repo.release_finalize(owner, upload_id, KEY_RELEASE_CODE, claim=claim.claim)
    assert await repo.find_finalizing_upload(owner, "5" * 64) == upload_id
    await repo.drop_key_hold(server.actors[1], upload_id)  # another owner: no effect
    assert await repo.key_hold(owner, upload_id) is not None
    await repo.drop_key_hold(owner, upload_id)
    assert await repo.key_hold(owner, upload_id) is None
    assert await repo.find_finalizing_upload(owner, "5" * 64) is None
    await server.pool.execute(
        "UPDATE employee_session_uploads SET expires_at = CURRENT_TIMESTAMP - "
        "interval '48 hours' WHERE id = %s",
        (upload_id,),
    )
    s3 = MemoryS3()
    s3.put(artifact_key(owner, upload_id, 0))
    report = await clean_abandoned_uploads(repo, NativeObjectStore(s3))  # type: ignore[arg-type]
    assert report.uploads_removed == 1 and s3.objects == {}


async def test_begin_upload_resumes_the_owners_pending_upload_against_real_sql(server):
    """A retry of the same snapshot resumes its pending upload (same ID, stored key,
    refreshed TTL, verified artifacts kept) and is never denied by the live cap."""
    from neura.sessions.repository import (
        MAX_LIVE_UPLOADS_PER_OWNER,
        EmployeeSessionRepository,
        EmployeeSessionUploadQuotaError,
    )

    repo = EmployeeSessionRepository(server.pool)
    owner, other = server.actors
    artifacts = [
        {"path": f"projects/p/x{i}.jsonl", "sha256": "a" * 64, "size_bytes": 1} for i in range(2)
    ]

    async def begin(actor, snapshot_id, *, arts=artifacts, wrapped=b"fresh-key", resume=True):
        return await repo.begin_upload(
            actor,
            snapshot_id=snapshot_id,
            metadata=snapshot().metadata(),
            repository_identity="github.com/example/sample",
            artifacts=arts,
            wrapped_data_key=wrapped,
            ttl_seconds=3600,
            domain="abhirupghosh.com",
            resume=resume,
        )

    first = await begin(owner, "9" * 64, wrapped=b"stored-key")
    assert first.resumed is False
    await repo.mark_artifact_verified(owner, first.id, 0, domain="abhirupghosh.com")
    await server.pool.execute(
        "UPDATE employee_session_uploads SET expires_at = CURRENT_TIMESTAMP + "
        "interval '1 minute' WHERE id = %s",
        (first.id,),
    )
    again = await begin(owner, "9" * 64)
    assert (again.resumed, again.id, again.wrapped_data_key) == (True, first.id, b"stored-key")
    assert again.artifacts == tuple(artifacts)
    rows = await server.pool.execute(
        "SELECT expires_at > CURRENT_TIMESTAMP + interval '59 minutes' AS fresh "
        "FROM employee_session_uploads WHERE id = %s",
        (first.id,),
    )
    assert rows[0]["fresh"] is True
    assert (await repo.get_upload(owner, first.id, domain="abhirupghosh.com")).verified == {0}

    # Never another owner's upload, a reordered manifest (indexes bind object keys and
    # ciphertext) or an explicit fresh start.
    foreign = await begin(other, "9" * 64)
    assert foreign.resumed is False and foreign.id != first.id
    reordered = await begin(owner, "9" * 64, arts=list(reversed(artifacts)))
    assert reordered.resumed is False and reordered.id != first.id
    forced = await begin(owner, "9" * 64, resume=False)
    assert forced.resumed is False and forced.id not in {first.id, reordered.id}

    # At the cap: a new snapshot is refused, a retry of a pending one still resumes.
    for index in range(MAX_LIVE_UPLOADS_PER_OWNER - 3):
        await begin(owner, f"{index:064x}")
    with pytest.raises(EmployeeSessionUploadQuotaError):
        await begin(owner, "c" * 64)
    assert (await begin(owner, "0" * 64)).resumed is True
    live = await server.pool.execute(
        "SELECT count(*) AS n FROM employee_session_uploads WHERE owner_user_id = %s",
        (owner,),
    )
    assert live[0]["n"] == MAX_LIVE_UPLOADS_PER_OWNER

    # An abandoned upload (its key could not be unwrapped) expires now and is never
    # resumed again; another owner cannot abandon it.
    await repo.abandon_upload(other, first.id)
    assert (await begin(owner, "9" * 64)).id in {first.id, forced.id}
    await repo.abandon_upload(owner, first.id)
    await repo.abandon_upload(owner, forced.id)
    rows = await server.pool.execute(
        "SELECT expires_at <= CURRENT_TIMESTAMP AS expired FROM employee_session_uploads "
        "WHERE id = %s",
        (first.id,),
    )
    assert rows[0]["expired"] is True
    fresh = await begin(owner, "9" * 64)
    assert fresh.resumed is False and fresh.id not in {first.id, forced.id}


async def test_begin_upload_never_resumes_a_key_held_or_finalizing_upload(server):
    from neura.sessions.repository import KEY_RELEASE_CODE, EmployeeSessionRepository

    repo = EmployeeSessionRepository(server.pool)
    owner = server.actors[0]
    held = await _upload(repo, owner, "4" * 64)
    await _verify_all(repo, owner, held)
    claim = await repo.request_finalize(owner, held, domain="abhirupghosh.com")
    kwargs = {
        "snapshot_id": "4" * 64,
        "metadata": snapshot().metadata(),
        "repository_identity": "github.com/example/sample",
        "artifacts": [{"path": "projects/p/x0.jsonl", "sha256": "a" * 64, "size_bytes": 1}],
        "wrapped_data_key": b"fresh-key",
        "ttl_seconds": 3600,
        "domain": "abhirupghosh.com",
    }
    finalizing = await repo.begin_upload(owner, **kwargs)
    assert finalizing.resumed is False and finalizing.id != held
    await repo.release_finalize(owner, held, KEY_RELEASE_CODE, claim=claim.claim)
    key_held = await repo.begin_upload(owner, **kwargs)
    # The key-held upload resumes through finalize, never as a re-upload; the plain
    # pending one created above is what a retry gets back.
    assert (key_held.resumed, key_held.id) == (True, finalizing.id)


async def test_resumed_upload_never_lives_past_its_age_ceiling(server):
    """A pending upload resumed forever (an artifact that never verifies) must still
    expire: each resume extends it to now + TTL, but never past created_at + 3 days,
    never shortens it; within an hour of that ceiling, and once it lapses, the next
    begin starts a fresh upload instead."""
    from neura.sessions.repository import (
        MAX_RESUMED_UPLOAD_AGE_SECONDS,
        MIN_RESUMED_UPLOAD_REMAINING_SECONDS,
        EmployeeSessionRepository,
    )

    assert MAX_RESUMED_UPLOAD_AGE_SECONDS == 3 * 24 * 60 * 60
    assert MIN_RESUMED_UPLOAD_REMAINING_SECONDS == 60 * 60
    repo = EmployeeSessionRepository(server.pool)
    owner = server.actors[0]
    artifacts = [{"path": "projects/p/x0.jsonl", "sha256": "a" * 64, "size_bytes": 1}]

    async def begin():
        return await repo.begin_upload(
            owner,
            snapshot_id="7" * 64,
            metadata=snapshot().metadata(),
            repository_identity="github.com/example/sample",
            artifacts=artifacts,
            wrapped_data_key=b"fresh-key",
            ttl_seconds=24 * 60 * 60,
            domain="abhirupghosh.com",
        )

    async def age(upload_id, created_ago_hours: float, expires_in_seconds: int) -> None:
        await server.pool.execute(
            "UPDATE employee_session_uploads SET "
            "created_at = CURRENT_TIMESTAMP - make_interval(secs => %s), "
            "expires_at = CURRENT_TIMESTAMP + make_interval(secs => %s) WHERE id = %s",
            (created_ago_hours * 3600, expires_in_seconds, upload_id),
        )

    async def expiry(upload_id):
        rows = await server.pool.execute(
            "SELECT expires_at, created_at, "
            "EXTRACT(EPOCH FROM expires_at - created_at) AS lifetime, "
            "EXTRACT(EPOCH FROM expires_at - CURRENT_TIMESTAMP) AS remaining "
            "FROM employee_session_uploads WHERE id = %s",
            (upload_id,),
        )
        return rows[0]

    first = await begin()
    assert first.resumed is False

    # Young upload: a resume still grants the full TTL.
    await age(first.id, 1, 60)
    assert (await begin()).id == first.id
    assert (await expiry(first.id))["remaining"] > 23.9 * 3600

    # 2.5 days old: now + 24 h would pass the ceiling, so it stops at created + 3 days.
    await age(first.id, 60, 60)
    resumed = await begin()
    assert (resumed.resumed, resumed.id) == (True, first.id)
    row = await expiry(first.id)
    assert row["lifetime"] == MAX_RESUMED_UPLOAD_AGE_SECONDS
    assert resumed.expires_at == row["expires_at"]
    assert 11.9 * 3600 < row["remaining"] < 12.1 * 3600

    async def live() -> int:
        rows = await server.pool.execute(
            "SELECT count(*) AS n FROM employee_session_uploads WHERE owner_user_id = %s "
            "AND status IN ('pending', 'finalizing') AND expires_at > CURRENT_TIMESTAMP",
            (owner,),
        )
        return rows[0]["n"]

    # Within an hour of the ceiling (here 30 minutes, though the row itself would live
    # for hours): too late to finish a large upload, so it is expired to cleanup and a
    # fresh upload is started instead of a resume.
    await age(first.id, 71.5, 6 * 3600)
    fresh = await begin()
    assert fresh.resumed is False and fresh.id != first.id
    assert (await expiry(first.id))["remaining"] <= 0
    assert await live() == 1
    # The fresh upload is the one later begins resume.
    assert (await begin()).id == fresh.id

    # Once one lapses it is never resumed and no longer holds a live-upload slot.
    await age(fresh.id, 96, -1)
    newest = await begin()
    assert newest.resumed is False and newest.id not in {first.id, fresh.id}
    assert await live() == 1


async def test_object_upload_retry_resumes_through_the_real_routes(server):
    """Production 2026-10-11 shape: complete failed, the CLI re-POSTed the manifest."""
    from neura.sessions.security import manifest_of

    server.service.object_store = _ObjectStore()
    manifest = manifest_of(snapshot()).model_dump(mode="json")
    owner = headers(server.tokens[0])
    base = "/api/employee/sessions/v2"
    started = await server.client.post(f"{base}/uploads", headers=owner, json=manifest)
    assert started.status_code == 200, started.text
    missing = await server.client.post(
        f"{base}/uploads/{started.json()['upload_id']}/artifacts/0/complete", headers=owner
    )
    # The incident's response: the store read failed (here a KeyError), so 503.
    assert missing.status_code == 503
    assert missing.json()["detail"]["code"] == "object_storage_unavailable"
    retried = await server.client.post(f"{base}/uploads", headers=owner, json=manifest)
    assert retried.status_code == 200, retried.text
    for field in ("status", "upload_id", "data_key", "artifacts", "snapshot_id"):
        assert retried.json()[field] == started.json()[field], field
    rows = await server.pool.execute("SELECT count(*) AS n FROM employee_session_uploads")
    assert rows[0]["n"] == 1


async def test_batch_existence_check_is_owner_scoped_against_real_sql(server):
    """POST /v2/uploads/exists: one indexed query, only the caller's own records."""
    owner, recipient = headers(server.tokens[0]), headers(server.tokens[1])
    uploaded = await server.client.post(
        "/api/employee/sessions/snapshots", headers=owner, json=snapshot().model_dump(mode="json")
    )
    assert uploaded.status_code == 200, uploaded.text
    held = uploaded.json()["snapshot_id"]
    unknown = "f" * 64
    path = "/api/employee/sessions/v2/uploads/exists"
    wire = {"Neura-Session-Wire": "2"}
    asked = {"snapshot_ids": [unknown, held]}
    mine = await server.client.post(path, headers={**owner, **wire}, json=asked)
    assert mine.status_code == 200, mine.text
    assert mine.json() == {"owner_user_id": server.actors[0], "existing": [held]}
    theirs = await server.client.post(path, headers={**recipient, **wire}, json=asked)
    assert theirs.json() == {"owner_user_id": server.actors[1], "existing": []}
    handshake = await server.client.post(
        path, headers={**recipient, **wire}, json={"snapshot_ids": []}
    )
    assert handshake.json() == {"owner_user_id": server.actors[1], "existing": []}
    legacy = await server.client.post(path, headers=owner, json=asked)
    assert legacy.status_code == 409
    assert legacy.json()["detail"]["code"] == "client_upgrade_required"
    too_many = {"snapshot_ids": [f"{index:064x}" for index in range(501)]}
    refused = await server.client.post(path, headers={**owner, **wire}, json=too_many)
    assert refused.status_code == 422
    assert refused.json()["detail"]["code"] == "invalid_existence_check"
    shared = await server.client.post(
        path, headers={**headers("synthetic-shared-token"), **wire}, json=asked
    )
    assert shared.status_code == 403
    # Nothing was audited or written by an existence check.
    rows = await server.pool.execute("SELECT action FROM employee_session_audit")
    assert [row["action"] for row in rows] == ["upload"]


def _codex_metadata(external_id: str, parent: str | None = None) -> SnapshotMetadata:
    return SnapshotMetadata.model_validate(
        {
            "provider": "codex",
            "external_session_id": external_id,
            "provider_version": "0.161.0",
            "captured_at": datetime.now(UTC).isoformat(),
            "git": {
                "repo_url": "https://github.com/example/native-fixture.git",
                "commit_sha": "a" * 40,
                "source_cwd": "/synthetic/repository",
                "dirty": False,
            },
            "complete": True,
            "source_hostname": "synthetic-host",
            "source_active": False,
            **(
                {"parent_session": {"session_id": parent, "kind": "spawned_subagent"}}
                if parent
                else {}
            ),
        }
    )


async def test_child_sessions_are_listed_only_inside_their_parent_against_real_sql(server):
    """Lineage rows decide visibility; children match parents by (owner, parent ID) at
    read time, so a child stored before its parent appears once the parent exists."""
    repo: EmployeeSessionRepository = server.service.repo
    owner, other = server.actors
    parent_id, child_id, stranger_id = (str(uuid4()) for _ in range(3))

    async def store(actor, external_id, parent=None, *, declare=True, lineage=True):
        link = {"session_id": parent, "kind": "spawned_subagent", "role": "Explorer",
                "depth": 1} if parent else None  # fmt: skip
        return await repo.store(
            actor,
            snapshot_id=hashlib.sha256(f"{actor}{external_id}".encode()).hexdigest(),
            metadata=_codex_metadata(external_id, parent if declare else None),
            repository_identity="github.com/example/native-fixture",
            ciphertext=b"synthetic-ciphertext",
            domain="abhirupghosh.com",
            lineage=Lineage(link) if lineage else None,
        )

    # The child first (undeclared, as an older CLI uploads it), then its parent.
    child = await store(owner, child_id, parent_id, declare=False)
    assert [item.record.id for item in await repo.children(owner, parent_id)] == [child.id]
    parent = await store(owner, parent_id)
    # Another employee's child naming the same parent ID is never this parent's child.
    await store(other, stranger_id, parent_id)
    listed = await repo.list_records(limit=100)
    assert {record.id for record in listed} == {parent.id}
    searched = await repo.list_records(text=child_id, limit=100)
    assert searched == []
    exact = await repo.list_records(
        owner_user_id=owner, text=child_id, limit=100, include_children=True
    )
    assert [record.id for record in exact] == [child.id]
    children = await repo.children(owner, parent_id)
    assert [(item.record.id, item.kind, item.role, item.depth) for item in children] == [
        (child.id, "spawned_subagent", "Explorer", 1)
    ]
    assert await repo.get(child.id) == child  # a direct read still works
    # A newer snapshot of the same child replaces it in the parent's list.
    newer = await repo.store(
        owner,
        snapshot_id="b" * 64,
        metadata=_codex_metadata(child_id),
        repository_identity=None,
        ciphertext=b"synthetic-ciphertext-2",
        domain="abhirupghosh.com",
        lineage=Lineage(
            {"session_id": parent_id, "kind": "spawned_subagent", "role": None, "depth": None}
        ),  # fmt: skip
    )
    assert [item.record.id for item in await repo.children(owner, parent_id)] == [newer.id]
    # Rows stored before revision 085 have no lineage row: the backfill finds them once.
    legacy = await store(owner, str(uuid4()), lineage=False)
    candidates = await repo.lineage_candidates(10)
    assert [item.id for item in candidates] == [legacy.id]
    await repo.record_lineage(legacy.id, owner, Lineage(None))
    await repo.record_lineage(legacy.id, owner, Lineage(None))  # idempotent
    assert await repo.lineage_candidates(10) == []
    for statement in (
        "UPDATE employee_session_lineage SET role = role",
        "DELETE FROM employee_session_lineage",
    ):
        with pytest.raises(Exception, match="immutable"):
            await server.pool.execute(statement)


async def test_child_shaped_rows_are_withheld_from_clients_without_the_capability(server):
    """Review F2 against real SQL: _PRE_CHILD_ROWS (listing) and _child_shaped (by ID)
    agree, and a by-ID read refuses before any audit row."""
    from neura.sessions.models import interrupted_tool_calls_gap
    from neura.sessions.repository import EmployeeSessionRepository, EmployeeSessionWireError

    repo = EmployeeSessionRepository(server.pool)
    owner, _ = server.actors
    parent_id = str(uuid4())

    async def store(metadata, snapshot_id):
        return await repo.store(
            owner,
            snapshot_id=snapshot_id,
            metadata=metadata,
            repository_identity=None,
            ciphertext=b"synthetic-ciphertext",
            domain="abhirupghosh.com",
        )

    plain = await store(_codex_metadata(str(uuid4())), "1" * 64)
    other_gap = await store(
        _codex_metadata(str(uuid4())).model_copy(update={"gaps": ("SOMETHING ELSE: x",)}),
        "2" * 64,
    )
    interrupted = await store(
        _codex_metadata(str(uuid4())).model_copy(update={"gaps": (interrupted_tool_calls_gap(1),)}),
        "3" * 64,
    )
    child = await store(_codex_metadata(str(uuid4()), parent_id), "4" * 64)
    upload_id, _ = await repo.create_upload(
        owner,
        snapshot_id="5" * 64,
        metadata=snapshot().metadata(),
        repository_identity="github.com/example/sample",
        artifacts=[
            {"path": "projects/p/s.jsonl", "sha256": "a" * 64, "size_bytes": 1},
            {"path": "projects/p/s/workflows/wf_abc.json", "sha256": "b" * 64, "size_bytes": 1},
        ],
        wrapped_data_key=b"synthetic-wrapped-key",
        ttl_seconds=3600,
        domain="abhirupghosh.com",
    )
    await _verify_all(repo, owner, upload_id, 2)
    await repo.request_finalize(owner, upload_id, domain="abhirupghosh.com")
    workflow = await repo.finalize_upload(owner, upload_id, domain="abhirupghosh.com")

    capable = await repo.list_records(limit=50, include_children=True)
    assert {r.id for r in capable} >= {plain.id, other_gap.id, interrupted.id, child.id}
    assert workflow.id in {r.id for r in capable}
    withheld = await repo.list_records(limit=50, include_children=True, child_capable=False)
    assert {r.id for r in withheld} == {plain.id, other_gap.id}
    for record in (interrupted, child, workflow):
        with pytest.raises(EmployeeSessionWireError):
            await repo.get(record.id, child_capable=False)
        with pytest.raises(EmployeeSessionWireError):
            await repo.access_snapshot(
                owner,
                record.id,
                action="pull",
                domain="abhirupghosh.com",
                accept_objects=True,
                child_capable=False,
            )
        assert await repo.get(record.id) is not None
    assert await repo.get(plain.id, child_capable=False) == plain
    audited = await server.pool.execute(
        "SELECT count(*) AS n FROM employee_session_audit "
        "WHERE action <> 'upload' AND session_id = ANY(%s)",
        ([interrupted.id, child.id, workflow.id],),
    )
    assert audited[0]["n"] == 0


async def test_a_failed_finalize_keeps_the_workers_admission_identity(server):
    """Round 2 against real SQL (revision 086): the worker's identity is stored with
    the failure and reported by every later status read; anything else is refused."""
    from neura.sessions.repository import EmployeeSessionRepository

    repo = EmployeeSessionRepository(server.pool)
    owner, _ = server.actors
    upload_id = await _upload(repo, owner, "6" * 64)
    await _verify_all(repo, owner, upload_id)
    claimed = await repo.request_finalize(owner, upload_id, domain="abhirupghosh.com")
    with pytest.raises(Exception, match="finalize_admission"):
        await repo.fail_finalize(
            owner, upload_id, "external_history", claim=claimed.claim, admission="NOT-HEX"
        )
    await repo.fail_finalize(
        owner, upload_id, "external_history", claim=claimed.claim, admission="ab" * 16
    )
    status = await repo.finalize_status(owner, upload_id, domain="abhirupghosh.com")
    assert (status.status, status.error, status.admission) == (
        "failed",
        "external_history",
        "ab" * 16,
    )
    again = await repo.request_finalize(owner, upload_id, domain="abhirupghosh.com")
    assert again.admission == "ab" * 16 and not again.dispatch
    # A failure recorded without an identity (an older worker) reports none.
    other = await _upload(repo, owner, "7" * 64)
    await _verify_all(repo, owner, other)
    await repo.request_finalize(owner, other, domain="abhirupghosh.com")
    await repo.fail_finalize(owner, other, "unsafe_state")
    assert (await repo.finalize_status(owner, other, domain="abhirupghosh.com")).admission is None
