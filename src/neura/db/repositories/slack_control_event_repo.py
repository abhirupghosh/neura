"""Repository for metadata-only Slack control activity events."""

from __future__ import annotations

import hashlib
import re
from typing import Any, Literal

from neura.db.connection import translate_placeholders
from neura.db.repositories.base import BaseRepository
from neura.db.tenant_context import DEFAULT_TENANT_ID, tenant_scope

ControlEventStatus = Literal["responded", "denied", "failed", "unavailable"]
ControlEventSurface = Literal["slack", "web"]

_SAFE_TOKEN_RE = re.compile(r"^[a-z0-9_:-]{1,80}$")
_SAFE_TARGET_KIND_RE = re.compile(r"^[a-z0-9_:-]{1,80}$")


class SlackControlEventRepository(BaseRepository):
    """Append and read safe Slack control activity metadata."""

    TABLE = "slack_control_events"

    async def record_event(
        self,
        *,
        actor_user_id: str | None,
        intent: str,
        action: str | None = None,
        target_kind: str | None = None,
        target_ref: str | None = None,
        status: ControlEventStatus = "responded",
        surface: ControlEventSurface = "slack",
        tenant_id: str = DEFAULT_TENANT_ID,
    ) -> None:
        """Append one control event without storing raw command text or Slack ids."""

        safe_intent = _safe_token(intent) or "unknown"
        safe_action = _safe_token(action)
        safe_target_kind = _safe_target_kind(target_kind)
        safe_surface = surface if surface in {"slack", "web"} else "slack"
        target_hash = _target_hash(target_ref) if target_ref else None
        safe_status = (
            status if status in {"responded", "denied", "failed", "unavailable"} else "failed"
        )
        await self._fetch_with_tenant(
            f"""
            INSERT INTO {self.TABLE} (
                tenant_id,
                actor_user_id,
                surface,
                intent,
                action,
                target_kind,
                target_hash,
                status
            )
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
            """,
            (
                tenant_id,
                actor_user_id,
                safe_surface,
                safe_intent,
                safe_action,
                safe_target_kind,
                target_hash,
                safe_status,
            ),
            tenant_id=tenant_id,
        )

    async def list_recent_activity(
        self,
        *,
        owner_user_id: str | None,
        limit: int = 10,
        tenant_id: str = DEFAULT_TENANT_ID,
    ) -> list[dict[str, Any]]:
        """List recent owner-scoped control activity metadata."""

        if not owner_user_id or limit <= 0:
            return []
        bounded_limit = min(limit, 50)
        return await self._fetch_with_tenant(
            f"""
            SELECT
                id,
                surface,
                intent,
                action,
                target_kind,
                status,
                created_at
            FROM {self.TABLE}
            WHERE tenant_id = %s AND actor_user_id = %s
            ORDER BY created_at DESC, id DESC
            LIMIT %s
            """,
            (tenant_id, owner_user_id, bounded_limit),
            tenant_id=tenant_id,
        )

    async def _fetch_with_tenant(
        self,
        query: str,
        args: tuple[Any, ...],
        *,
        tenant_id: str,
    ) -> list[dict[str, Any]]:
        if self._db.pool is None:
            raise RuntimeError("Database pool not connected")
        pg_query = translate_placeholders(query, len(args))
        async with (
            self._db.pool.acquire() as conn,
            conn.transaction(),
            tenant_scope(conn, tenant_id),
        ):
            records = await conn.fetch(pg_query, *args)
            return [dict(row) for row in records]


def _safe_token(value: str | None) -> str | None:
    rendered = str(value or "").strip().lower()
    return rendered if _SAFE_TOKEN_RE.fullmatch(rendered) else None


def _safe_target_kind(value: str | None) -> str | None:
    rendered = str(value or "").strip().lower()
    return rendered if _SAFE_TARGET_KIND_RE.fullmatch(rendered) else None


def _target_hash(value: str | None) -> str | None:
    rendered = str(value or "").strip()
    if not rendered:
        return None
    return hashlib.sha256(rendered.encode("utf-8")).hexdigest()


__all__ = [
    "ControlEventStatus",
    "ControlEventSurface",
    "SlackControlEventRepository",
]
