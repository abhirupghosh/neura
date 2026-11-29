"""Hosts and sessions for Agent Mesh. Every statement runs inside ``_scoped``."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any
from uuid import UUID

import structlog

from neura.db.connection import PoolNotConnectedError
from neura.db.repositories.base import BaseRepository
from neura.db.tenant_context import DEFAULT_TENANT_ID, tenant_scope
from neura.mesh.models import HostReportRequest

log = structlog.get_logger(__name__)

_SESSION_INSERT_FIELDS = (
    "tool",
    "external_session_id",
    "surface",
    "state",
    "reach",
    "name",
    "repo",
    "branch",
    "ticket_id",
    "started_at",
    "last_activity_at",
)
_SESSION_FIELDS = (*_SESSION_INSERT_FIELDS, "ended_at")
_HOST_UPSERT = (
    "INSERT INTO agent_mesh_hosts "
    "(tenant_id, user_id, hostname, os, daemon_version, capabilities) "
    "VALUES ($1, $2, $3, $4, $5, $6) "
    "ON CONFLICT (tenant_id, user_id, hostname) DO UPDATE SET "
    "os = EXCLUDED.os, daemon_version = EXCLUDED.daemon_version, "
    "capabilities = EXCLUDED.capabilities, last_seen_at = now() "
    "RETURNING id, tenant_id, user_id, hostname, kind, os, daemon_version, "
    "capabilities, first_seen_at, last_seen_at"
)
_SESSION_UPSERT_BATCH = (
    "INSERT INTO agent_mesh_sessions (tenant_id, host_id, user_id, tool, "
    "external_session_id, surface, state, reach, name, repo, branch, ticket_id, "
    "started_at, last_activity_at) "
    "SELECT $1, $2, $3, t.tool, t.external_session_id, t.surface, t.state, t.reach, "
    "t.name, t.repo, t.branch, t.ticket_id, t.started_at, t.last_activity_at "
    "FROM unnest("
    "$4::text[], $5::text[], $6::text[], $7::text[], $8::text[], "
    "$9::text[], $10::text[], $11::text[], $12::text[], "
    "$13::timestamptz[], $14::timestamptz[]"
    ") AS t(tool, external_session_id, surface, state, reach, name, repo, branch, "
    "ticket_id, started_at, last_activity_at) "
    "ON CONFLICT (host_id, tool, external_session_id) DO UPDATE SET "
    "surface = EXCLUDED.surface, state = EXCLUDED.state, reach = EXCLUDED.reach, "
    "name = EXCLUDED.name, repo = EXCLUDED.repo, branch = EXCLUDED.branch, "
    "ticket_id = EXCLUDED.ticket_id, started_at = EXCLUDED.started_at, "
    "last_activity_at = EXCLUDED.last_activity_at, "
    "ended_at = CASE WHEN EXCLUDED.state = 'gone' "
    "THEN COALESCE(agent_mesh_sessions.ended_at, now()) ELSE NULL END, "
    "last_seen_at = now() "
    "RETURNING id, tool, external_session_id"
)
# An empty snapshot matches nothing, so every live session of the host goes.
_MARK_GONE = (
    "UPDATE agent_mesh_sessions SET state = 'gone', ended_at = now() "
    "WHERE host_id = $1 AND state <> 'gone' AND (tool, external_session_id) "
    "NOT IN (SELECT * FROM unnest($2::text[], $3::text[])) RETURNING id"
)
_LIST = (
    "SELECT h.id AS host_id, h.user_id, h.hostname, h.kind, h.os, "
    "h.last_seen_at AS host_last_seen_at, h.capabilities, s.id AS session_id, "
    "s.tool, s.external_session_id, s.surface, s.state, s.reach, s.name, "
    "s.repo, s.branch, s.ticket_id, s.started_at, s.last_activity_at, s.ended_at "
    "FROM agent_mesh_hosts h JOIN agent_mesh_sessions s ON s.host_id = h.id "
    "WHERE (($1::bool = FALSE AND s.state <> 'gone') OR ($1::bool = TRUE AND "
    "(s.state <> 'gone' OR s.ended_at >= now() - interval '24 hours'))) "
    "AND ($2::text IS NULL OR s.ticket_id = $2) AND ($3::text IS NULL OR s.repo = $3) "
    "AND ($4::text IS NULL OR h.user_id = $4) AND ($5::text IS NULL OR s.tool = $5) "
    "AND ($6::text IS NULL OR s.state = $6) ORDER BY h.hostname, s.tool, s.external_session_id"
)
_HOST_FOR_USER = (
    "SELECT id, tenant_id, user_id, hostname, kind, os, daemon_version, "
    "capabilities, first_seen_at, last_seen_at FROM agent_mesh_hosts "
    "WHERE id = $1 AND user_id = $2"
)


def _group(records: list[Any]) -> list[dict[str, Any]]:
    hosts: dict[Any, dict[str, Any]] = {}
    ordered: list[dict[str, Any]] = []
    for record in records:
        row, host = dict(record), hosts.get(record["host_id"])
        if host is None:
            host = {
                "id": row["host_id"],
                "user_id": row["user_id"],
                "hostname": row["hostname"],
                "kind": row["kind"],
                "os": row["os"],
                "last_seen_at": row["host_last_seen_at"],
                "capabilities": list(row["capabilities"] or []),
                "sessions": [],
            }
            hosts[row["host_id"]] = host
            ordered.append(host)
        session = {key: row[key] for key in _SESSION_FIELDS}
        host["sessions"].append({"id": row["session_id"], **session})
    return ordered


class AgentMeshRepository(BaseRepository):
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

    async def report_host(
        self, *, user_id: str, report: HostReportRequest, tenant_id: str = DEFAULT_TENANT_ID
    ) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        async with self._scoped(tenant_id) as conn:
            host = dict(
                await conn.fetchrow(
                    _HOST_UPSERT,
                    tenant_id,
                    user_id,
                    report.hostname,
                    report.os,
                    report.daemon_version,
                    report.capabilities,
                )
            )
            sessions: list[dict[str, Any]] = []
            if report.sessions:
                columns = [
                    [getattr(item, field) for item in report.sessions]
                    for field in _SESSION_INSERT_FIELDS
                ]
                rows = await conn.fetch(
                    _SESSION_UPSERT_BATCH,
                    tenant_id,
                    host["id"],
                    user_id,
                    *columns,
                )
                sessions = [dict(row) for row in rows]
            gone = await conn.fetch(
                _MARK_GONE,
                host["id"],
                [item.tool for item in report.sessions],
                [item.external_session_id for item in report.sessions],
            )
        log.info(
            "agent_mesh.host_report",
            host_id=str(host["id"]),
            session_count=len(sessions),
            gone_count=len(gone),
        )
        return host, sessions

    async def list_hosts(
        self,
        *,
        ticket_id: str | None = None,
        repo: str | None = None,
        user_id: str | None = None,
        tool: str | None = None,
        state: str | None = None,
        include_gone: bool = False,
        tenant_id: str = DEFAULT_TENANT_ID,
    ) -> list[dict[str, Any]]:
        async with self._scoped(tenant_id) as conn:
            rows = await conn.fetch(_LIST, include_gone, ticket_id, repo, user_id, tool, state)
        return _group(rows)

    async def get_host_for_user(
        self, *, host_id: UUID, user_id: str, tenant_id: str = DEFAULT_TENANT_ID
    ) -> dict[str, Any] | None:
        async with self._scoped(tenant_id) as conn:
            record = await conn.fetchrow(_HOST_FOR_USER, host_id, user_id)
        return dict(record) if record else None
