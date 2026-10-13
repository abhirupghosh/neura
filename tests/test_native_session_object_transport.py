"""Version-two native-session transport: caps, envelope crypto, streamed object
upload/pull, server-side hash verification, owner isolation and inline compatibility.

Synthetic fixtures only: no provider processes, network, object store or production reads.
"""

from __future__ import annotations

import asyncio
import hashlib
import io
import json
import os
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock
from uuid import UUID, uuid4

import httpx
import pytest
from cryptography.fernet import Fernet

from neura.server.mcp_auth import SCOPE_KEY_AUTH, current_scope_var
from neura.sessions import client as client_module
from neura.sessions import envelope
from neura.sessions.capture import SpooledSnapshot
from neura.sessions.models import (
    MAX_ARTIFACT_BYTES,
    MAX_ARTIFACTS,
    MAX_SNAPSHOT_BYTES,
    ArtifactRef,
    GitBinding,
    SessionRecord,
    SnapshotManifest,
)
from neura.sessions.repository import (
    MAX_LIVE_UPLOADS_PER_OWNER,
    BegunUpload,
    EmployeeSessionRepository,
    EmployeeSessionTransportError,
    EmployeeSessionUploadQuotaError,
    EmployeeSessionWireError,
    FinalizeState,
    LineageCandidate,
    ObjectState,
    PendingUpload,
    SessionChild,
)
from neura.sessions.security import (
    DiskFiles,
    SnapshotError,
    owned_manifest_id,
    parse_native_record,
    validate_manifest,
    validate_manifest_shape,
)
from neura.sessions.service import EmployeeSessionService, SessionServiceError
from neura.sessions.wire import LEGACY_WIRE, legacy_compatible

OWNER = "Owner_AbC0123456789"
OTHER = "Recipient_ZyX987654"
SID = "33333333-3333-4333-8333-333333333333"
NOW = datetime(2026, 10, 7, tzinfo=UTC)
PRIMARY = f"projects/-synthetic-sample/{SID}.jsonl"


def tool_result(index: int) -> str:
    return f"projects/-synthetic-sample/{SID}/tool-results/toolu_{index}.txt"


def primary_bytes(content: str = "synthetic conversation") -> bytes:
    row = {"type": "user", "sessionId": SID, "message": {"role": "user", "content": content}}
    return (json.dumps(row) + "\n").encode()


def manifest_for(files: dict[str, bytes]) -> SnapshotManifest:
    return SnapshotManifest(
        provider="claude",
        external_session_id=SID,
        provider_version="2.1.293",
        captured_at=NOW,
        complete=True,
        source_hostname="synthetic-host",
        source_active=False,
        git=GitBinding(
            repo_url="https://github.com/example/sample.git",
            commit_sha="a" * 40,
            source_cwd="/synthetic/sample",
            dirty=False,
        ),
        artifacts=tuple(
            ArtifactRef(path=path, sha256=hashlib.sha256(data).hexdigest(), size_bytes=len(data))
            for path, data in files.items()
        ),
    )


def spool(tmp_path: Path, files: dict[str, bytes]) -> SpooledSnapshot:
    root = tmp_path / f"spool-{uuid4().hex}"
    for path, data in files.items():
        target = root / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
    return SpooledSnapshot(manifest_for(files), root)


def refs(count: int, size: int = 1) -> list[dict[str, Any]]:
    entries = [{"path": PRIMARY, "sha256": "a" * 64, "size_bytes": size}]
    entries += [
        {"path": tool_result(i), "sha256": "b" * 64, "size_bytes": size} for i in range(count - 1)
    ]
    return entries


def manifest_payload(artifacts: list[dict[str, Any]]) -> dict[str, Any]:
    base = manifest_for({PRIMARY: b"x"}).model_dump(mode="json")
    return base | {"artifacts": artifacts}


# ---------------------------------------------------------------------------
# Caps: 2048 artifacts / 64 MiB per artifact / 512 MiB per snapshot (+1 over each)
# ---------------------------------------------------------------------------


def test_cap_constants_are_founder_values() -> None:
    assert (MAX_ARTIFACTS, MAX_ARTIFACT_BYTES, MAX_SNAPSHOT_BYTES) == (
        2048,
        64 * 1024 * 1024,
        512 * 1024 * 1024,
    )


def test_artifact_count_boundary() -> None:
    assert len(validate_manifest_shape(manifest_payload(refs(MAX_ARTIFACTS))).artifacts) == 2048
    with pytest.raises(SnapshotError) as caught:
        validate_manifest_shape(manifest_payload(refs(MAX_ARTIFACTS + 1)))
    assert caught.value.code == "invalid_snapshot"


def test_artifact_size_boundary() -> None:
    validate_manifest_shape(manifest_payload(refs(1, MAX_ARTIFACT_BYTES)))
    with pytest.raises(SnapshotError):
        validate_manifest_shape(manifest_payload(refs(1, MAX_ARTIFACT_BYTES + 1)))


def test_snapshot_total_boundary() -> None:
    exact = refs(8, MAX_ARTIFACT_BYTES)  # 8 x 64 MiB == 512 MiB
    validate_manifest_shape(manifest_payload(exact))
    over = exact + [{"path": tool_result(99), "sha256": "c" * 64, "size_bytes": 1}]
    with pytest.raises(SnapshotError) as caught:
        validate_manifest_shape(manifest_payload(over))
    assert caught.value.code == "payload_too_large"


def test_content_validation_at_count_cap_and_one_over(tmp_path: Path) -> None:
    files = {PRIMARY: primary_bytes()}
    files.update({tool_result(i): b"synthetic" for i in range(MAX_ARTIFACTS - 1)})
    spooled = spool(tmp_path, files)
    assert len(validate_manifest(spooled.manifest, spooled.files).artifacts) == MAX_ARTIFACTS
    files[tool_result(MAX_ARTIFACTS)] = b"synthetic"
    with pytest.raises(ValueError):  # the manifest model refuses 2049 entries
        spool(tmp_path, files)


def test_single_artifact_at_64_mib_accepted_and_one_byte_over_rejected(tmp_path: Path) -> None:
    files = {PRIMARY: primary_bytes(), tool_result(0): b"a" * MAX_ARTIFACT_BYTES}
    spooled = spool(tmp_path, files)
    validate_manifest(spooled.manifest, spooled.files)
    files[tool_result(0)] = b"a" * (MAX_ARTIFACT_BYTES + 1)
    with pytest.raises(ValueError):
        spool(tmp_path, files)  # manifest model refuses size > 64 MiB


def test_disk_files_hash_mismatch_is_integrity_error(tmp_path: Path) -> None:
    spooled = spool(tmp_path, {PRIMARY: primary_bytes()})
    (spooled.root / PRIMARY).write_bytes(primary_bytes("tampered after capture"))
    with pytest.raises(SnapshotError) as caught:
        validate_manifest(spooled.manifest, spooled.files)
    assert caught.value.code == "integrity_mismatch"


# ---------------------------------------------------------------------------
# Codex turn_context records are carried; policy is enforced at launch
# ---------------------------------------------------------------------------


def context(**payload: Any) -> dict[str, Any]:
    base = {
        "cwd": "/synthetic/sample",
        "model": "gpt-5",
        "approval_policy": "never",
        "sandbox_policy": {"type": "danger-full-access"},
        "summary": "auto",
    }
    return {"type": "turn_context", "timestamp": "2026-10-07T12:00:00Z", "payload": base | payload}


def codex_record(row: dict[str, Any]) -> dict[str, Any]:
    return parse_native_record(json.dumps(row).encode(), "codex")


def test_codex_unknown_keys_and_source_policy_values_are_carried() -> None:
    row = context(future_field={"note": "ghp_" + "a" * 36}, other_new=3)
    row["future_row_field"] = "anything"
    assert codex_record(row) == row


def test_codex_policy_values_carried_only_for_codex() -> None:
    with pytest.raises(SnapshotError) as caught:
        parse_native_record(json.dumps(context()).encode(), "grok")
    assert caught.value.code == "unsafe_state"


def test_codex_carried_values_still_structurally_scanned() -> None:
    for row in (
        context(future_field={"mcp_servers": {"x": {"command": "run"}}}),
        context(sandbox_policy={"type": "workspace-write", "hooks": {"pre": "run"}}),
    ):
        with pytest.raises(SnapshotError) as caught:
            codex_record(row)
        assert caught.value.code == "unsafe_state"


# ---------------------------------------------------------------------------
# Envelope encryption
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("size", [0, 1, envelope.CHUNK_BYTES, envelope.CHUNK_BYTES * 2 + 7])
def test_envelope_round_trip_and_exact_ciphertext_size(size: int) -> None:
    key, data = envelope.new_data_key(), os.urandom(size)
    sealed = b"".join(
        envelope.encrypt_stream(
            io.BytesIO(data), size, data_key=key, upload_id="u", index=3, path=PRIMARY
        )
    )
    assert len(sealed) == envelope.ciphertext_size(size)
    out = b"".join(
        envelope.decrypt_chunks(
            [sealed[i : i + 4093] for i in range(0, len(sealed), 4093)],
            data_key=key,
            upload_id="u",
            index=3,
            path=PRIMARY,
            plaintext_size=size,
            sha256=hashlib.sha256(data).hexdigest(),
        )
    )
    assert out == data


@pytest.mark.parametrize("change", ["flip", "truncate", "extend", "index", "path", "hash"])
def test_envelope_rejects_tampering_reordering_and_hash_mismatch(change: str) -> None:
    key, data = envelope.new_data_key(), os.urandom(envelope.CHUNK_BYTES + 10)
    sealed = bytearray(
        b"".join(
            envelope.encrypt_stream(
                io.BytesIO(data), len(data), data_key=key, upload_id="u", index=0, path=PRIMARY
            )
        )
    )
    options = {"index": 0, "path": PRIMARY, "sha256": hashlib.sha256(data).hexdigest()}
    if change == "flip":
        sealed[-5] ^= 1
    elif change == "truncate":
        del sealed[-20:]
    elif change == "extend":
        sealed += b"x"
    elif change == "index":
        options["index"] = 1
    elif change == "path":
        options["path"] = tool_result(0)
    else:
        options["sha256"] = "0" * 64
    with pytest.raises(SnapshotError) as caught:
        b"".join(
            envelope.decrypt_chunks(
                [bytes(sealed)],
                data_key=key,
                upload_id="u",
                plaintext_size=len(data),
                **options,
            )
        )
    assert caught.value.code == "integrity_mismatch"


def test_data_key_is_wrapped_under_session_state_key() -> None:
    root, key = Fernet.generate_key().decode(), envelope.new_data_key()
    wrapped = envelope.wrap_data_key(key, key=root)
    assert key not in wrapped and envelope.unwrap_data_key(wrapped, key=root) == key
    with pytest.raises(SnapshotError):
        envelope.unwrap_data_key(wrapped, key=Fernet.generate_key().decode())
    with pytest.raises(SnapshotError) as caught:
        envelope.wrap_data_key(key, key="")
    assert caught.value.code == "encryption_unavailable"


# ---------------------------------------------------------------------------
# Service + client end to end over in-memory repository/object store
# ---------------------------------------------------------------------------


class MissingObjectError(Exception):
    response = {"Error": {"Code": "NoSuchKey"}}


class FakeStore:
    def __init__(self) -> None:
        self.objects: dict[str, bytes] = {}
        self.deleted: list[str] = []

    async def presign_put(self, key: str, *, content_length: int) -> str:
        return f"https://objects.example.test/put/{key}?len={content_length}"

    async def presign_get(self, key: str) -> str:
        return f"https://objects.example.test/get/{key}"

    async def iter_object(self, key: str):
        if key not in self.objects:
            raise MissingObjectError
        data = self.objects[key]
        for start in range(0, len(data), 100_000):
            yield data[start : start + 100_000]

    async def delete(self, key: str) -> None:
        self.deleted.append(key)
        self.objects.pop(key, None)


def _fake_child_shaped(record, state) -> bool:
    """Mirror of repository._child_shaped over a fake row."""
    from neura.sessions.repository import _child_shaped

    artifacts = state.artifacts if isinstance(state, ObjectState) else ()
    return _child_shaped(record, list(artifacts))


class FakeRepo:
    """In-memory stand-in honoring the owner filter of the real SQL."""

    def __init__(self) -> None:
        self.uploads: dict[UUID, dict[str, Any]] = {}
        self.records: dict[UUID, tuple[SessionRecord, Any]] = {}
        self.audit: list[tuple[str, str]] = []
        self.expired: list[UUID] = []
        self.released: list[tuple[UUID, str]] = []
        self.claims: list[UUID] = []
        self.resumed: list[UUID] = []
        # Server-derived lineage per stored record (mirror of employee_session_lineage).
        self.lineage: dict[UUID, Any] = {}

    async def is_verified_employee(self, actor: str, domain: str) -> bool:
        return True

    async def find_snapshot(self, owner: str, snapshot_id: str):
        for record, _ in self.records.values():
            if record.owner_user_id == owner and record.snapshot_id == snapshot_id:
                return record
        return None

    async def create_upload(self, actor, *, snapshot_id, metadata, repository_identity,
                            artifacts, wrapped_data_key, ttl_seconds, domain):  # fmt: skip
        begun = await self.begin_upload(
            actor,
            snapshot_id=snapshot_id,
            metadata=metadata,
            repository_identity=repository_identity,
            artifacts=artifacts,
            wrapped_data_key=wrapped_data_key,
            ttl_seconds=ttl_seconds,
            domain=domain,
            resume=False,
        )
        return begun.id, begun.expires_at

    async def begin_upload(self, actor, *, snapshot_id, metadata, repository_identity,
                           artifacts, wrapped_data_key, ttl_seconds, domain,
                           resume=True):  # fmt: skip
        """Mirror of repository.begin_upload: resume a live pending upload of the same
        owner, snapshot and manifest (not key-held) before the cap is checked."""
        if resume:
            for upload_id, row in reversed(self.uploads.items()):
                if (
                    (row["owner"], row["snapshot_id"]) == (actor, snapshot_id)
                    and row["status"] == "pending"
                    and row["artifacts"] == tuple(artifacts)
                    and row.get("error") != "encryption_unavailable"
                ):
                    self.resumed.append(upload_id)
                    return BegunUpload(upload_id, NOW, row["wrapped"], row["artifacts"], True)
        live = [
            row for row in self.uploads.values()
            if row["owner"] == actor and row["status"] in {"pending", "finalizing"}
        ]  # fmt: skip
        if len(live) >= MAX_LIVE_UPLOADS_PER_OWNER:
            raise EmployeeSessionUploadQuotaError
        upload_id = uuid4()
        self.uploads[upload_id] = {
            "owner": actor,
            "snapshot_id": snapshot_id,
            "metadata": metadata.model_dump(mode="json"),
            "artifacts": tuple(artifacts),
            "wrapped": wrapped_data_key,
            "verified": set(),
            "status": "pending",
        }
        return BegunUpload(upload_id, NOW, wrapped_data_key, tuple(artifacts), False)

    async def abandon_upload(self, owner, upload_id):
        row = self.uploads[upload_id]
        if row["owner"] == owner and row["status"] == "pending":
            row["status"] = "expired"
            self.expired.append(upload_id)

    async def get_upload(self, actor, upload_id, *, domain):
        row = self.uploads.get(upload_id)
        if row is None or row["owner"] != actor or row["status"] != "pending":
            return None
        return PendingUpload(
            id=upload_id,
            owner_user_id=row["owner"],
            snapshot_id=row["snapshot_id"],
            metadata=row["metadata"],
            repository_identity=None,
            artifacts=row["artifacts"],
            wrapped_data_key=row["wrapped"],
            verified=frozenset(row["verified"]),
        )

    async def mark_artifact_verified(self, actor, upload_id, index, *, domain):
        row = self.uploads[upload_id]
        assert row["owner"] == actor
        row["verified"].add(index)

    @staticmethod
    def _fenced(row, claim) -> bool:
        """Mirror of repository._claim_fence: a claimed write must present the token."""
        return claim is not None and row.get("claim") != claim

    async def finalize_upload(self, actor, upload_id, *, domain, claim=None, lineage=None):
        row = self.uploads.get(upload_id)
        if row is None or row["owner"] != actor or row["status"] != "finalizing":
            return None
        if self._fenced(row, claim):
            return None
        if len(row["verified"]) != len(row["artifacts"]):
            raise EmployeeSessionTransportError
        record = SessionRecord(
            id=uuid4(),
            owner_user_id=actor,
            snapshot_id=row["snapshot_id"],
            metadata=row["metadata"],
            created_at=NOW,
        )
        state = ObjectState(upload_id, actor, row["wrapped"], row["artifacts"])
        self.records[record.id] = (record, state)
        if lineage is not None:
            self.lineage[record.id] = lineage
        row["status"] = "finalized"
        row["session"] = record.id
        self.audit.append(("upload", actor))
        return record

    def _is_child(self, record) -> bool:
        lineage = self.lineage.get(record.id)
        return (
            lineage is not None and lineage.parent is not None
        ) or record.metadata.parent_session is not None

    async def get(self, session_id, *, legacy_wire=False, child_capable=True):
        stored = self.records.get(session_id)
        if stored and not child_capable and _fake_child_shaped(*stored):
            raise EmployeeSessionWireError
        return stored[0] if stored else None

    async def list_records(self, *, repository_identity=None, provider=None,
                           owner_user_id=None, text=None, limit=50, before=None,
                           legacy_wire=False, include_children=False,
                           child_capable=True):  # fmt: skip
        """Mirror of repository.list_records (children only with include_children)."""
        records = sorted(
            (
                record
                for record, state in self.records.values()
                if child_capable or not _fake_child_shaped(record, state)
            ),
            key=lambda record: (record.created_at, record.id),
            reverse=True,
        )
        result = []
        for record in records:
            if not include_children and self._is_child(record):
                continue
            if provider is not None and record.metadata.provider != provider:
                continue
            if owner_user_id is not None and str(record.owner_user_id) != owner_user_id:
                continue
            if text is not None and text.lower() not in record.metadata.model_dump_json().lower():
                continue
            if (
                include_children
                and text is not None
                and record.metadata.external_session_id != text
            ):
                continue
            result.append(record)
        return result[:limit]

    async def children(self, owner_user_id, parent_external_session_id):
        """Mirror of repository.children: newest snapshot per child session."""
        newest = {}
        for record, _ in self.records.values():
            lineage = self.lineage.get(record.id)
            parent = lineage.parent if lineage is not None else None
            if (
                parent is None
                or str(record.owner_user_id) != owner_user_id
                or parent["session_id"] != parent_external_session_id
                or record.metadata.provider != "codex"
            ):
                continue
            key = record.metadata.external_session_id
            if key not in newest or (newest[key][0].created_at, newest[key][0].id) < (
                record.created_at,
                record.id,
            ):
                newest[key] = (record, parent)
        return [
            SessionChild(record, parent["kind"], parent["role"], parent["depth"])
            for record, parent in sorted(
                newest.values(), key=lambda item: (item[0].created_at, item[0].id), reverse=True
            )
        ]

    async def store(self, actor, *, snapshot_id, metadata, repository_identity, ciphertext,
                    domain, lineage=None):  # fmt: skip
        """Mirror of repository.store (inline, version-one rows)."""
        existing = await self.find_snapshot(actor, snapshot_id)
        if existing is not None:
            return existing
        record = SessionRecord(
            id=uuid4(),
            owner_user_id=actor,
            snapshot_id=snapshot_id,
            metadata=metadata.model_dump(mode="json"),
            created_at=datetime.now(UTC),
        )
        self.records[record.id] = (record, ciphertext)
        if lineage is not None:
            self.lineage[record.id] = lineage
        self.audit.append(("upload", actor))
        return record

    async def lineage_candidates(self, limit, *, after=None):
        """Mirror of repository.lineage_candidates."""
        rows = sorted(
            (
                (record, state)
                for record, state in self.records.values()
                if record.metadata.provider == "codex" and record.id not in self.lineage
            ),
            key=lambda item: (item[0].created_at, item[0].id),
        )
        if after is not None:
            rows = [item for item in rows if (item[0].created_at, item[0].id) > after]
        return [
            LineageCandidate(
                id=record.id,
                owner_user_id=str(record.owner_user_id),
                snapshot_id=record.snapshot_id,
                metadata=record.metadata.model_dump(mode="json"),
                created_at=record.created_at,
                transport=2 if isinstance(state, ObjectState) else 1,
                upload_id=state.upload_id if isinstance(state, ObjectState) else None,
                wrapped_data_key=(
                    state.wrapped_data_key if isinstance(state, ObjectState) else None
                ),
                artifacts=tuple(state.artifacts) if isinstance(state, ObjectState) else (),
                encrypted_snapshot=None if isinstance(state, ObjectState) else state,
            )
            for record, state in rows[:limit]
        ]

    async def record_lineage(self, session_id, owner_user_id, lineage):
        record, _ = self.records[session_id]
        if str(record.owner_user_id) == owner_user_id:
            self.lineage.setdefault(session_id, lineage)

    async def artifact_paths(self, session_id):
        record, state = self.records[session_id]
        if not isinstance(state, ObjectState):
            return None
        return tuple(item["path"] for item in state.artifacts)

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
        if session_id not in self.records:
            return None
        record, state = self.records[session_id]
        if isinstance(state, ObjectState) and not accept_objects and action == "pull":
            raise EmployeeSessionTransportError
        if legacy_wire:  # mirrors repository._require_legacy_wire, before any audit row
            if isinstance(state, ObjectState):
                raise EmployeeSessionTransportError
            if not legacy_compatible(record.metadata):
                raise EmployeeSessionWireError
        if not child_capable and _fake_child_shaped(record, state):
            raise EmployeeSessionWireError
        self.audit.append((action, actor))
        return record, state

    async def object_state(self, actor, session_id, *, domain):
        if ("pull", actor) not in self.audit:  # mirrors the recent-audited-pull binding
            return None
        found = self.records.get(session_id)
        return found[1] if found and isinstance(found[1], ObjectState) else None

    # -- async finalize state (mirrors repository.request_finalize & co.) ------

    def _state(self, upload_id, *, dispatch=False):
        row = self.uploads[upload_id]
        record = self.records[row["session"]][0] if row.get("session") else None
        claim = row.get("claim") if dispatch else None
        return FinalizeState(
            upload_id,
            row["status"],
            record,
            row.get("error"),
            dispatch,
            claim,
            row.get("admission"),
        )

    async def request_finalize(self, actor, upload_id, *, domain):
        row = self.uploads.get(upload_id)
        if row is None or row["owner"] != actor:
            return None
        if row["status"] in {"finalized", "failed"}:
            return self._state(upload_id)
        if row["status"] == "finalizing" and not row.get("lease_free"):
            return self._state(upload_id)
        if len(row["verified"]) != len(row["artifacts"]):
            raise EmployeeSessionTransportError
        self.generation = getattr(self, "generation", 0) + 1
        claim = datetime(2026, 10, 7, tzinfo=UTC) + timedelta(microseconds=self.generation)
        row.update(status="finalizing", error=None, lease_free=False, claim=claim)
        self.claims.append(upload_id)
        return self._state(upload_id, dispatch=True)

    async def finalize_status(self, actor, upload_id, *, domain):
        row = self.uploads.get(upload_id)
        if row is None or row["owner"] != actor:
            return None
        return self._state(upload_id)

    async def find_finalizing_upload(self, owner, snapshot_id):
        for upload_id, row in self.uploads.items():
            if (row["owner"], row["snapshot_id"]) != (owner, snapshot_id):
                continue
            verified = len(row["verified"]) == len(row["artifacts"])
            if row["status"] == "finalizing" or (row["status"] == "pending" and verified):
                return upload_id
        return None

    async def key_hold(self, owner, upload_id):
        row = self.uploads.get(upload_id)
        if row is None or row["owner"] != owner:
            return None
        if row["status"] == "pending" and row.get("error") == "encryption_unavailable":
            return row["wrapped"]
        return None

    async def drop_key_hold(self, owner, upload_id):
        row = self.uploads[upload_id]
        if row["owner"] == owner and await self.key_hold(owner, upload_id) is not None:
            # Expired and no longer key-held: never resumed again.
            row.update(error="finalize_unavailable", status="expired")

    async def load_finalizing(self, owner, upload_id, *, claim=None):
        row = self.uploads.get(upload_id)
        if row is None or row["owner"] != owner or row["status"] != "finalizing":
            return None
        if self._fenced(row, claim):
            return None
        return PendingUpload(
            id=upload_id,
            owner_user_id=owner,
            snapshot_id=row["snapshot_id"],
            metadata=row["metadata"],
            repository_identity=None,
            artifacts=row["artifacts"],
            wrapped_data_key=row["wrapped"],
            verified=frozenset(row["verified"]),
        )

    async def release_finalize(self, owner, upload_id, code, *, claim=None):
        row = self.uploads[upload_id]
        if row["status"] == "finalizing" and not self._fenced(row, claim):
            row.update(status="pending", error=code)
            self.released.append((upload_id, code))

    async def fail_finalize(self, owner, upload_id, code, *, claim=None, admission=None):
        row = self.uploads[upload_id]
        allowed = {"finalizing"} if claim is not None else {"pending", "finalizing"}
        if row["status"] in allowed and not self._fenced(row, claim):
            row.update(status="failed", error=code, admission=admission)
            self.expired.append(upload_id)


@pytest.fixture
def service() -> EmployeeSessionService:
    users = AsyncMock()
    users.get_by_id.side_effect = lambda user_id: SimpleNamespace(
        id=user_id, is_active=True, role="member", agent_slot=None, deleted_at=None
    )
    return EmployeeSessionService(
        FakeRepo(),  # type: ignore[arg-type]
        users,
        Fernet.generate_key().decode("ascii"),
        object_store=FakeStore(),  # type: ignore[arg-type]
    )


def as_actor(actor: str):
    return current_scope_var.set({SCOPE_KEY_AUTH: {"kind": "user", "user_id": actor}})


def http_bridge(service: EmployeeSessionService, actor: str, tamper: dict | None = None):
    """MockTransport speaking the version-two REST shape to the real service."""
    store: FakeStore = service.object_store  # type: ignore[assignment]
    seen: list[str] = []

    def call(coro):
        token = as_actor(actor)
        try:
            return asyncio.run(coro)
        finally:
            current_scope_var.reset(token)

    def encode(value: Any) -> httpx.Response:
        from fastapi.encoders import jsonable_encoder

        return httpx.Response(200, json=jsonable_encoder(value))

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        seen.append(f"{request.method} {request.url.host}{path}")
        if request.url.host == "objects.example.test":
            assert "authorization" not in request.headers  # never the Neura token
            key = path.split("/", 2)[2]
            if request.method == "PUT":
                body = request.read()
                assert len(body) == int(request.url.params["len"])
                store.objects[key] = (tamper or {}).get("put", lambda b: b)(body)
                return httpx.Response(200)
            return httpx.Response(
                200, content=(tamper or {}).get("get", lambda b: b)(store.objects[key])
            )
        parts = path.removeprefix("/api/employee/sessions/").split("/")
        try:
            if parts == ["v2", "uploads"]:
                return encode(call(service.begin_upload(actor, json.loads(request.content))))
            if parts[:2] == ["v2", "uploads"] and parts[-1] == "presign":
                return encode(call(service.presign_artifact_upload(actor, parts[2], int(parts[4]))))
            if parts[:2] == ["v2", "uploads"] and parts[-1] == "complete":
                return encode(call(service.complete_artifact(actor, parts[2], int(parts[4]))))
            if parts[:2] == ["v2", "uploads"] and parts[-1] == "finalize":
                if request.method == "GET":
                    return encode(call(service.finalize_status(actor, parts[2])))
                return encode(call(service.request_finalize(actor, parts[2])))
            if parts[0] == "v2" and parts[-1] == "pull":
                return encode(call(service.pull_objects(actor, parts[1])))
            if parts[0] == "v2" and parts[-1] == "download":
                return encode(
                    call(service.presign_artifact_download(actor, parts[1], int(parts[3])))
                )
        except (SessionServiceError, SnapshotError) as exc:
            status = getattr(exc, "status_code", 409 if exc.code == "integrity_mismatch" else 422)
            # The real route's HTTPException body shape.
            return httpx.Response(
                status, json={"detail": {"code": exc.code, "message": exc.message}}
            )
        raise AssertionError(path)

    return httpx.MockTransport(handler), seen


@pytest.fixture(autouse=True)
def token_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("NEURA_API_TOKEN", "personal-fixture-token")
    # Synthetic fixtures are not real provider versions/shapes; keep foundation checks only.
    import neura.sessions.providers as providers

    monkeypatch.setattr(providers, "validate_provider_files", lambda m, f: validate_manifest(m, f))


def big_files() -> dict[str, bytes]:
    files = {PRIMARY: primary_bytes("token-shaped ghp_" + "a" * 36 + " stays intact")}
    files[tool_result(0)] = os.urandom(envelope.CHUNK_BYTES * 3 + 11).hex().encode()
    files[tool_result(1)] = b""
    return files


def test_streamed_upload_verify_finalize_and_pull_round_trip(service, tmp_path: Path) -> None:
    files = big_files()
    transport, seen = http_bridge(service, OWNER)
    with spool(tmp_path, files) as spooled, client_module.SessionClient(transport=transport) as api:
        record = api.upload_snapshot(spooled)
    assert record.snapshot_id == owned_manifest_id(OWNER, manifest_for(files))
    store: FakeStore = service.object_store  # type: ignore[assignment]
    assert len(store.objects) == len(files)
    assert all(
        data not in blob for data in files.values() if data for blob in store.objects.values()
    )
    # Second upload of identical content dedups without moving bytes again.
    transport, seen_again = http_bridge(service, OWNER)
    with spool(tmp_path, files) as spooled, client_module.SessionClient(transport=transport) as api:
        assert api.upload_snapshot(spooled) == record
    assert not any("objects.example.test" in line for line in seen_again)
    # Any verified employee may pull; bytes are decrypted to a private spool and verified.
    transport, _ = http_bridge(service, OTHER)
    with client_module.SessionClient(transport=transport) as api:
        pulled = api.pull_snapshot(record, spool_parent=tmp_path)
    with pulled:
        assert {p: pulled.files[p] for p in pulled.files} == files
    assert not pulled.root.exists()
    assert ("pull", OTHER) in service.repo.audit  # type: ignore[attr-defined]


def test_tampered_upload_is_rejected_by_server_and_object_deleted(service, tmp_path: Path) -> None:
    def flip(body: bytes) -> bytes:
        return body[:-1] + bytes([body[-1] ^ 1])

    transport, _ = http_bridge(service, OWNER, tamper={"put": flip})
    with (
        spool(tmp_path, {PRIMARY: primary_bytes()}) as spooled,
        client_module.SessionClient(transport=transport) as api,
        pytest.raises(client_module.SessionClientError),
    ):
        api.upload_snapshot(spooled)
    store: FakeStore = service.object_store  # type: ignore[assignment]
    assert store.deleted and not store.objects
    assert not service.repo.records  # type: ignore[attr-defined]


async def test_live_uploads_per_owner_are_capped(service) -> None:
    token = as_actor(OWNER)
    try:
        for index in range(MAX_LIVE_UPLOADS_PER_OWNER + 1):
            files = {PRIMARY: primary_bytes(f"conversation {index}")}
            payload = manifest_for(files).model_dump(mode="json")
            if index < MAX_LIVE_UPLOADS_PER_OWNER:
                assert (await service.begin_upload(OWNER, payload))["status"] == "pending"
            else:
                with pytest.raises(SessionServiceError) as caught:
                    await service.begin_upload(OWNER, payload)
                assert (caught.value.code, caught.value.status_code) == (
                    "upload_quota_exceeded",
                    429,
                )
    finally:
        current_scope_var.reset(token)


async def test_retry_of_a_pending_snapshot_resumes_it_even_at_the_upload_cap(service) -> None:
    """Production 2026-10-11: every ``complete`` 503'd, the CLI retried the same
    sessions, and each retry opened a new upload until all 16 slots were pending."""
    token = as_actor(OWNER)
    try:
        payloads = [
            manifest_for({PRIMARY: primary_bytes(f"conversation {index}")}).model_dump(mode="json")
            for index in range(MAX_LIVE_UPLOADS_PER_OWNER + 1)
        ]
        first = [await service.begin_upload(OWNER, payload) for payload in payloads[:-1]]
        with pytest.raises(SessionServiceError) as caught:
            await service.begin_upload(OWNER, payloads[-1])
        assert caught.value.code == "upload_quota_exceeded"
        again = await service.begin_upload(OWNER, payloads[3])
    finally:
        current_scope_var.reset(token)
    assert again["status"] == "pending"
    assert again["upload_id"] == first[3]["upload_id"]
    assert again["data_key"] == first[3]["data_key"]  # unwrapped from the stored key
    assert again["artifacts"] == first[3]["artifacts"]
    assert again["snapshot_id"] == first[3]["snapshot_id"]
    assert len(service.repo.uploads) == MAX_LIVE_UPLOADS_PER_OWNER  # type: ignore[attr-defined]


async def test_resume_with_an_unwrappable_stored_key_starts_a_fresh_upload(service) -> None:
    payload = manifest_for({PRIMARY: primary_bytes()}).model_dump(mode="json")
    token = as_actor(OWNER)
    try:
        first = await service.begin_upload(OWNER, payload)
        old = UUID(first["upload_id"])
        service.repo.uploads[old]["wrapped"] = b"not-a-wrapped-key"  # type: ignore[attr-defined]
        fresh = await service.begin_upload(OWNER, payload)
    finally:
        current_scope_var.reset(token)
    assert fresh["status"] == "pending" and fresh["upload_id"] != first["upload_id"]
    assert fresh["data_key"] != first["data_key"]
    assert service.repo.expired == [old]  # type: ignore[attr-defined]


async def test_resume_never_hands_back_another_owners_upload(service) -> None:
    payload = manifest_for({PRIMARY: primary_bytes()}).model_dump(mode="json")
    token = as_actor(OWNER)
    try:
        mine = await service.begin_upload(OWNER, payload)
    finally:
        current_scope_var.reset(token)
    token = as_actor(OTHER)
    try:
        theirs = await service.begin_upload(OTHER, payload)
    finally:
        current_scope_var.reset(token)
    assert theirs["upload_id"] != mine["upload_id"]
    assert theirs["data_key"] != mine["data_key"]


def test_failed_verify_is_logged_and_the_retry_completes_the_same_upload(
    service, tmp_path: Path, caplog, monkeypatch
) -> None:
    """A storage failure on ``complete`` is a visible log line (type + S3 code only)
    and the client's next attempt resumes the same upload instead of a new one."""
    store: FakeStore = service.object_store  # type: ignore[assignment]
    original = store.iter_object
    broken = {"on": True}

    def iter_object(key: str):
        if broken["on"]:
            # The production failure: our reader raised before yielding anything.
            raise TypeError("ClientResponse.read() takes 1 positional argument")
        return original(key)

    monkeypatch.setattr(store, "iter_object", iter_object)
    monkeypatch.setattr(client_module.time, "sleep", lambda _s: None)
    files = {PRIMARY: primary_bytes()}
    transport, _ = http_bridge(service, OWNER)
    with (
        caplog.at_level("WARNING", logger="neura.sessions.streaming"),
        spool(tmp_path, files) as spooled,
        client_module.SessionClient(transport=transport) as api,
        pytest.raises(client_module.SessionClientError) as caught,
    ):
        api.upload_snapshot(spooled)
    assert (caught.value.code, caught.value.server_code) == (
        "retryable_request",
        "object_storage_unavailable",
    )
    lines = [r.getMessage() for r in caplog.records if "artifact_verify_failed" in r.getMessage()]
    assert lines and set(lines) == {
        "native_session.artifact_verify_failed error=TypeError s3_code=none"
    }
    repo = service.repo
    assert len(repo.uploads) == 1  # type: ignore[attr-defined]
    (upload_id,) = repo.uploads  # type: ignore[attr-defined]
    broken["on"] = False
    with spool(tmp_path, files) as spooled, client_module.SessionClient(transport=transport) as api:
        record = api.upload_snapshot(spooled)
    assert record.snapshot_id == owned_manifest_id(OWNER, manifest_for(files))
    assert list(repo.uploads) == [upload_id]  # type: ignore[attr-defined]
    assert repo.uploads[upload_id]["status"] == "finalized"  # type: ignore[attr-defined]
    assert upload_id in repo.resumed  # type: ignore[attr-defined]


def test_throttled_upload_waits_out_the_limiter_and_completes_one_upload(
    service, tmp_path: Path, monkeypatch
) -> None:
    """Production 2026-10-11 backfill: every call of an upload can meet the API's rate
    limiter (429 + Retry-After, before any handler runs). The CLI waits it out per call
    and finishes the same upload instead of reporting upload_failed."""
    sleeps: list[float] = []
    monkeypatch.setattr(client_module.time, "sleep", sleeps.append)
    monkeypatch.setattr(client_module, "random", SimpleNamespace(uniform=lambda low, high: low))
    files = big_files()
    inner, seen = http_bridge(service, OWNER)
    refused: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        key = f"{request.method} {request.url.path}"
        # The limiter refuses the first two attempts of every API call.
        if request.url.host != "objects.example.test" and refused.count(key) < 2:
            refused.append(key)
            return httpx.Response(
                429,
                headers={"Retry-After": "20", "Neura-Session-Wire": "2"},
                json={"detail": {"code": "rate_limited", "message": "Rate limit exceeded"}},
            )
        return inner.handle_request(request)

    with (
        spool(tmp_path, files) as spooled,
        client_module.SessionClient(transport=httpx.MockTransport(handler)) as api,
    ):
        record = api.upload_snapshot(spooled)
    assert record.snapshot_id == owned_manifest_id(OWNER, manifest_for(files))
    repo = service.repo
    assert len(repo.uploads) == 1  # type: ignore[attr-defined]
    statuses = {row["status"] for row in repo.uploads.values()}  # type: ignore[attr-defined]
    assert statuses == {"finalized"}
    assert refused and set(sleeps) == {20.0}
    assert len(sleeps) == len(refused)
    # Every refused call was then admitted: the bridge saw each one after its waits.
    admitted = {entry.replace("api.neura.abhirupghosh.com", "", 1) for entry in seen}
    assert set(refused) <= admitted


async def test_storage_error_log_names_only_the_type_and_s3_code(service, caplog) -> None:
    class DeniedError(Exception):
        response = {"Error": {"Code": "AccessDenied", "Message": "https://secret.example/k"}}

        def __str__(self) -> str:
            return "https://acct.r2.example/employee-sessions/key?X-Amz-Signature=abc"

    store: FakeStore = service.object_store  # type: ignore[assignment]

    def iter_object(key: str):
        raise DeniedError

    store.iter_object = iter_object  # type: ignore[method-assign]
    payload = manifest_for({PRIMARY: primary_bytes()}).model_dump(mode="json")
    token = as_actor(OWNER)
    try:
        begun = await service.begin_upload(OWNER, payload)
        with (
            caplog.at_level("WARNING", logger="neura.sessions.streaming"),
            pytest.raises(SessionServiceError) as caught,
        ):
            await service.complete_artifact(OWNER, begun["upload_id"], 0)
    finally:
        current_scope_var.reset(token)
    assert (caught.value.code, caught.value.status_code) == ("object_storage_unavailable", 503)
    expected = "native_session.artifact_verify_failed error=DeniedError s3_code=AccessDenied"
    assert expected in caplog.text
    assert "example" not in caplog.text and "employee-sessions" not in caplog.text


async def test_download_presign_requires_the_actors_audited_pull(service) -> None:
    files = {PRIMARY: primary_bytes()}
    service.repo.records[uuid4()] = (  # type: ignore[attr-defined]
        SessionRecord(
            id=uuid4(),
            owner_user_id=OWNER,
            snapshot_id="a" * 64,
            metadata=manifest_for(files).metadata(),
            created_at=NOW,
        ),
        ObjectState(uuid4(), OWNER, b"wrapped", ({"path": PRIMARY},)),
    )
    session_id = next(iter(service.repo.records))  # type: ignore[attr-defined]
    token = as_actor(OTHER)
    try:
        with pytest.raises(SessionServiceError) as caught:
            await service.presign_artifact_download(OTHER, str(session_id), 0)
        assert caught.value.code == "not_found"
        service.repo.audit.append(("pull", OTHER))  # type: ignore[attr-defined]
        assert (await service.presign_artifact_download(OTHER, str(session_id), 0))["url"]
    finally:
        current_scope_var.reset(token)


def test_tampered_download_is_rejected_on_pull(service, tmp_path: Path) -> None:
    files = {PRIMARY: primary_bytes()}
    transport, _ = http_bridge(service, OWNER)
    with spool(tmp_path, files) as spooled, client_module.SessionClient(transport=transport) as api:
        record = api.upload_snapshot(spooled)

    def swap(body: bytes) -> bytes:
        return body[:-1] + bytes([body[-1] ^ 1])

    transport, _ = http_bridge(service, OTHER, tamper={"get": swap})
    pulls = tmp_path / "pulls"
    pulls.mkdir()
    with (
        client_module.SessionClient(transport=transport) as api,
        pytest.raises(SnapshotError) as caught,
    ):
        api.pull_snapshot(record, spool_parent=pulls)
    assert caught.value.code == "integrity_mismatch"
    assert list(pulls.iterdir()) == []  # failed pull leaves no plaintext behind


async def test_finalize_requires_every_artifact_verified(service) -> None:
    token = as_actor(OWNER)
    try:
        manifest = manifest_for({PRIMARY: primary_bytes(), tool_result(0): b"x"})
        started = await service.begin_upload(OWNER, manifest.model_dump(mode="json"))
        with pytest.raises(SessionServiceError) as caught:
            await service.request_finalize(OWNER, started["upload_id"])
        assert caught.value.code == "upload_incomplete"
        with pytest.raises(SessionServiceError) as caught:
            await service.complete_artifact(OWNER, started["upload_id"], 0)
        assert caught.value.code == "upload_incomplete"  # object never uploaded
    finally:
        current_scope_var.reset(token)


async def test_uploads_are_owner_scoped(service) -> None:
    token = as_actor(OWNER)
    try:
        manifest = manifest_for({PRIMARY: primary_bytes()})
        started = await service.begin_upload(OWNER, manifest.model_dump(mode="json"))
    finally:
        current_scope_var.reset(token)
    token = as_actor(OTHER)
    try:
        for operation in (
            service.presign_artifact_upload(OTHER, started["upload_id"], 0),
            service.complete_artifact(OTHER, started["upload_id"], 0),
            service.request_finalize(OTHER, started["upload_id"]),
            service.finalize_status(OTHER, started["upload_id"]),
        ):
            with pytest.raises(SessionServiceError) as caught:
                await operation
            assert caught.value.code == "upload_not_found"
        # Scope must match the actor: a raw actor ID is not authorization.
        with pytest.raises(SessionServiceError) as caught:
            await service.begin_upload(OWNER, manifest.model_dump(mode="json"))
        assert caught.value.code == "employee_required"
    finally:
        current_scope_var.reset(token)


async def test_object_keys_are_owner_prefixed_and_unguessable(service) -> None:
    token = as_actor(OWNER)
    try:
        manifest = manifest_for({PRIMARY: primary_bytes()})
        started = await service.begin_upload(OWNER, manifest.model_dump(mode="json"))
        signed = await service.presign_artifact_upload(OWNER, started["upload_id"], 0)
    finally:
        current_scope_var.reset(token)
    assert f"employee-sessions/{OWNER}/{started['upload_id']}/0000" in signed["url"]
    assert UUID(started["upload_id"]).version == 4
    assert signed["expires_in"] <= 300
    with pytest.raises(ValueError):
        from neura.sessions.object_store import artifact_key

        artifact_key("../other", started["upload_id"], 0)


async def test_v1_pull_of_object_snapshot_requires_upgrade_without_audit(
    service, tmp_path: Path
) -> None:
    files = {PRIMARY: primary_bytes()}
    transport, _ = http_bridge(service, OWNER)
    with spool(tmp_path, files) as spooled, client_module.SessionClient(transport=transport) as api:
        record = await asyncio.to_thread(api.upload_snapshot, spooled)
    audit_before = list(service.repo.audit)  # type: ignore[attr-defined]
    token = as_actor(OTHER)
    try:
        with pytest.raises(SessionServiceError) as caught:
            await service.pull(OTHER, str(record.id))
        assert caught.value.code == "transport_upgrade_required"
        assert caught.value.status_code == 409
        assert service.repo.audit == audit_before  # type: ignore[attr-defined]
        prepared = await service.prepare(OTHER, str(record.id))
        assert prepared["mode"] == "fork"
        audit_after_prepare = list(service.repo.audit)  # type: ignore[attr-defined]
        # A pre-version-two client cannot pull an object row, so it cannot prepare one
        # either: the same explicit code, still before any audit row.
        with pytest.raises(SessionServiceError) as caught:
            await service.prepare(OTHER, str(record.id), wire=LEGACY_WIRE)
        assert caught.value.code == "transport_upgrade_required"
        assert service.repo.audit == audit_after_prepare  # type: ignore[attr-defined]
    finally:
        current_scope_var.reset(token)


def test_presigned_urls_never_reach_logs_or_errors(service, tmp_path, caplog, capsys) -> None:
    transport, _ = http_bridge(service, OWNER)
    with (
        spool(tmp_path, {PRIMARY: primary_bytes()}) as spooled,
        client_module.SessionClient(transport=transport) as api,
    ):
        api.upload_snapshot(spooled)
    output = caplog.text + "".join(capsys.readouterr())
    assert "objects.example.test" not in output


def test_object_url_rejects_plain_http_and_credentials() -> None:
    for url in (
        "http://objects.example.test/k",
        "https://user:pw@objects.example.test/k",
        "ftp://objects.example.test/k",
    ):
        with pytest.raises(client_module.SessionClientError) as caught:
            client_module._object_url(url, allow_loopback_http=False)
        assert url not in str(caught.value)


def test_repository_upload_queries_filter_by_owner() -> None:
    import inspect

    for method in (
        "get_upload",
        "mark_artifact_verified",
        "finalize_upload",
        "request_finalize",
        "finalize_status",
        "load_finalizing",
        "release_finalize",
        "fail_finalize",
        "find_finalizing_upload",
        "key_hold",
        "drop_key_hold",
        "begin_upload",
        "abandon_upload",
    ):
        source = inspect.getsource(getattr(EmployeeSessionRepository, method))
        assert "owner_user_id = %s" in source, method


def test_disk_files_refuses_unlisted_and_symlinked_paths(tmp_path: Path) -> None:
    (tmp_path / "projects").mkdir()
    (tmp_path / "secret.txt").write_text("outside")
    (tmp_path / "projects" / "link.jsonl").symlink_to(tmp_path / "secret.txt")
    files = DiskFiles(tmp_path, ("projects/link.jsonl",))
    with pytest.raises(KeyError):
        files["../secret.txt"]
    with pytest.raises(OSError):
        files["projects/link.jsonl"]


# ---------------------------------------------------------------------------
# complete: one verification per artifact, bounded and off the event loop
# ---------------------------------------------------------------------------


class GatedStore(FakeStore):
    """Counts object streams and holds each one open until ``release`` is set."""

    def __init__(self) -> None:
        super().__init__()
        self.release = asyncio.Event()
        self.streams: list[str] = []
        self.active = 0
        self.peak = 0

    async def iter_object(self, key: str):
        self.streams.append(key)
        self.active += 1
        self.peak = max(self.peak, self.active)
        try:
            await self.release.wait()
            async for piece in super().iter_object(key):
                yield piece
        finally:
            self.active -= 1


async def _stage_objects(service: EmployeeSessionService, files: dict[str, bytes]) -> str:
    """begin_upload and store each client-encrypted object, without completing any."""
    from neura.sessions.object_store import artifact_key

    manifest = manifest_for(files)
    started = await service.begin_upload(OWNER, manifest.model_dump(mode="json"))
    upload_id, key = started["upload_id"], envelope.decode_data_key(started["data_key"])
    store: FakeStore = service.object_store  # type: ignore[assignment]
    for index, ref in enumerate(manifest.artifacts):
        data = files[ref.path]
        store.objects[artifact_key(OWNER, upload_id, index)] = b"".join(
            envelope.encrypt_stream(
                io.BytesIO(data),
                len(data),
                data_key=key,
                upload_id=upload_id,
                index=index,
                path=ref.path,
            )
        )
    return upload_id


async def _until(condition, *, spins: int = 200) -> None:
    for _ in range(spins):
        if condition():
            return
        await asyncio.sleep(0)
    raise AssertionError("condition never held")


async def test_concurrent_duplicate_completes_run_exactly_one_verification(service) -> None:
    """Adversarial review P2a: a flood of completes for one staged object must not
    stream and decrypt it once per request."""
    store = GatedStore()
    service.object_store = store  # type: ignore[assignment]
    marks: list[int] = []
    mark = service.repo.mark_artifact_verified

    async def counting_mark(actor, upload_id, index, *, domain):
        marks.append(index)
        await mark(actor, upload_id, index, domain=domain)

    service.repo.mark_artifact_verified = counting_mark  # type: ignore[method-assign]
    token = as_actor(OWNER)
    try:
        upload_id = await _stage_objects(service, {PRIMARY: primary_bytes()})
        calls = [
            asyncio.create_task(service.complete_artifact(OWNER, upload_id, 0)) for _ in range(25)
        ]
        await _until(lambda: store.streams)
        for _ in range(20):
            await asyncio.sleep(0)
        assert len(store.streams) == 1  # the other 24 wait on the artifact's lock
        store.release.set()
        results = await asyncio.gather(*calls)
        assert results == [{"index": 0, "verified": True}] * 25
        assert len(store.streams) == 1 and marks == [0]
        assert len(service._verify_locks) == 0  # no lock outlives its waiters
        # Already verified: answered without touching storage.
        assert await service.complete_artifact(OWNER, upload_id, 0) == {
            "index": 0,
            "verified": True,
        }
        assert len(store.streams) == 1
    finally:
        current_scope_var.reset(token)


async def test_a_failed_verification_lets_the_waiting_duplicate_verify_again(service) -> None:
    """The lock serializes, it does not cache a failure: after a mismatch deletes the
    object, a waiting duplicate re-reads the upload and verifies whatever is there."""
    store = GatedStore()
    service.object_store = store  # type: ignore[assignment]
    token = as_actor(OWNER)
    try:
        upload_id = await _stage_objects(service, {PRIMARY: primary_bytes()})
        key = next(iter(store.objects))
        good = store.objects[key]
        store.objects[key] = good[:-1] + bytes([good[-1] ^ 1])
        first = asyncio.create_task(service.complete_artifact(OWNER, upload_id, 0))
        await _until(lambda: store.streams)
        second = asyncio.create_task(service.complete_artifact(OWNER, upload_id, 0))
        for _ in range(10):
            await asyncio.sleep(0)
        store.release.set()
        with pytest.raises(SnapshotError) as caught:
            await first
        assert caught.value.code == "integrity_mismatch"
        with pytest.raises(SessionServiceError) as missing:
            await second  # the tampered object was deleted: re-upload needed
        assert missing.value.code == "upload_incomplete"
        assert len(store.streams) == 2 and store.deleted == [key]
        store.objects[key] = good
        assert (await service.complete_artifact(OWNER, upload_id, 0))["verified"] is True
    finally:
        current_scope_var.reset(token)


async def test_concurrent_verifications_are_bounded_per_process(service) -> None:
    from neura.sessions import service as service_module

    store = GatedStore()
    service.object_store = store  # type: ignore[assignment]
    files = {PRIMARY: primary_bytes(), **{tool_result(i): b"x%d" % i for i in range(9)}}
    token = as_actor(OWNER)
    try:
        upload_id = await _stage_objects(service, files)
        calls = [
            asyncio.create_task(service.complete_artifact(OWNER, upload_id, index))
            for index in range(len(files))
        ]
        await _until(lambda: store.active == service_module.VERIFY_SLOTS)
        for _ in range(20):
            await asyncio.sleep(0)
        assert store.active == service_module.VERIFY_SLOTS == 4
        store.release.set()
        assert all(result["verified"] for result in await asyncio.gather(*calls))
        assert store.peak == service_module.VERIFY_SLOTS
        assert len(store.streams) == len(files)
    finally:
        current_scope_var.reset(token)


async def test_decrypt_and_hash_run_on_the_verify_threads(service, monkeypatch) -> None:
    import threading

    from neura.sessions import service as service_module

    threads: list[str] = []
    batch, finish = service_module._decrypt_batch, service_module._finish_decrypt

    def record_batch(decryptor, data):
        threads.append(threading.current_thread().name)
        return batch(decryptor, data)

    def record_finish(decryptor, data, sha256):
        threads.append(threading.current_thread().name)
        return finish(decryptor, data, sha256)

    monkeypatch.setattr(service_module, "_decrypt_batch", record_batch)
    monkeypatch.setattr(service_module, "_finish_decrypt", record_finish)
    big = primary_bytes() + b"y" * (3 * envelope.CHUNK_BYTES)
    token = as_actor(OWNER)
    try:
        upload_id = await _stage_objects(service, {PRIMARY: big})
        assert (await service.complete_artifact(OWNER, upload_id, 0))["verified"] is True
    finally:
        current_scope_var.reset(token)
    # Several >= 1 MiB batches plus the finish, none on the event loop's thread.
    assert len(threads) >= 3
    assert all(name.startswith("neura-native-verify") for name in threads)


async def test_begin_upload_validates_the_manifest_off_the_event_loop(service, monkeypatch):
    import threading

    from neura.sessions import service as service_module

    threads: list[str] = []
    prepare = service_module._prepare_manifest

    def recording(actor, manifest):
        threads.append(threading.current_thread().name)
        return prepare(actor, manifest)

    monkeypatch.setattr(service_module, "_prepare_manifest", recording)
    token = as_actor(OWNER)
    try:
        started = await service.begin_upload(
            OWNER, manifest_for({PRIMARY: primary_bytes()}).model_dump(mode="json")
        )
    finally:
        current_scope_var.reset(token)
    assert started["status"] == "pending"
    assert threads and threads[0] != threading.main_thread().name
