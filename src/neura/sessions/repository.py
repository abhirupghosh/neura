"""Raw-SQL main-DB storage; immutable ciphertext and transactional identity-only audit."""

from __future__ import annotations

import json
from datetime import datetime
from uuid import UUID

from neura.db.repositories.base import BaseRepository
from neura.sessions.models import SessionRecord, SnapshotMetadata

_COLUMNS = "id, owner_user_id, snapshot_id, metadata, created_at"
MAX_PAGE_SIZE = 100


class EmployeeSessionAccessDeniedError(Exception):
    """Current main-DB employee verification is absent."""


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
    ) -> tuple[SessionRecord, bytes] | None:
        if action not in {"pull", "prepare"}:
            raise ValueError("Unsupported session access action")
        async with self._transaction() as (_, cursor):
            await self._check_actor(cursor, actor_user_id, domain)
            await cursor.execute(
                f"SELECT {_COLUMNS}, encrypted_snapshot FROM employee_session_snapshots "
                "WHERE id = %s",
                (session_id,),
            )
            row = await cursor.fetchone()
            if row is None:
                return None
            record = _record(row)
            await self._audit(cursor, action, actor_user_id, record)
            ciphertext = bytes(row["encrypted_snapshot"])
        return record, ciphertext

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
