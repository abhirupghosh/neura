"""SQL for agent-mesh messages. Does not import the registry repository."""

from __future__ import annotations

import hashlib
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

from neura.db.connection import PoolNotConnectedError
from neura.db.repositories.base import BaseRepository
from neura.db.tenant_context import DEFAULT_TENANT_ID, tenant_scope

_UUIDS = frozenset(
    {
        "id",
        "thread_id",
        "reply_to",
        "from_session_id",
        "session_id",
        "host_id",
        "message_id",
        "delivery_id",
    }
)
_TIMES = frozenset(
    {
        "created_at",
        "dnd_until",
        "host_last_seen_at",
        "dispatched_at",
        "delivered_at",
        "escalated_at",
    }
)
_MAIL = (
    "SELECT d.id AS delivery_id, d.message_id, d.recipient_user_id, d.session_id, "
    "d.route, d.status, d.created_at, d.escalated_at, m.kind, m.body, m.from_user_id, "
    "m.to_type, s.tool AS session_tool, s.repo AS session_repo, p.dnd_until "
    "FROM agent_mesh_deliveries d "
    "JOIN agent_mesh_messages m ON m.id = d.message_id "
    "LEFT JOIN agent_mesh_sessions s ON s.id = d.session_id "
    "LEFT JOIN agent_mesh_prefs p ON p.tenant_id = d.tenant_id "
    "AND p.user_id = d.recipient_user_id "
)
_MSG = (
    "id,tenant_id,thread_id,reply_to,depth,kind,body,from_type,from_user_id,"
    "from_session_id,to_type,to_ref,wake_requested,idempotency_key,created_at"
)
_DEL = "id,tenant_id,message_id,recipient_user_id,session_id,host_id,route,status,created_at"
_SESSION = (
    "SELECT s.*, h.last_seen_at AS host_last_seen_at FROM agent_mesh_sessions s "
    "JOIN agent_mesh_hosts h ON h.id = s.host_id "
)


def _now() -> datetime:
    return datetime.now(UTC)


def _ph(count: int) -> str:
    return ",".join(f"${index}" for index in range(1, count + 1))


def _rec(row: Any) -> dict[str, Any] | None:
    if row is None:
        return None
    data = dict(row)
    for key, val in list(data.items()):
        if isinstance(val, str) and key in _UUIDS:
            data[key] = UUID(val)
        elif isinstance(val, str) and key in _TIMES:
            data[key] = datetime.fromisoformat(val)
        elif key == "wake_requested" and isinstance(val, int):
            data[key] = bool(val)
    return data


class AgentMeshMessageRepository(BaseRepository):
    @asynccontextmanager
    async def _scoped(self, tenant_id: str) -> AsyncIterator[Any]:
        if self._db.pool is None:
            raise PoolNotConnectedError
        async with (
            self._db.pool.acquire() as conn,
            conn.transaction(),
            tenant_scope(conn, tenant_id),
        ):
            yield conn

    async def _one(self, sql: str, *args: Any, tenant_id: str = DEFAULT_TENANT_ID) -> dict | None:
        async with self._scoped(tenant_id) as conn:
            return _rec(await conn.fetchrow(sql, *args))

    async def _count(self, sql: str, *args: Any, tenant_id: str = DEFAULT_TENANT_ID) -> int:
        async with self._scoped(tenant_id) as conn:
            row = await conn.fetchrow(sql, *args)
        return int(row["n"])

    async def _many(self, sql: str, *args: Any, tenant_id: str = DEFAULT_TENANT_ID) -> list[dict]:
        async with self._scoped(tenant_id) as conn:
            rows = await conn.fetch(sql, *args)
        return [row for row in (_rec(item) for item in rows) if row is not None]

    async def get_host(self, host_id: UUID, *, tenant_id: str = DEFAULT_TENANT_ID) -> dict | None:
        sql = "SELECT * FROM agent_mesh_hosts WHERE id = $1 AND tenant_id = $2"
        return await self._one(sql, host_id, tenant_id, tenant_id=tenant_id)

    async def get_session(
        self, session_id: UUID, *, tenant_id: str = DEFAULT_TENANT_ID
    ) -> dict | None:
        sql = _SESSION + "WHERE s.id = $1 AND s.tenant_id = $2"
        return await self._one(sql, session_id, tenant_id, tenant_id=tenant_id)

    async def find_session_by_external(
        self,
        user_id: str,
        tool: str,
        external_session_id: str,
        *,
        tenant_id: str = DEFAULT_TENANT_ID,
    ) -> dict | None:
        sql = (
            _SESSION + "WHERE s.user_id = $1 AND s.tool = $2 AND s.external_session_id = $3 "
            "AND s.state <> 'gone' AND s.tenant_id = $4 ORDER BY s.last_seen_at DESC LIMIT 1"
        )
        return await self._one(
            sql, user_id, tool, external_session_id, tenant_id, tenant_id=tenant_id
        )

    async def live_sessions_for_ticket(
        self, ticket_id: str, *, tenant_id: str = DEFAULT_TENANT_ID
    ) -> list[dict]:
        sql = _SESSION + "WHERE s.ticket_id = $1 AND s.state <> 'gone' AND s.tenant_id = $2"
        async with self._scoped(tenant_id) as conn:
            rows = await conn.fetch(sql, ticket_id, tenant_id)
        return [row for row in (_rec(item) for item in rows) if row is not None]

    async def get_message(
        self, message_id: UUID, *, tenant_id: str = DEFAULT_TENANT_ID
    ) -> dict | None:
        sql = "SELECT * FROM agent_mesh_messages WHERE id = $1 AND tenant_id = $2"
        return await self._one(sql, message_id, tenant_id, tenant_id=tenant_id)

    async def get_by_idempotency_key(
        self, from_user_id: str, key: str, *, tenant_id: str = DEFAULT_TENANT_ID
    ) -> dict | None:
        async with self._scoped(tenant_id) as conn:
            message = _rec(
                await conn.fetchrow(
                    "SELECT * FROM agent_mesh_messages WHERE from_user_id = $1 "
                    "AND idempotency_key = $2 AND tenant_id = $3",
                    from_user_id,
                    key,
                    tenant_id,
                )
            )
            if message is None:
                return None
            grouped = await self._deliveries(conn, [message["id"]])
            message["deliveries"] = grouped.get(message["id"], [])
            return message

    async def count_agent_messages_since(
        self, from_user_id: str, since: datetime, *, tenant_id: str = DEFAULT_TENANT_ID
    ) -> int:
        sql = (
            "SELECT count(*) AS n FROM agent_mesh_messages WHERE from_user_id = $1 "
            "AND from_type = 'agent' AND created_at >= $2 AND tenant_id = $3"
        )
        return await self._count(sql, from_user_id, since, tenant_id, tenant_id=tenant_id)

    async def count_wakes_since(
        self, session_id: UUID, since: datetime, *, tenant_id: str = DEFAULT_TENANT_ID
    ) -> int:
        sql = (
            "SELECT count(*) AS n FROM agent_mesh_deliveries WHERE session_id = $1 "
            "AND route = 'wake' AND created_at >= $2 AND tenant_id = $3"
        )
        return await self._count(sql, session_id, since, tenant_id, tenant_id=tenant_id)

    async def get_dnd_until(
        self, user_id: str, *, tenant_id: str = DEFAULT_TENANT_ID
    ) -> datetime | None:
        sql = "SELECT dnd_until FROM agent_mesh_prefs WHERE user_id = $1 AND tenant_id = $2"
        row = await self._one(sql, user_id, tenant_id, tenant_id=tenant_id)
        return None if row is None else row["dnd_until"]

    async def set_dnd(
        self, user_id: str, until: datetime | None, *, tenant_id: str = DEFAULT_TENANT_ID
    ) -> datetime | None:
        row = await self._one(
            "INSERT INTO agent_mesh_prefs (tenant_id, user_id, dnd_until, updated_at) "
            "VALUES ($1, $2, $3, $4) ON CONFLICT (tenant_id, user_id) DO UPDATE "
            "SET dnd_until = excluded.dnd_until, updated_at = excluded.updated_at "
            "RETURNING dnd_until",
            tenant_id,
            user_id,
            until,
            _now(),
            tenant_id=tenant_id,
        )
        return None if row is None else row["dnd_until"]

    async def insert_message_with_deliveries(
        self, message: dict, deliveries: list[dict], *, tenant_id: str = DEFAULT_TENANT_ID
    ) -> dict:
        try:
            async with self._scoped(tenant_id) as conn:
                return await self._insert(conn, message, deliveries, tenant_id)
        except Exception as exc:
            key = message.get("idempotency_key")
            is_unique = getattr(exc, "sqlstate", None) == "23505" or "unique" in str(exc).lower()
            if not key or not is_unique:
                raise
            found = await self.get_by_idempotency_key(
                message["from_user_id"], key, tenant_id=tenant_id
            )
            if found is None:
                raise
            return found

    async def _insert(
        self, conn: Any, message: dict, deliveries: list[dict], tenant_id: str
    ) -> dict:
        body = {**message, "tenant_id": tenant_id}
        keys = _MSG.split(",")
        stored = _rec(
            await conn.fetchrow(
                f"INSERT INTO agent_mesh_messages ({_MSG}) VALUES ({_ph(len(keys))}) RETURNING *",
                *[body[key] for key in keys],
            )
        )
        assert stored is not None
        dkeys = _DEL.split(",")
        stored["deliveries"] = []
        for item in deliveries:
            spec = {
                **item,
                "tenant_id": tenant_id,
                "message_id": stored["id"],
                "status": "pending",
                "created_at": message["created_at"],
            }
            row = _rec(
                await conn.fetchrow(
                    "INSERT INTO agent_mesh_deliveries ("
                    f"{_DEL}) VALUES ({_ph(len(dkeys))}) RETURNING *",
                    *[spec[key] for key in dkeys],
                )
            )
            assert row is not None
            stored["deliveries"].append(row)
        return stored

    async def list_messages(
        self,
        *,
        thread_id: UUID | None = None,
        session_id: UUID | None = None,
        message_id: UUID | None = None,
        limit: int = 50,
        tenant_id: str = DEFAULT_TENANT_ID,
    ) -> list[dict]:
        async with self._scoped(tenant_id) as conn:
            if message_id is not None:
                rows = await conn.fetch(
                    "SELECT * FROM agent_mesh_messages WHERE id = $1 AND tenant_id = $2",
                    message_id,
                    tenant_id,
                )
            elif thread_id is not None:
                rows = await conn.fetch(
                    "SELECT * FROM agent_mesh_messages WHERE thread_id = $1 AND tenant_id = $2 "
                    "ORDER BY created_at DESC, id DESC LIMIT $3",
                    thread_id,
                    tenant_id,
                    limit,
                )
            elif session_id is not None:
                rows = await conn.fetch(
                    "SELECT m.* FROM agent_mesh_messages m "
                    "WHERE m.tenant_id = $3 AND m.thread_id IN ("
                    "  SELECT DISTINCT m2.thread_id FROM agent_mesh_messages m2 "
                    "  LEFT JOIN agent_mesh_deliveries d2 ON d2.message_id = m2.id "
                    "  WHERE m2.tenant_id = $3 AND ("
                    "    m2.from_session_id = $1 OR d2.session_id = $1 "
                    "    OR (m2.to_type = 'session' AND m2.to_ref = $2)"
                    "  )"
                    ") "
                    "ORDER BY m.created_at DESC, m.id DESC LIMIT $4",
                    session_id,
                    str(session_id),
                    tenant_id,
                    limit,
                )
            else:
                rows = []
            messages = [row for row in (_rec(item) for item in reversed(list(rows))) if row]
            grouped = await self._deliveries(conn, [item["id"] for item in messages])
            for item in messages:
                item["deliveries"] = grouped.get(item["id"], [])
            return messages

    async def claim_inbox(
        self, host_id: UUID, limit: int = 50, *, tenant_id: str = DEFAULT_TENANT_ID
    ) -> list[dict]:
        cutoff = _now() - timedelta(minutes=10)
        async with self._scoped(tenant_id) as conn:
            await conn.execute(
                "UPDATE agent_mesh_deliveries SET status = 'pending', dispatched_at = NULL "
                "WHERE host_id = $1 AND status = 'dispatched' AND route IN ('wake', 'hook') "
                "AND dispatched_at < $2 AND tenant_id = $3",
                host_id,
                cutoff,
                tenant_id,
            )
            fetched = await conn.fetch(
                "SELECT d.id AS delivery_id, d.route, d.recipient_user_id, d.session_id, "
                "d.host_id, m.id AS id, m.thread_id, m.kind, m.body, m.from_type, "
                "m.from_user_id, m.from_session_id, m.created_at, s.tool AS session_tool, "
                "s.external_session_id AS session_external_id, fs.tool AS sender_tool, "
                "fs.ticket_id AS sender_ticket_id FROM agent_mesh_deliveries d "
                "JOIN agent_mesh_messages m ON m.id = d.message_id "
                "JOIN agent_mesh_sessions s ON s.id = d.session_id "
                "LEFT JOIN agent_mesh_sessions fs ON fs.id = m.from_session_id "
                "WHERE d.host_id = $1 AND d.status = 'pending' "
                "AND d.route IN ('wake', 'hook') AND d.tenant_id = $2 "
                "ORDER BY d.created_at ASC LIMIT $3 FOR UPDATE OF d SKIP LOCKED",
                host_id,
                tenant_id,
                limit,
            )
            rows = [row for row in (_rec(item) for item in fetched) if row is not None]
            if rows:
                now = _now()
                ids = [row["delivery_id"] for row in rows]
                marks = ", ".join(f"${index + 2}" for index in range(len(ids)))
                await conn.execute(
                    "UPDATE agent_mesh_deliveries SET status = 'dispatched', dispatched_at = $1 "
                    f"WHERE id IN ({marks})",
                    now,
                    *ids,
                )
            return rows

    async def apply_acks(
        self, user_id: str, acks: list[dict], *, tenant_id: str = DEFAULT_TENANT_ID
    ) -> list[dict]:
        accepted: list[dict] = []
        seen: set[UUID] = set()
        async with self._scoped(tenant_id) as conn:
            for ack in acks:
                delivery_id = ack["delivery_id"]
                if delivery_id in seen:
                    continue
                seen.add(delivery_id)
                owned = await conn.fetchrow(
                    "SELECT d.id, d.route, d.status, d.via, d.detail, d.delivered_at "
                    "FROM agent_mesh_deliveries d "
                    "JOIN agent_mesh_hosts h ON h.id = d.host_id "
                    "WHERE d.id = $1 AND h.user_id = $2 AND d.tenant_id = $3 "
                    "AND d.route IN ('wake', 'hook') FOR UPDATE OF d",
                    delivery_id,
                    user_id,
                    tenant_id,
                )
                if owned is None:
                    continue
                if owned["status"] == "delivered":
                    if ack["status"] == "delivered":
                        row = _rec(owned)
                        if row is not None:
                            row["ack_status"] = ack["status"]
                            accepted.append(row)
                    continue
                if owned["status"] not in ("pending", "dispatched"):
                    continue
                if ack["status"] == "failed" and owned["route"] == "wake":
                    updated = await conn.fetchrow(
                        "UPDATE agent_mesh_deliveries SET route = 'hook', status = 'pending', "
                        "via = $2, detail = $3, dispatched_at = NULL WHERE id = $1 RETURNING *",
                        delivery_id,
                        ack["via"],
                        ack.get("detail"),
                    )
                else:
                    updated = await conn.fetchrow(
                        "UPDATE agent_mesh_deliveries SET status = $2, via = $3, detail = $4, "
                        "delivered_at = CASE WHEN $2 = 'delivered' THEN $5 ELSE delivered_at END "
                        "WHERE id = $1 RETURNING *",
                        delivery_id,
                        ack["status"],
                        ack["via"],
                        ack.get("detail"),
                        _now(),
                    )
                row = _rec(updated)
                if row is not None:
                    row["ack_status"] = ack["status"]
                    accepted.append(row)
        return accepted

    async def pending_counts(
        self, session_ids: list[UUID], *, tenant_id: str = DEFAULT_TENANT_ID
    ) -> dict[UUID, int]:
        if not session_ids:
            return {}
        marks = ", ".join(f"${index + 2}" for index in range(len(session_ids)))
        async with self._scoped(tenant_id) as conn:
            rows = await conn.fetch(
                "SELECT session_id, count(*) AS n FROM agent_mesh_deliveries "
                "WHERE tenant_id = $1 AND status IN ('pending', 'dispatched') "
                f"AND session_id IN ({marks}) GROUP BY session_id",
                tenant_id,
                *session_ids,
            )
        return {UUID(str(row["session_id"])): int(row["n"]) for row in rows}

    @asynccontextmanager
    async def escalation_lock(self, *, tenant_id: str = DEFAULT_TENANT_ID) -> AsyncIterator[bool]:
        """Non-blocking Postgres advisory lock so multi-replica deploys do not duplicate DMs."""
        if self._db.pool is None:
            raise PoolNotConnectedError
        digest = hashlib.blake2b(
            f"agent_mesh_escalation:{tenant_id}".encode(), digest_size=8
        ).digest()
        lock_key = int.from_bytes(digest, "big") & 0x7FFFFFFFFFFFFFFF
        async with self._db.pool.acquire() as conn:
            acquired = bool(await conn.fetchval("SELECT pg_try_advisory_lock($1)", lock_key))
            try:
                yield acquired
            finally:
                if acquired:
                    await conn.fetchval("SELECT pg_advisory_unlock($1)", lock_key)

    async def list_pending_slack_deliveries(
        self, *, tenant_id: str = DEFAULT_TENANT_ID
    ) -> list[dict]:
        sql = (
            _MAIL + "WHERE d.tenant_id = $1 AND d.route = 'slack' AND d.status = 'pending' "
            "ORDER BY d.created_at"
        )
        return await self._many(sql, tenant_id, tenant_id=tenant_id)

    async def list_unescalated_deliveries(
        self,
        older_than: datetime,
        not_before: datetime,
        *,
        tenant_id: str = DEFAULT_TENANT_ID,
    ) -> list[dict]:
        """Wake or hook rows still open, unescalated, and inside the expiry window."""
        sql = (
            _MAIL + "WHERE d.tenant_id = $1 AND d.route IN ('wake', 'hook') "
            "AND d.status IN ('pending', 'dispatched') AND d.escalated_at IS NULL "
            "AND d.created_at < $2 AND d.created_at >= $3 ORDER BY d.created_at"
        )
        return await self._many(sql, tenant_id, older_than, not_before, tenant_id=tenant_id)

    async def mark_slack_delivered(
        self,
        delivery_id: UUID,
        *,
        delivered_at: datetime,
        slack_message_ts: str,
        tenant_id: str = DEFAULT_TENANT_ID,
    ) -> dict | None:
        sql = (
            "UPDATE agent_mesh_deliveries SET status = 'delivered', delivered_at = $2, "
            "via = 'slack', slack_message_ts = $3 "
            "WHERE id = $1 AND tenant_id = $4 AND status IN ('pending', 'dispatched') RETURNING *"
        )
        return await self._one(
            sql, delivery_id, delivered_at, slack_message_ts, tenant_id, tenant_id=tenant_id
        )

    async def mark_slack_failed(
        self,
        delivery_id: UUID,
        *,
        detail: str,
        tenant_id: str = DEFAULT_TENANT_ID,
    ) -> dict | None:
        sql = (
            "UPDATE agent_mesh_deliveries SET status = 'failed', detail = $2 "
            "WHERE id = $1 AND tenant_id = $3 AND status IN ('pending', 'dispatched') RETURNING *"
        )
        return await self._one(sql, delivery_id, detail, tenant_id, tenant_id=tenant_id)

    async def mark_escalated(
        self,
        delivery_id: UUID,
        escalated_at: datetime,
        *,
        tenant_id: str = DEFAULT_TENANT_ID,
    ) -> dict | None:
        sql = (
            "UPDATE agent_mesh_deliveries SET escalated_at = $2 "
            "WHERE id = $1 AND tenant_id = $3 AND escalated_at IS NULL RETURNING *"
        )
        return await self._one(sql, delivery_id, escalated_at, tenant_id, tenant_id=tenant_id)

    async def expire_open_deliveries(
        self, older_than: datetime, *, tenant_id: str = DEFAULT_TENANT_ID
    ) -> int:
        async with self._scoped(tenant_id) as conn:
            rows = await conn.fetch(
                "UPDATE agent_mesh_deliveries SET status = 'expired' "
                "WHERE tenant_id = $1 AND status IN ('pending', 'dispatched') "
                "AND created_at < $2 RETURNING id",
                tenant_id,
                older_than,
            )
        return len(rows)

    async def _deliveries(self, conn: Any, message_ids: list[UUID]) -> dict[UUID, list[dict]]:
        if not message_ids:
            return {}
        marks = ", ".join(f"${index + 1}" for index in range(len(message_ids)))
        rows = await conn.fetch(
            "SELECT * FROM agent_mesh_deliveries "
            f"WHERE message_id IN ({marks}) ORDER BY created_at",
            *message_ids,
        )
        grouped: dict[UUID, list[dict]] = {}
        for item in rows:
            row = _rec(item)
            if row is not None:
                grouped.setdefault(row["message_id"], []).append(row)
        return grouped
