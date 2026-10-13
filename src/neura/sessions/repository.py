"""Raw-SQL main-DB storage; immutable ciphertext and transactional identity-only audit."""

from __future__ import annotations

import json
from collections.abc import AsyncIterator, Iterable
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any
from uuid import UUID

from neura.db.repositories.base import BaseRepository
from neura.sessions.models import SessionRecord, SnapshotMetadata
from neura.sessions.object_store import UPLOAD_TTL_SECONDS
from neura.sessions.wire import WIRE2_METADATA_FIELDS, legacy_compatible

_COLUMNS = "id, owner_user_id, snapshot_id, metadata, created_at"
MAX_PAGE_SIZE = 100
# A finalize claim older than this (the worker job timeout) may be claimed again.
FINALIZE_LEASE_SECONDS = 30 * 60
# A ciphertext download presign needs the actor's audited pull of the record this recent.
DOWNLOAD_AFTER_PULL_SECONDS = 60 * 60


class EmployeeSessionAccessDeniedError(Exception):
    """Current main-DB employee verification is absent."""


# Live (pending or finalizing) uploads one owner may hold: each can take up to 512 MiB of
# object writes through our credentials until it expires.
MAX_LIVE_UPLOADS_PER_OWNER = 16


class EmployeeSessionUploadQuotaError(Exception):
    """The owner already holds the maximum number of live uploads."""


class EmployeeSessionTransportError(Exception):
    """A version-one caller asked for bytes of an object-stored (version-two) snapshot."""


class EmployeeSessionWireError(Exception):
    """A wire-1 client addressed a record it cannot parse (see ``neura.sessions.wire``)."""


# Finalize code of an upload whose claim was released because the worker could not use
# the root key (missing, invalid or different from the API's). For KEY_HOLD_DAYS after
# its expiry its fully verified objects are not reclaimed while no snapshot holds the
# same identity, and the owner may resume it once the key is fixed: nothing about the
# bytes is wrong. After that it is an ordinary abandoned upload, so an outage (or a key
# that is never fixed) cannot pin storage forever; uploads superseded by grown history
# are never resumed and age out the same way.
KEY_RELEASE_CODE = "encryption_unavailable"
KEY_HOLD_DAYS = 14
# A resumed pending upload's TTL is refreshed, but never past this age: an upload a
# client keeps resuming and never completes (an artifact that always fails to verify)
# still expires, frees its live-upload slot and is reclaimed by cleanup. The next
# begin of that snapshot then starts a fresh upload.
MAX_RESUMED_UPLOAD_AGE_SECONDS = 3 * 24 * 60 * 60
# A resume that would hand back less than this before that ceiling is not worth it (a
# large upload could not finish in time): the old upload is expired to cleanup and a
# fresh one is started instead.
MIN_RESUMED_UPLOAD_REMAINING_SECONDS = 60 * 60
# IS NOT DISTINCT FROM, not "=": a NULL finalize_error must make this FALSE, never NULL
# (NOT NULL would silently drop every unrelated row from a cleanup batch). All values
# are code constants, never input.
_KEY_RELEASED_ROW = (
    f"(status = 'pending' AND finalize_error IS NOT DISTINCT FROM '{KEY_RELEASE_CODE}' "
    f"AND expires_at > CURRENT_TIMESTAMP - interval '{KEY_HOLD_DAYS} days')"
)
_KEY_RELEASED = (
    f"(u.status = 'pending' AND u.finalize_error IS NOT DISTINCT FROM '{KEY_RELEASE_CODE}' "
    f"AND u.expires_at > CURRENT_TIMESTAMP - interval '{KEY_HOLD_DAYS} days')"
)
# Wire-1 discovery: rows a pre-version-two CLI can parse and pull: inline transport and
# none of the wire-2 metadata fields (one shared list, ``wire.WIRE2_METADATA_FIELDS``;
# the names are code constants, never input).
_LEGACY_WIRE_ROWS = " AND ".join(
    ["transport = 1", *(f"metadata->>'{field}' IS NULL" for field in WIRE2_METADATA_FIELDS)]
)
# A child session (a Codex sub-agent thread) is listed only inside its parent, never on
# its own (founder decision, 2026-10-12): the server-derived lineage row decides; the
# client-declared metadata is a second, redundant fence.
_NOT_A_CHILD = (
    "NOT EXISTS (SELECT 1 FROM employee_session_lineage l WHERE l.session_id = "
    "employee_session_snapshots.id AND l.parent_external_session_id IS NOT NULL) "
    "AND metadata->'parent_session' IS NULL"
)
# Rows only a child-capable client (wire.CHILD_SESSIONS_FEATURE) can pull: a declared
# parent, an interrupted-tool-calls gap, or carried Claude Workflow sidecars. All
# values are code constants, never input.
_CHILD_SHAPED_GAP = "INTERRUPTED TOOL CALLS:"
_PRE_CHILD_ROWS = (
    "metadata->'parent_session' IS NULL "
    "AND NOT EXISTS (SELECT 1 FROM jsonb_array_elements_text("
    "COALESCE(metadata->'gaps', '[]'::jsonb)) AS gap(text) "
    f"WHERE starts_with(gap.text, '{_CHILD_SHAPED_GAP}')) "
    "AND strpos(COALESCE(artifact_manifest::text, ''), '/workflows/wf_') = 0"
)


def _child_shaped(record: SessionRecord, artifacts: Any) -> bool:
    """Python twin of _PRE_CHILD_ROWS (negated), for by-ID reads."""
    metadata = record.metadata
    if metadata.parent_session is not None:
        return True
    if any(gap.startswith(_CHILD_SHAPED_GAP) for gap in metadata.gaps):
        return True
    return "/workflows/wf_" in json.dumps(_json_value(artifacts) or [])


# Children listed for one parent (bounded; newest snapshot per child session).
MAX_CHILDREN = 500


@dataclass(frozen=True)
class Lineage:
    """Server-derived linkage of one Codex snapshot: ``parent`` is None for a root."""

    parent: dict[str, Any] | None


@dataclass(frozen=True)
class SessionChild:
    record: SessionRecord
    kind: str
    role: str | None
    depth: int | None


@dataclass(frozen=True, repr=False)
class LineageCandidate:
    """A stored Codex snapshot without a lineage row (stored before revision 085)."""

    id: UUID
    owner_user_id: str
    snapshot_id: str
    metadata: dict[str, Any]
    created_at: datetime
    transport: int
    upload_id: UUID | None
    wrapped_data_key: bytes | None
    artifacts: tuple[dict[str, Any], ...]
    encrypted_snapshot: bytes | None


@dataclass(frozen=True, repr=False)
class ObjectState:
    """Version-two storage descriptor: wrapped data key + manifest, never plaintext."""

    upload_id: UUID
    owner_user_id: str
    wrapped_data_key: bytes
    artifacts: tuple[dict[str, Any], ...]


@dataclass(frozen=True, repr=False)
class PendingUpload:
    id: UUID
    owner_user_id: str
    snapshot_id: str
    metadata: dict[str, Any]
    repository_identity: str | None
    artifacts: tuple[dict[str, Any], ...]
    wrapped_data_key: bytes
    verified: frozenset[int] = field(default_factory=frozenset)


@dataclass(frozen=True, repr=False)
class BegunUpload:
    """A live pending upload handed to its owner by ``begin_upload``.

    ``resumed`` is True when it is the owner's existing unfinished upload of the same
    snapshot (its stored wrapped data key and manifest, never the caller's).
    """

    id: UUID
    expires_at: datetime
    wrapped_data_key: bytes
    artifacts: tuple[dict[str, Any], ...]
    resumed: bool


@dataclass(frozen=True)
class FinalizeState:
    """Owner-visible finalize progress of one upload.

    ``dispatch`` is True only for the caller that just (re)claimed the upload and
    must enqueue the finalize job; every other caller just reports progress.
    """

    upload_id: UUID
    status: str  # pending | finalizing | finalized | failed
    record: SessionRecord | None = None
    error: str | None = None
    dispatch: bool = False
    # Fencing token of a fresh claim (its finalize_requested_at); only set with
    # dispatch. Every write by the job that serves the claim must present it, so a
    # stale job can never release, fail or finalize a newer claim.
    claim: datetime | None = None
    # Admission identity of the worker build that recorded a failure (wire.py), or
    # None (an older worker, or a failure recorded before revision 086).
    admission: str | None = None


@dataclass(frozen=True)
class AbandonedUpload:
    """A pending upload past expiry (plus grace), or a finalized one no snapshot references."""

    id: UUID
    owner_user_id: str
    status: str


# Shared predicate: an upload's objects are garbage only when NO immutable snapshot
# row references the upload. Snapshot rows are never deleted (immutability trigger),
# so once referenced an upload's objects are kept forever.
_UNREFERENCED = "NOT EXISTS (SELECT 1 FROM employee_session_snapshots s WHERE s.upload_id = u.id)"
# Cleanup never takes an upload released for a worker key problem unless the same
# snapshot already exists under another upload (then nothing can ever read its objects).
_NOT_KEY_HELD = (
    f"NOT ({_KEY_RELEASED} AND NOT EXISTS (SELECT 1 FROM employee_session_snapshots s2 "
    "WHERE s2.owner_user_id = u.owner_user_id AND s2.snapshot_id = u.snapshot_id))"
)


class UploadCleanupBatch:
    """Row-locked (FOR UPDATE SKIP LOCKED) uploads inside one open transaction."""

    def __init__(self, cursor: object, uploads: list[AbandonedUpload]) -> None:
        self._cursor = cursor
        self.uploads = uploads

    async def remove(self, upload_id: UUID) -> bool:
        """Delete one locked upload row (its verified-artifact rows cascade).

        Re-checks the no-snapshot-reference predicate in the same statement.
        """
        await self._cursor.execute(  # type: ignore[attr-defined]
            f"DELETE FROM employee_session_uploads u WHERE u.id = %s AND {_UNREFERENCED}",
            (upload_id,),
        )
        return self._cursor.rowcount == 1  # type: ignore[attr-defined]


def _json_value(value: Any) -> Any:
    return json.loads(value) if isinstance(value, str) else value


def _record(row: dict) -> SessionRecord:
    metadata = row["metadata"]
    if isinstance(metadata, str):
        metadata = json.loads(metadata)
    return SessionRecord(
        id=row["id"],
        owner_user_id=row["owner_user_id"],
        snapshot_id=row["snapshot_id"],
        metadata=SnapshotMetadata.model_validate(metadata),
        created_at=row["created_at"],
    )


def _require_legacy_wire(record: SessionRecord, row: dict) -> None:
    if row.get("transport", 1) == 2:
        raise EmployeeSessionTransportError
    if not legacy_compatible(record.metadata):
        raise EmployeeSessionWireError


def _claim_fence(claim: datetime | None) -> tuple[str, tuple[Any, ...]]:
    """SQL suffix binding a finalize write to the claim (fencing token) it serves."""
    if claim is None:
        return "", ()
    return " AND finalize_requested_at = %s", (claim,)


async def _insert_lineage(cursor: object, record: SessionRecord, lineage: Lineage | None) -> None:
    """The server-derived linkage of a just-stored snapshot (idempotent, insert-only)."""
    if lineage is None:
        return
    parent = lineage.parent or {}
    await cursor.execute(  # type: ignore[attr-defined]
        "INSERT INTO employee_session_lineage "
        "(session_id, owner_user_id, parent_external_session_id, kind, role, depth) "
        "VALUES (%s, %s, %s, %s, %s, %s) ON CONFLICT (session_id) DO NOTHING",
        (
            record.id,
            str(record.owner_user_id),
            parent.get("session_id"),
            parent.get("kind"),
            parent.get("role"),
            parent.get("depth"),
        ),
    )


class EmployeeSessionRepository(BaseRepository):
    """Construct with AppContext.db_pool, never telemetry_db_pool."""

    async def _check_actor(self, cursor: object, actor_user_id: str, domain: str) -> None:
        await cursor.execute(  # type: ignore[attr-defined]
            "SELECT u.id FROM users u WHERE u.id = %s AND u.is_active = TRUE "
            "AND u.role <> 'agent' AND u.agent_slot IS NULL "
            "AND lower(split_part(u.email, '@', 2)) = %s FOR SHARE OF u",
            (actor_user_id, domain),
        )
        if not await cursor.fetchone():  # type: ignore[attr-defined]
            raise EmployeeSessionAccessDeniedError

    async def is_verified_employee(self, actor_user_id: str, domain: str) -> bool:
        try:
            async with self._transaction() as (_, cursor):
                await self._check_actor(cursor, actor_user_id, domain)
        except EmployeeSessionAccessDeniedError:
            return False
        return True

    async def _audit(self, cursor: object, action: str, actor: str, record: SessionRecord) -> None:
        await cursor.execute(  # type: ignore[attr-defined]
            "INSERT INTO employee_session_audit "
            "(action, actor_user_id, owner_user_id, session_id, snapshot_id) "
            "VALUES (%s, %s, %s, %s, %s)",
            (action, actor, str(record.owner_user_id), record.id, record.snapshot_id),
        )

    async def store(
        self,
        actor_user_id: str,
        *,
        snapshot_id: str,
        metadata: SnapshotMetadata,
        repository_identity: str | None,
        ciphertext: bytes,
        domain: str,
        lineage: Lineage | None = None,
    ) -> SessionRecord:
        async with self._transaction() as (_, cursor):
            await self._check_actor(cursor, actor_user_id, domain)
            await cursor.execute(
                "INSERT INTO employee_session_snapshots "
                "(owner_user_id, snapshot_id, provider, external_session_id, "
                "repository_identity, metadata, encrypted_snapshot) "
                "VALUES (%s, %s, %s, %s, %s, %s::jsonb, %s) "
                "ON CONFLICT (owner_user_id, snapshot_id) DO NOTHING",
                (
                    actor_user_id,
                    snapshot_id,
                    metadata.provider,
                    metadata.external_session_id,
                    repository_identity,
                    metadata.model_dump_json(),
                    ciphertext,
                ),
            )
            await cursor.execute(
                f"SELECT {_COLUMNS} FROM employee_session_snapshots "
                "WHERE owner_user_id = %s AND snapshot_id = %s",
                (actor_user_id, snapshot_id),
            )
            record = _record(await cursor.fetchone())
            await _insert_lineage(cursor, record, lineage)
            await self._audit(cursor, "upload", actor_user_id, record)
        return record

    async def get(
        self, session_id: UUID, *, legacy_wire: bool = False, child_capable: bool = True
    ) -> SessionRecord | None:
        """Metadata by ID. A wire-1 caller gets EmployeeSessionTransportError for an
        object-stored row and EmployeeSessionWireError for one it cannot parse; a
        client without the child-session capability gets EmployeeSessionWireError
        for a child-shaped row."""
        rows = await self._execute(
            f"SELECT {_COLUMNS}, transport, artifact_manifest FROM employee_session_snapshots "
            "WHERE id = %s",
            (session_id,),
        )
        if not rows:
            return None
        record = _record(rows[0])
        if legacy_wire:
            _require_legacy_wire(record, rows[0])
        if not child_capable and _child_shaped(record, rows[0].get("artifact_manifest")):
            raise EmployeeSessionWireError
        return record

    async def access_snapshot(
        self,
        actor_user_id: str,
        session_id: UUID,
        *,
        action: str,
        domain: str,
        accept_objects: bool = False,
        legacy_wire: bool = False,
        child_capable: bool = True,
    ) -> tuple[SessionRecord, bytes | ObjectState] | None:
        """Audited access. Version-one pulls (``accept_objects=False``) get
        EmployeeSessionTransportError for object-stored rows BEFORE any audit row; a
        wire-1 client gets it for any object row, and EmployeeSessionWireError for a
        record it cannot parse, also before any audit row."""
        if action not in {"pull", "prepare"}:
            raise ValueError("Unsupported session access action")
        async with self._transaction() as (_, cursor):
            await self._check_actor(cursor, actor_user_id, domain)
            await cursor.execute(
                f"SELECT {_COLUMNS}, encrypted_snapshot, transport, upload_id, "
                "wrapped_data_key, artifact_manifest FROM employee_session_snapshots "
                "WHERE id = %s",
                (session_id,),
            )
            row = await cursor.fetchone()
            if row is None:
                return None
            record = _record(row)
            object_stored = row.get("transport", 1) == 2
            if object_stored and not accept_objects and action == "pull":
                raise EmployeeSessionTransportError
            if legacy_wire:
                _require_legacy_wire(record, row)
            if not child_capable and _child_shaped(record, row.get("artifact_manifest")):
                # Before any audit row: no data key is released for a pull it cannot use.
                raise EmployeeSessionWireError
            await self._audit(cursor, action, actor_user_id, record)
            if object_stored:
                stored: bytes | ObjectState = ObjectState(
                    upload_id=row["upload_id"],
                    owner_user_id=record.owner_user_id,
                    wrapped_data_key=bytes(row["wrapped_data_key"]),
                    artifacts=tuple(_json_value(row["artifact_manifest"])),
                )
            else:
                stored = bytes(row["encrypted_snapshot"])
        return record, stored

    async def object_state(
        self, actor_user_id: str, session_id: UUID, *, domain: str
    ) -> ObjectState | None:
        """Manifest lookup for per-artifact download presigns (no key material is
        returned by this path; the data key is only released by pull).

        Bound to the actor's own audited ``pull`` of the same record within
        ``DOWNLOAD_AFTER_PULL_SECONDS``, so every ciphertext download is covered by a
        recent audit row and a past pull is not a standing download grant.
        """
        async with self._transaction() as (_, cursor):
            await self._check_actor(cursor, actor_user_id, domain)
            await cursor.execute(
                "SELECT s.owner_user_id, s.upload_id, s.wrapped_data_key, s.artifact_manifest "
                "FROM employee_session_snapshots s WHERE s.id = %s AND s.transport = 2 "
                "AND EXISTS (SELECT 1 FROM employee_session_audit a WHERE a.session_id = s.id "
                "AND a.actor_user_id = %s AND a.action = 'pull' "
                "AND a.created_at > CURRENT_TIMESTAMP - make_interval(secs => %s))",
                (session_id, actor_user_id, DOWNLOAD_AFTER_PULL_SECONDS),
            )
            row = await cursor.fetchone()
        if row is None:
            return None
        return ObjectState(
            upload_id=row["upload_id"],
            owner_user_id=row["owner_user_id"],
            wrapped_data_key=bytes(row["wrapped_data_key"]),
            artifacts=tuple(_json_value(row["artifact_manifest"])),
        )

    async def find_snapshot(self, owner_user_id: str, snapshot_id: str) -> SessionRecord | None:
        rows = await self._execute(
            f"SELECT {_COLUMNS} FROM employee_session_snapshots "
            "WHERE owner_user_id = %s AND snapshot_id = %s",
            (owner_user_id, snapshot_id),
        )
        return _record(rows[0]) if rows else None

    async def existing_snapshot_ids(
        self, owner_user_id: str, snapshot_ids: Iterable[str]
    ) -> set[str]:
        """The subset of ``snapshot_ids`` this owner holds as records: one query on the
        (owner_user_id, snapshot_id) unique index. Never matches another owner's row."""
        wanted = list(snapshot_ids)
        if not wanted:
            return set()
        rows = await self._execute(
            "SELECT snapshot_id FROM employee_session_snapshots "
            "WHERE owner_user_id = %s AND snapshot_id = ANY(%s::text[])",
            (owner_user_id, wanted),
        )
        return {str(row["snapshot_id"]) for row in rows}

    async def find_finalizing_upload(self, owner_user_id: str, snapshot_id: str) -> UUID | None:
        """An owner's live upload of the same snapshot that only needs finalize (resume).

        Either a finalize is in flight, or a transient failure released the claim of a
        fully verified upload; both resume with a finalize request, never a re-upload.
        """
        rows = await self._execute(
            "SELECT u.id FROM employee_session_uploads u WHERE u.owner_user_id = %s "
            "AND u.snapshot_id = %s "
            f"AND (u.expires_at > CURRENT_TIMESTAMP OR {_KEY_RELEASED}) "
            "AND (u.status = 'finalizing' OR (u.status = 'pending' "
            "AND jsonb_array_length(u.artifact_manifest) = (SELECT count(*) "
            "FROM employee_session_upload_artifacts a WHERE a.upload_id = u.id))) "
            "ORDER BY u.created_at DESC LIMIT 1",
            (owner_user_id, snapshot_id),
        )
        return rows[0]["id"] if rows else None

    async def key_hold(self, owner_user_id: str, upload_id: UUID) -> bytes | None:
        """The wrapped data key of an owner's upload held for a key problem, else None."""
        rows = await self._execute(
            "SELECT wrapped_data_key FROM employee_session_uploads "
            f"WHERE id = %s AND owner_user_id = %s AND {_KEY_RELEASED_ROW}",
            (upload_id, owner_user_id),
        )
        return bytes(rows[0]["wrapped_data_key"]) if rows else None

    async def drop_key_hold(self, owner_user_id: str, upload_id: UUID) -> None:
        """End a key hold that no current key can ever satisfy: the upload becomes an
        expired, ordinary abandoned upload (never resumed; cleanup reclaims it)."""
        await self._execute(
            "UPDATE employee_session_uploads SET finalize_error = 'finalize_unavailable', "
            "expires_at = LEAST(expires_at, CURRENT_TIMESTAMP) "
            f"WHERE id = %s AND owner_user_id = %s AND {_KEY_RELEASED_ROW}",
            (upload_id, owner_user_id),
        )

    async def create_upload(
        self,
        actor_user_id: str,
        *,
        snapshot_id: str,
        metadata: SnapshotMetadata,
        repository_identity: str | None,
        artifacts: list[dict[str, Any]],
        wrapped_data_key: bytes,
        ttl_seconds: int,
        domain: str,
    ) -> tuple[UUID, datetime]:
        """Always start a new upload (subject to the live-upload cap)."""
        begun = await self.begin_upload(
            actor_user_id,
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

    async def begin_upload(
        self,
        actor_user_id: str,
        *,
        snapshot_id: str,
        metadata: SnapshotMetadata,
        repository_identity: str | None,
        artifacts: list[dict[str, Any]],
        wrapped_data_key: bytes,
        ttl_seconds: int,
        domain: str,
        resume: bool = True,
    ) -> BegunUpload:
        """Resume the owner's unfinished upload of this exact snapshot, else create one.

        With ``resume``, a live ``pending`` upload of the same owner, snapshot and
        artifact manifest (same order: indexes bind object keys and ciphertext) is
        handed back with a refreshed TTL (capped at MAX_RESUMED_UPLOAD_AGE_SECONDS
        after it was created, and never shortened; one within
        MIN_RESUMED_UPLOAD_REMAINING_SECONDS of that ceiling is expired instead and a
        fresh upload is created), its stored wrapped key and
        manifest, and is never counted against the live-upload cap: a client retrying
        after failed artifact uploads finishes the upload it already holds. Uploads held for a
        worker key problem are fully verified and resume through finalize instead.
        Everything runs under the owner's advisory lock, so concurrent begins of one
        snapshot get the same upload and the cap stays exact.
        """
        async with self._transaction() as (_, cursor):
            await self._check_actor(cursor, actor_user_id, domain)
            # Serialize one owner's upload creation so the live-upload cap is exact.
            await cursor.execute(
                "SELECT pg_advisory_xact_lock(hashtext('employee_session_uploads:' || %s))",
                (actor_user_id,),
            )
            if resume:
                await cursor.execute(
                    "SELECT id, wrapped_data_key, artifact_manifest, "
                    "created_at + make_interval(secs => %s) "
                    "<= CURRENT_TIMESTAMP + make_interval(secs => %s) AS near_ceiling "
                    "FROM employee_session_uploads WHERE owner_user_id = %s "
                    "AND snapshot_id = %s AND status = 'pending' "
                    "AND expires_at > CURRENT_TIMESTAMP AND artifact_manifest = %s::jsonb "
                    f"AND NOT {_KEY_RELEASED_ROW} "
                    "ORDER BY created_at DESC LIMIT 1 FOR UPDATE",
                    (
                        MAX_RESUMED_UPLOAD_AGE_SECONDS,
                        MIN_RESUMED_UPLOAD_REMAINING_SECONDS,
                        actor_user_id,
                        snapshot_id,
                        json.dumps(artifacts),
                    ),
                )
                found = await cursor.fetchone()
                if found is not None and found["near_ceiling"]:
                    # Too close to its age ceiling to finish: expire it now (it stops
                    # holding a live-upload slot; cleanup reclaims its objects) and
                    # create a fresh upload below.
                    await cursor.execute(
                        "UPDATE employee_session_uploads SET expires_at = "
                        "LEAST(expires_at, CURRENT_TIMESTAMP) "
                        "WHERE id = %s AND owner_user_id = %s AND status = 'pending'",
                        (found["id"], actor_user_id),
                    )
                    found = None
                if found is not None:
                    # Extend to now + TTL, but not past the age ceiling; GREATEST keeps
                    # a later expiry already on the row (never shortened by a resume).
                    await cursor.execute(
                        "UPDATE employee_session_uploads SET expires_at = GREATEST(expires_at, "
                        "LEAST(CURRENT_TIMESTAMP + make_interval(secs => %s), "
                        "created_at + make_interval(secs => %s))) "
                        "WHERE id = %s AND owner_user_id = %s RETURNING expires_at",
                        (
                            ttl_seconds,
                            MAX_RESUMED_UPLOAD_AGE_SECONDS,
                            found["id"],
                            actor_user_id,
                        ),
                    )
                    return BegunUpload(
                        id=found["id"],
                        expires_at=(await cursor.fetchone())["expires_at"],
                        wrapped_data_key=bytes(found["wrapped_data_key"]),
                        artifacts=tuple(_json_value(found["artifact_manifest"])),
                        resumed=True,
                    )
            await cursor.execute(
                "SELECT count(*) AS live FROM employee_session_uploads WHERE owner_user_id = %s "
                "AND status IN ('pending', 'finalizing') AND expires_at > CURRENT_TIMESTAMP",
                (actor_user_id,),
            )
            if (await cursor.fetchone())["live"] >= MAX_LIVE_UPLOADS_PER_OWNER:
                raise EmployeeSessionUploadQuotaError
            await cursor.execute(
                "INSERT INTO employee_session_uploads "
                "(owner_user_id, snapshot_id, repository_identity, metadata, artifact_manifest, "
                "wrapped_data_key, expires_at) VALUES (%s, %s, %s, %s::jsonb, %s::jsonb, %s, "
                "CURRENT_TIMESTAMP + make_interval(secs => %s)) RETURNING id, expires_at",
                (
                    actor_user_id,
                    snapshot_id,
                    repository_identity,
                    metadata.model_dump_json(),
                    json.dumps(artifacts),
                    wrapped_data_key,
                    ttl_seconds,
                ),
            )
            row = await cursor.fetchone()
        return BegunUpload(
            id=row["id"],
            expires_at=row["expires_at"],
            wrapped_data_key=wrapped_data_key,
            artifacts=tuple(artifacts),
            resumed=False,
        )

    async def abandon_upload(self, owner_user_id: str, upload_id: UUID) -> None:
        """Expire an owner's pending upload now so cleanup reclaims it after the grace
        (used when its wrapped data key can no longer be unwrapped)."""
        await self._execute(
            "UPDATE employee_session_uploads SET expires_at = LEAST(expires_at, "
            "CURRENT_TIMESTAMP) WHERE id = %s AND owner_user_id = %s AND status = 'pending'",
            (upload_id, owner_user_id),
        )

    async def get_upload(
        self, actor_user_id: str, upload_id: UUID, *, domain: str
    ) -> PendingUpload | None:
        """Owner-only: another employee's upload ID is indistinguishable from a missing one."""
        async with self._transaction() as (_, cursor):
            await self._check_actor(cursor, actor_user_id, domain)
            await cursor.execute(
                "SELECT id, owner_user_id, snapshot_id, metadata, repository_identity, "
                "artifact_manifest, wrapped_data_key FROM employee_session_uploads "
                "WHERE id = %s AND owner_user_id = %s AND status = 'pending' "
                "AND expires_at > CURRENT_TIMESTAMP",
                (upload_id, actor_user_id),
            )
            row = await cursor.fetchone()
            if row is None:
                return None
            await cursor.execute(
                "SELECT artifact_index FROM employee_session_upload_artifacts WHERE upload_id = %s",
                (upload_id,),
            )
            verified = frozenset(item["artifact_index"] for item in await cursor.fetchall())
        return PendingUpload(
            id=row["id"],
            owner_user_id=row["owner_user_id"],
            snapshot_id=row["snapshot_id"],
            metadata=_json_value(row["metadata"]),
            repository_identity=row["repository_identity"],
            artifacts=tuple(_json_value(row["artifact_manifest"])),
            wrapped_data_key=bytes(row["wrapped_data_key"]),
            verified=verified,
        )

    async def mark_artifact_verified(
        self, actor_user_id: str, upload_id: UUID, index: int, *, domain: str
    ) -> None:
        async with self._transaction() as (_, cursor):
            await self._check_actor(cursor, actor_user_id, domain)
            await cursor.execute(
                "INSERT INTO employee_session_upload_artifacts (upload_id, artifact_index) "
                "SELECT id, %s FROM employee_session_uploads WHERE id = %s "
                "AND owner_user_id = %s AND status = 'pending' "
                "ON CONFLICT (upload_id, artifact_index) DO NOTHING",
                (index, upload_id, actor_user_id),
            )

    async def _finalize_state(
        self,
        cursor: object,
        row: dict[str, Any],
        *,
        dispatch: bool = False,
        claim: datetime | None = None,
    ) -> FinalizeState:
        record = None
        if row["status"] == "finalized" and row["session_id"] is not None:
            await cursor.execute(  # type: ignore[attr-defined]
                f"SELECT {_COLUMNS} FROM employee_session_snapshots WHERE id = %s",
                (row["session_id"],),
            )
            found = await cursor.fetchone()  # type: ignore[attr-defined]
            record = _record(found) if found else None
        return FinalizeState(
            upload_id=row["id"],
            status=row["status"],
            record=record,
            error=row["finalize_error"],
            dispatch=dispatch,
            claim=claim,
            admission=row.get("finalize_admission"),
        )

    async def request_finalize(
        self,
        actor_user_id: str,
        upload_id: UUID,
        *,
        domain: str,
        lease_seconds: int = FINALIZE_LEASE_SECONDS,
    ) -> FinalizeState | None:
        """Idempotently claim an owner's fully verified upload for finalize.

        Finalized/failed uploads report their outcome; a fresh ``finalizing`` claim is
        left alone (no second job); a pending or stale claim is (re)claimed with
        ``dispatch=True``. Missing, foreign and expired-unfinished uploads are None.
        """
        async with self._transaction() as (_, cursor):
            await self._check_actor(cursor, actor_user_id, domain)
            await cursor.execute(
                "SELECT id, status, session_id, finalize_error, finalize_admission, "
                "artifact_manifest, "
                f"(expires_at > CURRENT_TIMESTAMP OR {_KEY_RELEASED_ROW}) AS live, "
                "(finalize_requested_at IS NULL OR finalize_requested_at < "
                "CURRENT_TIMESTAMP - make_interval(secs => %s)) AS lease_free "
                "FROM employee_session_uploads WHERE id = %s AND owner_user_id = %s FOR UPDATE",
                (lease_seconds, upload_id, actor_user_id),
            )
            row = await cursor.fetchone()
            if row is None:
                return None
            if row["status"] in {"finalized", "failed"}:
                return await self._finalize_state(cursor, row)
            if not row["live"]:
                return None
            if row["status"] == "finalizing" and not row["lease_free"]:
                return await self._finalize_state(cursor, row)
            await cursor.execute(
                "SELECT count(*) AS verified FROM employee_session_upload_artifacts "
                "WHERE upload_id = %s",
                (upload_id,),
            )
            if (await cursor.fetchone())["verified"] != len(_json_value(row["artifact_manifest"])):
                raise EmployeeSessionTransportError
            # The claim outlives its lease on the row: a finalize claimed near the
            # upload TTL must not do all its work and then find the row expired. A
            # key-held upload resumed (possibly past expiry) gets a fresh upload TTL:
            # the claim clears its key marker, so one routine release (enqueue or
            # storage blip) must not leave it moments from cleanup. SET expressions
            # read the row as it was before this update.
            await cursor.execute(
                "UPDATE employee_session_uploads SET status = 'finalizing', "
                "finalize_requested_at = clock_timestamp(), finalize_error = NULL, "
                "expires_at = GREATEST(expires_at, "
                "CURRENT_TIMESTAMP + make_interval(secs => %s), "
                f"CASE WHEN {_KEY_RELEASED_ROW} "
                "THEN CURRENT_TIMESTAMP + make_interval(secs => %s) END) "
                "WHERE id = %s RETURNING finalize_requested_at",
                (lease_seconds, UPLOAD_TTL_SECONDS, upload_id),
            )
            claim = (await cursor.fetchone())["finalize_requested_at"]
            return await self._finalize_state(
                cursor,
                {**row, "status": "finalizing", "finalize_error": None},
                dispatch=True,
                claim=claim,
            )

    async def finalize_status(
        self, actor_user_id: str, upload_id: UUID, *, domain: str
    ) -> FinalizeState | None:
        """Owner-only progress read; another employee's upload ID reads as missing."""
        async with self._transaction() as (_, cursor):
            await self._check_actor(cursor, actor_user_id, domain)
            await cursor.execute(
                "SELECT id, status, session_id, finalize_error, finalize_admission, "
                f"(expires_at > CURRENT_TIMESTAMP OR {_KEY_RELEASED_ROW}) AS live "
                "FROM employee_session_uploads "
                "WHERE id = %s AND owner_user_id = %s",
                (upload_id, actor_user_id),
            )
            row = await cursor.fetchone()
            if row is None or (row["status"] not in {"finalized", "failed"} and not row["live"]):
                return None
            return await self._finalize_state(cursor, row)

    async def load_finalizing(
        self, owner_user_id: str, upload_id: UUID, *, claim: datetime | None = None
    ) -> PendingUpload | None:
        """Worker read of a claimed, unexpired upload (the claim already checked the actor).

        With ``claim``, only the claim that enqueued this job qualifies.
        """
        fence, params = _claim_fence(claim)
        async with self._transaction() as (_, cursor):
            await cursor.execute(
                "SELECT id, owner_user_id, snapshot_id, metadata, repository_identity, "
                "artifact_manifest, wrapped_data_key FROM employee_session_uploads "
                "WHERE id = %s AND owner_user_id = %s AND status = 'finalizing' "
                "AND expires_at > CURRENT_TIMESTAMP" + fence,
                (upload_id, owner_user_id, *params),
            )
            row = await cursor.fetchone()
            if row is None:
                return None
            await cursor.execute(
                "SELECT artifact_index FROM employee_session_upload_artifacts WHERE upload_id = %s",
                (upload_id,),
            )
            verified = frozenset(item["artifact_index"] for item in await cursor.fetchall())
        return PendingUpload(
            id=row["id"],
            owner_user_id=row["owner_user_id"],
            snapshot_id=row["snapshot_id"],
            metadata=_json_value(row["metadata"]),
            repository_identity=row["repository_identity"],
            artifacts=tuple(_json_value(row["artifact_manifest"])),
            wrapped_data_key=bytes(row["wrapped_data_key"]),
            verified=verified,
        )

    async def release_finalize(
        self, owner_user_id: str, upload_id: UUID, code: str, *, claim: datetime | None = None
    ) -> None:
        """Transient failure: return the claim so the owner's next request retries."""
        fence, params = _claim_fence(claim)
        await self._execute(
            "UPDATE employee_session_uploads SET status = 'pending', "
            "finalize_requested_at = NULL, finalize_error = %s "
            "WHERE id = %s AND owner_user_id = %s AND status = 'finalizing'" + fence,
            (code, upload_id, owner_user_id, *params),
        )

    async def fail_finalize(
        self,
        owner_user_id: str,
        upload_id: UUID,
        code: str,
        *,
        claim: datetime | None = None,
        admission: str | None = None,
    ) -> None:
        """Deterministic content failure: record it (with the admission identity of
        the build that reached it) and expire now so cleanup reclaims the objects after
        the grace period. With ``claim``, only that claim may fail."""
        if claim is None:
            fence, params = " AND status IN ('pending', 'finalizing')", ()
        else:
            fence, params = _claim_fence(claim)
            fence = " AND status = 'finalizing'" + fence
        await self._execute(
            "UPDATE employee_session_uploads SET status = 'failed', finalize_error = %s, "
            "finalize_admission = %s, expires_at = LEAST(expires_at, CURRENT_TIMESTAMP) "
            "WHERE id = %s AND owner_user_id = %s" + fence,
            (code, admission, upload_id, owner_user_id, *params),
        )

    async def finalize_upload(
        self,
        actor_user_id: str,
        upload_id: UUID,
        *,
        domain: str,
        claim: datetime | None = None,
        lineage: Lineage | None = None,
    ) -> SessionRecord | None:
        """Append the immutable snapshot row for a claimed, fully hash-verified upload
        (with its server-derived lineage, in the same transaction)."""
        fence, params = _claim_fence(claim)
        async with self._transaction() as (_, cursor):
            await self._check_actor(cursor, actor_user_id, domain)
            await cursor.execute(
                "SELECT id, snapshot_id, metadata, repository_identity, artifact_manifest, "
                "wrapped_data_key FROM employee_session_uploads WHERE id = %s "
                "AND owner_user_id = %s AND status = 'finalizing' "
                "AND expires_at > CURRENT_TIMESTAMP" + fence + " FOR UPDATE",
                (upload_id, actor_user_id, *params),
            )
            upload = await cursor.fetchone()
            if upload is None:
                return None
            artifacts = _json_value(upload["artifact_manifest"])
            await cursor.execute(
                "SELECT count(*) AS verified FROM employee_session_upload_artifacts "
                "WHERE upload_id = %s",
                (upload_id,),
            )
            if (await cursor.fetchone())["verified"] != len(artifacts):
                raise EmployeeSessionTransportError
            metadata = SnapshotMetadata.model_validate(_json_value(upload["metadata"]))
            await cursor.execute(
                "INSERT INTO employee_session_snapshots "
                "(owner_user_id, snapshot_id, provider, external_session_id, "
                "repository_identity, metadata, encrypted_snapshot, transport, upload_id, "
                "wrapped_data_key, artifact_manifest) "
                "VALUES (%s, %s, %s, %s, %s, %s::jsonb, NULL, 2, %s, %s, %s::jsonb) "
                "ON CONFLICT (owner_user_id, snapshot_id) DO NOTHING",
                (
                    actor_user_id,
                    upload["snapshot_id"],
                    metadata.provider,
                    metadata.external_session_id,
                    upload["repository_identity"],
                    metadata.model_dump_json(),
                    upload_id,
                    bytes(upload["wrapped_data_key"]),
                    json.dumps(artifacts),
                ),
            )
            await cursor.execute(
                f"SELECT {_COLUMNS} FROM employee_session_snapshots "
                "WHERE owner_user_id = %s AND snapshot_id = %s",
                (actor_user_id, upload["snapshot_id"]),
            )
            record = _record(await cursor.fetchone())
            await _insert_lineage(cursor, record, lineage)
            await cursor.execute(
                "UPDATE employee_session_uploads SET status = 'finalized', session_id = %s, "
                "finalize_error = NULL WHERE id = %s",
                (record.id, upload_id),
            )
            await self._audit(cursor, "upload", actor_user_id, record)
        return record

    @asynccontextmanager
    async def abandoned_uploads(
        self,
        *,
        grace_seconds: int,
        limit: int,
        exclude: Iterable[UUID] = (),
    ) -> AsyncIterator[UploadCleanupBatch]:
        """Lock a bounded batch of cleanup candidates for the life of the context.

        Candidates expired more than ``grace_seconds`` ago (so no presigned PUT minted
        before expiry can still land) AND are referenced by no snapshot: pending
        uploads that were abandoned or failed finalize, and finalized uploads that
        lost the duplicate-snapshot race. ``SKIP LOCKED`` makes concurrent runs take
        disjoint batches; the lock is held while the caller deletes objects, and
        ``remove`` deletes the row in the same transaction.
        """
        if type(limit) is not int or not 1 <= limit <= 100:
            raise ValueError("Invalid cleanup batch size")
        if type(grace_seconds) is not int or grace_seconds < 0:
            raise ValueError("Invalid cleanup grace")
        async with self._transaction() as (_, cursor):
            await cursor.execute("SET LOCAL lock_timeout = '5s'")
            await cursor.execute(
                "SELECT u.id, u.owner_user_id, u.status FROM employee_session_uploads u "
                "WHERE u.expires_at < CURRENT_TIMESTAMP - make_interval(secs => %s) "
                f"AND NOT (u.id = ANY(%s::uuid[])) AND {_UNREFERENCED} AND {_NOT_KEY_HELD} "
                "ORDER BY u.expires_at, u.id LIMIT %s FOR UPDATE OF u SKIP LOCKED",
                (grace_seconds, [UUID(str(item)) for item in exclude], limit),
            )
            rows = await cursor.fetchall()
            yield UploadCleanupBatch(
                cursor,
                [
                    AbandonedUpload(
                        id=row["id"], owner_user_id=row["owner_user_id"], status=row["status"]
                    )
                    for row in rows
                ],
            )

    async def known_upload_ids(self, upload_ids: Iterable[UUID]) -> set[UUID]:
        """IDs that still have an upload row OR are referenced by a snapshot row."""
        ids = list({UUID(str(item)) for item in upload_ids})
        if not ids:
            return set()
        rows = await self._execute(
            "SELECT id AS upload_id FROM employee_session_uploads WHERE id = ANY(%s::uuid[]) "
            "UNION SELECT upload_id FROM employee_session_snapshots "
            "WHERE upload_id = ANY(%s::uuid[])",
            (ids, ids),
        )
        return {UUID(str(row["upload_id"])) for row in rows}

    async def list_records(
        self,
        *,
        repository_identity: str | None = None,
        provider: str | None = None,
        owner_user_id: str | None = None,
        text: str | None = None,
        limit: int = 50,
        before: tuple[datetime, UUID] | None = None,
        legacy_wire: bool = False,
        include_children: bool = False,
        child_capable: bool = True,
    ) -> list[SessionRecord]:
        """``include_children`` (exact owner + session lookups only, see the service)
        also returns child sessions, which discovery never shows on their own."""
        if type(limit) is not int or not 1 <= limit <= MAX_PAGE_SIZE:
            raise ValueError("Invalid session page size")
        # Filtered in SQL, not after the query, so a wire-1 page still fills to
        # ``limit`` and its keyset cursor stays exact.
        predicates: list[str] = [_LEGACY_WIRE_ROWS] if legacy_wire else []
        args: list[object] = []
        if not child_capable:
            predicates.append(_PRE_CHILD_ROWS)
        if not include_children:
            predicates.append(_NOT_A_CHILD)
        elif text is not None:
            # An exact lookup of one session (with its own child snapshots), never a
            # substring search that would also match every child naming it as parent.
            predicates.append("external_session_id = %s")
            args.append(text)
        for column, value in (
            ("repository_identity", repository_identity),
            ("provider", provider),
            ("owner_user_id", owner_user_id),
        ):
            if value is not None:
                predicates.append(f"{column} = %s")
                args.append(value)
        if text is not None:
            predicates.append("strpos(lower(metadata::text), lower(%s)) > 0")
            args.append(text)
        if before is not None:
            predicates.append("(created_at, id) < (%s, %s)")
            args.extend(before)
        where = " WHERE " + " AND ".join(predicates) if predicates else ""
        rows = await self._execute(
            f"SELECT {_COLUMNS} FROM employee_session_snapshots{where} "
            "ORDER BY created_at DESC, id DESC LIMIT %s",
            (*args, limit),
        )
        return [_record(row) for row in rows]

    async def children(
        self, owner_user_id: str, parent_external_session_id: str
    ) -> list[SessionChild]:
        """The newest snapshot of every child session the server linked to this parent:
        same owner, Codex, the parent's external session ID. Matched at read time, so
        a child stored before its parent appears once the parent exists."""
        rows = await self._execute(
            "SELECT * FROM (SELECT DISTINCT ON (s.external_session_id) s.id, "
            "s.owner_user_id, s.snapshot_id, s.metadata, s.created_at, l.kind, l.role, "
            "l.depth FROM employee_session_lineage l "
            "JOIN employee_session_snapshots s ON s.id = l.session_id "
            "WHERE l.owner_user_id = %s AND l.parent_external_session_id = %s "
            "AND s.owner_user_id = %s AND s.provider = 'codex' "
            "ORDER BY s.external_session_id, s.created_at DESC, s.id DESC) newest "
            "ORDER BY created_at DESC, id DESC LIMIT %s",
            (owner_user_id, parent_external_session_id, owner_user_id, MAX_CHILDREN),
        )
        return [SessionChild(_record(row), row["kind"], row["role"], row["depth"]) for row in rows]

    async def artifact_paths(self, session_id: UUID) -> tuple[str, ...] | None:
        """Native artifact paths of an object-stored snapshot (server-verified at
        finalize; never content), or None for an inline row."""
        rows = await self._execute(
            "SELECT artifact_manifest FROM employee_session_snapshots "
            "WHERE id = %s AND transport = 2",
            (session_id,),
        )
        if not rows:
            return None
        manifest = _json_value(rows[0]["artifact_manifest"])
        return tuple(str(item["path"]) for item in manifest)

    async def lineage_candidates(
        self, limit: int, *, after: tuple[datetime, UUID] | None = None
    ) -> list[LineageCandidate]:
        """Codex snapshots stored without a lineage row, oldest first, after the
        keyset cursor (so a row that keeps failing never blocks the rest)."""
        if type(limit) is not int or not 1 <= limit <= 100:
            raise ValueError("Invalid lineage batch size")
        keyset, args = (
            ("", ()) if after is None else (" AND (s.created_at, s.id) > (%s, %s)", after)
        )
        rows = await self._execute(
            "SELECT s.id, s.owner_user_id, s.snapshot_id, s.metadata, s.created_at, "
            "s.transport, s.upload_id, s.wrapped_data_key, s.artifact_manifest, "
            "s.encrypted_snapshot FROM employee_session_snapshots s "
            "WHERE s.provider = 'codex' AND NOT EXISTS "
            "(SELECT 1 FROM employee_session_lineage l WHERE l.session_id = s.id)"
            + keyset
            + " ORDER BY s.created_at, s.id LIMIT %s",
            (*args, limit),
        )
        return [
            LineageCandidate(
                id=row["id"],
                owner_user_id=str(row["owner_user_id"]),
                snapshot_id=row["snapshot_id"],
                metadata=_json_value(row["metadata"]),
                created_at=row["created_at"],
                transport=int(row["transport"]),
                upload_id=row["upload_id"],
                wrapped_data_key=(
                    bytes(row["wrapped_data_key"]) if row["wrapped_data_key"] else None
                ),
                artifacts=tuple(_json_value(row["artifact_manifest"]) or ()),
                encrypted_snapshot=(
                    bytes(row["encrypted_snapshot"]) if row["encrypted_snapshot"] else None
                ),
            )
            for row in rows
        ]

    async def record_lineage(self, session_id: UUID, owner_user_id: str, lineage: Lineage) -> None:
        """Backfill one stored snapshot's server-derived lineage (idempotent)."""
        async with self._transaction() as (_, cursor):
            await cursor.execute(
                f"SELECT {_COLUMNS} FROM employee_session_snapshots "
                "WHERE id = %s AND owner_user_id = %s AND provider = 'codex'",
                (session_id, owner_user_id),
            )
            row = await cursor.fetchone()
            if row is not None:
                await _insert_lineage(cursor, _record(row), lineage)
