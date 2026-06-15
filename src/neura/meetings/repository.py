"""DB repository for Phase 3 Meeting Intelligence payloads."""

from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime
from typing import Any

from neura.db.connection import looks_like_select, translate_placeholders
from neura.db.repositories.base import BaseRepository
from neura.db.repositories.entity_read_repo import _visible_to_asker
from neura.db.sql_dialect import upsert_sql
from neura.db.tenant_context import with_tenant


class MeetingRepository(BaseRepository):
    """Persist meeting page payloads in the org-brain entities table."""

    async def get_meeting(
        self,
        *,
        tenant_id: str,
        meeting_id: str,
        asker_user_id: str | None = None,
    ) -> dict[str, Any] | None:
        rows = await self._execute_scoped(
            """
            SELECT
                id,
                tenant_id,
                slug,
                display_name,
                properties,
                visibility_scope,
                source_ref,
                updated_at
            FROM entities
            WHERE tenant_id = %s
              AND entity_type = %s
              AND (id = %s OR slug = %s OR source_id = %s OR source_id = %s)
            ORDER BY CASE WHEN slug = %s THEN 0 ELSE 1 END
            LIMIT 1
            """,
            (
                tenant_id,
                "meeting",
                meeting_id,
                meeting_id,
                meeting_id,
                f"meeting:{meeting_id}",
                meeting_id,
            ),
            tenant_id=tenant_id,
        )
        if not rows:
            return None
        row = rows[0]
        if not _visible_to_asker(row.get("visibility_scope"), asker_user_id):
            return None
        return _row_to_meeting(row)

    async def upsert_meeting(self, *, tenant_id: str, meeting: dict[str, Any]) -> None:
        meeting_id = str(meeting.get("id") or meeting.get("slug") or "meeting")
        title = str(meeting.get("title") or meeting.get("display_name") or meeting_id)
        visibility_scope = meeting.get("visibility_scope") or {
            "scope": "source_acl_unavailable",
            "restricted": True,
        }
        source = _source_system(meeting)
        source_ref = _source_ref(meeting)

        columns = (
            "id",
            "tenant_id",
            "entity_type",
            "slug",
            "display_name",
            "aliases",
            "properties",
            "metadata",
            "source",
            "source_id",
            "source_ref",
            "visibility_scope",
            "compiled_truth_dirty",
        )
        query = upsert_sql(
            table="entities",
            insert_columns=columns,
            conflict_columns=("tenant_id", "entity_type", "slug"),
            update_columns=(
                "display_name",
                "properties",
                "metadata",
                "source",
                "source_id",
                "source_ref",
                "visibility_scope",
                "compiled_truth_dirty",
            ),
            dialect=self._dialect,
        )
        await self._execute_scoped(
            query,
            (
                _meeting_entity_id(tenant_id, meeting_id),
                tenant_id,
                "meeting",
                meeting_id,
                title,
                _json_dumps(()),
                _json_dumps({**meeting, "id": meeting_id, "title": title}),
                _json_dumps({"phase": "3", "writer": "meeting_intelligence"}),
                source,
                f"meeting:{meeting_id}",
                source_ref,
                _json_dumps(visibility_scope),
                True,
            ),
            tenant_id=tenant_id,
        )

    async def list_meetings_starting_between(
        self,
        *,
        tenant_id: str,
        starts_after: datetime,
        starts_before: datetime,
        asker_user_id: str | None = None,
        limit: int = 100,
    ) -> list[dict[str, Any]]:
        starts_at_expr = _meeting_starts_at_sql(self._dialect)
        starts_at_bound = _meeting_starts_at_bound_sql(self._dialect)
        rows = await self._execute_scoped(
            f"""
            SELECT
                id,
                tenant_id,
                slug,
                display_name,
                properties,
                visibility_scope,
                source_ref,
                updated_at
            FROM entities
            WHERE tenant_id = %s
              AND entity_type = %s
              AND {starts_at_expr} >= {starts_at_bound}
              AND {starts_at_expr} <= {starts_at_bound}
            ORDER BY {starts_at_expr} ASC
            LIMIT %s
            """,
            (
                tenant_id,
                "meeting",
                _datetime_filter_value(starts_after),
                _datetime_filter_value(starts_before),
                limit,
            ),
            tenant_id=tenant_id,
        )
        meetings: list[dict[str, Any]] = []
        for row in rows:
            if not _visible_to_asker(row.get("visibility_scope"), asker_user_id):
                continue
            meeting = _row_to_meeting(row)
            starts_at = _parse_datetime(meeting.get("starts_at"))
            if starts_at is None or starts_at < starts_after or starts_at > starts_before:
                continue
            meetings.append(meeting)
        return meetings

    async def list_meetings_for_brief_delivery(
        self,
        *,
        tenant_id: str,
        starts_after: datetime,
        starts_before: datetime,
        limit: int = 100,
    ) -> list[dict[str, Any]]:
        """Return upcoming meetings for trusted cron delivery scans.

        User-facing reads still go through get_meeting/list_meetings_starting_between
        with visibility filtering. The pre-meeting brief cron is a trusted writer:
        it needs to see restricted calendar meetings, then deliver only to the
        attendees named on that meeting.
        """
        starts_at_expr = _meeting_starts_at_sql(self._dialect)
        starts_at_bound = _meeting_starts_at_bound_sql(self._dialect)
        rows = await self._execute_scoped(
            f"""
            SELECT
                id,
                tenant_id,
                slug,
                display_name,
                properties,
                visibility_scope,
                source_ref,
                updated_at
            FROM entities
            WHERE tenant_id = %s
              AND entity_type = %s
              AND {starts_at_expr} >= {starts_at_bound}
              AND {starts_at_expr} <= {starts_at_bound}
            ORDER BY {starts_at_expr} ASC
            LIMIT %s
            """,
            (
                tenant_id,
                "meeting",
                _datetime_filter_value(starts_after),
                _datetime_filter_value(starts_before),
                limit,
            ),
            tenant_id=tenant_id,
        )
        meetings: list[dict[str, Any]] = []
        for row in rows:
            meeting = _row_to_meeting(row)
            starts_at = _parse_datetime(meeting.get("starts_at"))
            if starts_at is None or starts_at < starts_after or starts_at > starts_before:
                continue
            meetings.append(meeting)
        return meetings

    async def _execute_scoped(
        self,
        query: str,
        args: tuple[Any, ...] = (),
        *,
        tenant_id: str,
    ) -> list[dict[str, Any]]:
        if self._dialect != "postgres":
            return await self._execute(query, args)
        async with with_tenant(self._db, tenant_id) as conn:
            if conn is None:
                return []
            pg_query = translate_placeholders(query, len(args))
            if looks_like_select(pg_query):
                records = await conn.fetch(pg_query, *args)
                return [dict(row) for row in records]
            await conn.execute(pg_query, *args)
            return []


class MeetingPreferenceRepository(BaseRepository):
    """Persist per-user Meeting Intelligence preferences."""

    TABLE = "meeting_user_preferences"
    DELIVERY_TABLE = "meeting_brief_deliveries"

    async def get_briefs_enabled(self, *, tenant_id: str, user_id: str) -> bool | None:
        rows = await self._execute_scoped(
            f"SELECT briefs_enabled FROM {self.TABLE} WHERE tenant_id = %s AND user_id = %s",
            (tenant_id, user_id),
            tenant_id=tenant_id,
        )
        if not rows:
            return None
        return bool(rows[0].get("briefs_enabled"))

    async def set_briefs_enabled(
        self,
        *,
        tenant_id: str,
        user_id: str,
        enabled: bool,
    ) -> None:
        query = upsert_sql(
            table=self.TABLE,
            insert_columns=("tenant_id", "user_id", "briefs_enabled"),
            conflict_columns=("tenant_id", "user_id"),
            update_columns=("briefs_enabled",),
            dialect=self._dialect,
        )
        await self._execute_scoped(query, (tenant_id, user_id, enabled), tenant_id=tenant_id)

    async def resolve_user_id_for_email(self, *, tenant_id: str, email: str) -> str | None:
        rows = await self._execute_scoped(
            "SELECT id FROM users WHERE tenant_id = %s AND LOWER(email) = LOWER(%s) LIMIT 1",
            (tenant_id, email),
            tenant_id=tenant_id,
        )
        return str(rows[0]["id"]) if rows else None

    async def try_claim_brief_delivery(
        self,
        *,
        tenant_id: str,
        meeting_id: str,
        user_id: str,
        starts_at: str,
    ) -> bool:
        args = (tenant_id, meeting_id, user_id, starts_at)
        if self._dialect == "postgres":
            async with with_tenant(self._db, tenant_id) as conn:
                if conn is None:
                    return False
                rows = await conn.fetch(
                    """
                    INSERT INTO meeting_brief_deliveries
                        (tenant_id, meeting_id, user_id, starts_at)
                    VALUES ($1, $2, $3, $4)
                    ON CONFLICT (tenant_id, meeting_id, user_id, starts_at) DO NOTHING
                    RETURNING tenant_id
                    """,
                    *args,
                )
                return bool(rows)
        async with self._transaction() as (_conn, cur):
            await cur.execute(
                """
                INSERT IGNORE INTO meeting_brief_deliveries
                    (tenant_id, meeting_id, user_id, starts_at)
                VALUES (%s, %s, %s, %s)
                """,
                args,
            )
            return int(getattr(cur, "rowcount", 0) or 0) > 0

    async def release_brief_delivery_claim(
        self,
        *,
        tenant_id: str,
        meeting_id: str,
        user_id: str,
        starts_at: str,
    ) -> None:
        await self._execute_scoped(
            """
            DELETE FROM meeting_brief_deliveries
            WHERE tenant_id = %s
              AND meeting_id = %s
              AND user_id = %s
              AND starts_at = %s
            """,
            (tenant_id, meeting_id, user_id, starts_at),
            tenant_id=tenant_id,
        )

    async def list_recent_brief_deliveries_for_user(
        self,
        *,
        tenant_id: str,
        user_id: str,
        limit: int = 10,
    ) -> list[dict[str, Any]]:
        """Return recent owner-scoped meeting brief delivery metadata."""

        bounded_limit = max(1, min(int(limit), 50))
        return await self._execute_scoped(
            f"""
            SELECT meeting_id, starts_at, delivered_at
            FROM {self.DELIVERY_TABLE}
            WHERE tenant_id = %s
              AND user_id = %s
            ORDER BY delivered_at DESC, meeting_id DESC
            LIMIT %s
            """,
            (tenant_id, user_id, bounded_limit),
            tenant_id=tenant_id,
        )

    async def _execute_scoped(
        self,
        query: str,
        args: tuple[Any, ...] = (),
        *,
        tenant_id: str,
    ) -> list[dict[str, Any]]:
        if self._dialect != "postgres":
            return await self._execute(query, args)
        async with with_tenant(self._db, tenant_id) as conn:
            if conn is None:
                return []
            pg_query = translate_placeholders(query, len(args))
            if looks_like_select(pg_query):
                records = await conn.fetch(pg_query, *args)
                return [dict(row) for row in records]
            await conn.execute(pg_query, *args)
            return []


def _row_to_meeting(row: dict[str, Any]) -> dict[str, Any]:
    properties = _json_loads(row.get("properties"), {})
    meeting = properties if isinstance(properties, dict) else {}
    meeting.setdefault("id", str(row.get("slug") or row["id"]))
    meeting.setdefault("title", str(row.get("display_name") or meeting["id"]))
    meeting.setdefault("source_ref", row.get("source_ref"))
    meeting.setdefault("updated_at", _timestamp_value(row.get("updated_at")))
    return meeting


def _source_ref(meeting: dict[str, Any]) -> Any:
    if meeting.get("source_ref"):
        return meeting["source_ref"]
    source_links = meeting.get("source_links")
    if isinstance(source_links, list) and source_links:
        first = source_links[0]
        if isinstance(first, dict):
            return first.get("url")
    return None


def _source_system(meeting: dict[str, Any]) -> str:
    for key in ("source_system", "source"):
        value = meeting.get(key)
        if isinstance(value, str) and value:
            return value[:64]
    return "meeting_intelligence"


def _meeting_entity_id(tenant_id: str, meeting_id: str) -> str:
    return str(uuid.uuid5(uuid.NAMESPACE_URL, f"{tenant_id}:meeting:{meeting_id}"))


def _meeting_starts_at_sql(dialect: str) -> str:
    if dialect == "postgres":
        return "(properties->>'starts_at')::timestamptz"
    return (
        "STR_TO_DATE("
        "SUBSTRING(JSON_UNQUOTE(JSON_EXTRACT(properties, '$.starts_at')), 1, 19), "
        "'%Y-%m-%dT%T'"
        ")"
    )


def _meeting_starts_at_bound_sql(dialect: str) -> str:
    if dialect == "postgres":
        return "%s::timestamptz"
    return "STR_TO_DATE(SUBSTRING(%s, 1, 19), '%Y-%m-%dT%T')"


def _datetime_filter_value(value: datetime) -> str:
    if value.tzinfo is None:
        value = value.replace(tzinfo=UTC)
    return value.astimezone(UTC).isoformat()


def _json_dumps(value: Any) -> str:
    return json.dumps(value, sort_keys=True, default=str)


def _json_loads(value: Any, default: Any) -> Any:
    if value is None:
        return default
    if isinstance(value, dict | list):
        return value
    if isinstance(value, str):
        parsed = json.loads(value)
        return parsed if parsed is not None else default
    return default


def _timestamp_value(value: Any) -> str | None:
    if value is None:
        return None
    isoformat = getattr(value, "isoformat", None)
    if callable(isoformat):
        return str(isoformat())
    return str(value)


def _parse_datetime(value: Any) -> datetime | None:
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, str) and value:
        try:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return None
    else:
        return None
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=UTC)
    return parsed.astimezone(UTC)
