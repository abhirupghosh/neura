"""Raw-SQL main-DB storage; immutable ciphertext and transactional identity-only audit."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any
from uuid import UUID

from neura.db.repositories.base import BaseRepository
from neura.sessions.models import SessionRecord, SnapshotMetadata

_COLUMNS = "id, owner_user_id, snapshot_id, metadata, created_at"
MAX_PAGE_SIZE = 100


class EmployeeSessionAccessDeniedError(Exception):
    """Current main-DB employee verification is absent."""


class EmployeeSessionTransportError(Exception):
    """A version-one caller asked for bytes of an object-stored (version-two) snapshot."""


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
            await self._audit(cursor, "upload", actor_user_id, record)
        return record

    async def get(self, session_id: UUID) -> SessionRecord | None:
        rows = await self._execute(
            f"SELECT {_COLUMNS} FROM employee_session_snapshots WHERE id = %s",
            (session_id,),
        )
        return _record(rows[0]) if rows else None

    async def access_snapshot(
        self,
        actor_user_id: str,
        session_id: UUID,
        *,
        action: str,
        domain: str,
        accept_objects: bool = False,
    ) -> tuple[SessionRecord, bytes | ObjectState] | None:
        """Audited access. Version-one callers (``accept_objects=False``) get
        EmployeeSessionTransportError for object-stored rows BEFORE any audit row."""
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
        """Unaudited manifest lookup for per-artifact download presigns (no key material
        is returned to callers by this path; the data key is only released by pull)."""
        async with self._transaction() as (_, cursor):
            await self._check_actor(cursor, actor_user_id, domain)
            await cursor.execute(
                "SELECT owner_user_id, upload_id, wrapped_data_key, artifact_manifest "
                "FROM employee_session_snapshots WHERE id = %s AND transport = 2",
                (session_id,),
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
        async with self._transaction() as (_, cursor):
            await self._check_actor(cursor, actor_user_id, domain)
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
        return row["id"], row["expires_at"]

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

    async def finalize_upload(
        self, actor_user_id: str, upload_id: UUID, *, domain: str
    ) -> SessionRecord | None:
        """Append the immutable snapshot row once every artifact was hash-verified."""
        async with self._transaction() as (_, cursor):
            await self._check_actor(cursor, actor_user_id, domain)
            await cursor.execute(
                "SELECT id, snapshot_id, metadata, repository_identity, artifact_manifest, "
                "wrapped_data_key FROM employee_session_uploads WHERE id = %s "
                "AND owner_user_id = %s AND status = 'pending' "
                "AND expires_at > CURRENT_TIMESTAMP FOR UPDATE",
                (upload_id, actor_user_id),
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
            await cursor.execute(
                "UPDATE employee_session_uploads SET status = 'finalized', session_id = %s "
                "WHERE id = %s",
                (record.id, upload_id),
            )
            await self._audit(cursor, "upload", actor_user_id, record)
        return record

    async def list_records(
        self,
        *,
        repository_identity: str | None = None,
        provider: str | None = None,
        owner_user_id: str | None = None,
        text: str | None = None,
        limit: int = 50,
        before: tuple[datetime, UUID] | None = None,
    ) -> list[SessionRecord]:
        if type(limit) is not int or not 1 <= limit <= MAX_PAGE_SIZE:
            raise ValueError("Invalid session page size")
        predicates: list[str] = []
        args: list[object] = []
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
