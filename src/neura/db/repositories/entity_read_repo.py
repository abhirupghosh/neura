"""Read repository for org-brain entities."""

from __future__ import annotations

import json
from typing import Any

from neura.db.connection import looks_like_select, translate_placeholders
from neura.db.repositories.base import BaseRepository
from neura.db.tenant_context import with_tenant
from neura.entities.models import EntityReadRecord


class EntityReadRepository(BaseRepository):
    """Repository for reusable org-brain entity read DTOs."""

    async def knowledge_store_summary(
        self,
        *,
        tenant_id: str,
        limit: int = 100,
    ) -> list[dict[str, Any]]:
        """Return aggregate org-brain entity metadata without entity contents."""

        bounded_limit = max(1, min(int(limit), 500))
        return await self._execute_scoped(
            """
            SELECT
                entity_type,
                source,
                COUNT(*) AS total_entities,
                SUM(CASE WHEN compiled_truth_dirty THEN 1 ELSE 0 END) AS dirty_entities,
                MAX(updated_at) AS latest_entity_at
            FROM entities
            WHERE tenant_id = %s
            GROUP BY entity_type, source
            ORDER BY total_entities DESC, entity_type ASC, source ASC
            LIMIT %s
            """,
            (tenant_id, bounded_limit),
            tenant_id=tenant_id,
        )

    async def knowledge_store_totals(self, *, tenant_id: str) -> dict[str, Any]:
        """Return aggregate org-brain counts without source/entity contents."""

        rows = await self._execute_scoped(
            """
            SELECT
                (SELECT COUNT(*) FROM entities WHERE tenant_id = %s) AS total_entities,
                (
                    SELECT COUNT(*)
                    FROM entities
                    WHERE tenant_id = %s AND compiled_truth_dirty
                ) AS dirty_entities,
                (SELECT MAX(updated_at) FROM entities WHERE tenant_id = %s) AS latest_entity_at,
                (SELECT COUNT(*) FROM edges WHERE tenant_id = %s) AS total_relationships,
                (SELECT COUNT(*) FROM typed_facts WHERE tenant_id = %s) AS total_facts
            """,
            (tenant_id, tenant_id, tenant_id, tenant_id, tenant_id),
            tenant_id=tenant_id,
        )
        return rows[0] if rows else {}

    async def get_entity(
        self,
        *,
        tenant_id: str,
        entity_id: str,
        asker_user_id: str | None = None,
    ) -> EntityReadRecord | None:
        rows = await self._execute_scoped(
            """
            SELECT
                id,
                tenant_id,
                entity_type,
                slug,
                display_name,
                aliases,
                properties,
                visibility_scope,
                compiled_truth_dirty,
                last_refresh_at,
                created_at,
                updated_at
            FROM entities
            WHERE tenant_id = %s AND (id = %s OR slug = %s)
            ORDER BY CASE WHEN id = %s THEN 0 ELSE 1 END
            LIMIT 1
            """,
            (tenant_id, entity_id, entity_id, entity_id),
            tenant_id=tenant_id,
        )
        if not rows:
            return None
        if not _visible_to_asker(rows[0].get("visibility_scope"), asker_user_id):
            return None
        return _row_to_entity_read(rows[0])

    async def _execute_scoped(
        self,
        query: str,
        args: tuple = (),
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


def _row_to_entity_read(row: dict[str, Any]) -> EntityReadRecord:
    properties = _workspace_public_properties(_json_loads(row.get("properties"), {}))
    return EntityReadRecord(
        id=str(row["id"]),
        tenant_id=str(row["tenant_id"]),
        entity_type=str(row["entity_type"]),
        slug=str(row["slug"]),
        display_name=str(row["display_name"]),
        aliases=tuple(str(alias) for alias in _json_loads(row.get("aliases"), []) if alias),
        properties=properties,
        compiled_truth_dirty=bool(row.get("compiled_truth_dirty", False)),
        last_refresh_at=row.get("last_refresh_at"),
        created_at=row.get("created_at"),
        updated_at=row.get("updated_at"),
    )


def _json_loads(value: Any, default: Any) -> Any:
    if value is None:
        return default
    if isinstance(value, dict | list):
        return value
    if isinstance(value, str):
        parsed = json.loads(value)
        return parsed if parsed is not None else default
    return default


def _visible_to_asker(visibility_scope: Any, asker_user_id: str | None) -> bool:
    scope = _visibility_scope_loads(visibility_scope)
    if scope in (None, "", {}, []):
        return True
    if scope in ("*", "workspace"):
        return True
    if asker_user_id is None:
        return False
    return _scope_allows_user(scope, asker_user_id)


def _visibility_scope_loads(value: Any) -> Any:
    if isinstance(value, str):
        try:
            return json.loads(value)
        except json.JSONDecodeError:
            return value
    return _json_loads(value, None)


def _scope_allows_user(scope: Any, asker_user_id: str) -> bool:
    if isinstance(scope, str):
        return scope in {
            "*",
            "workspace",
            asker_user_id,
            f"user:{asker_user_id}",
            f"tier_personal:{asker_user_id}",
        }
    if isinstance(scope, list | tuple | set):
        return any(_scope_allows_user(item, asker_user_id) for item in scope)
    if not isinstance(scope, dict):
        return False

    scope_type = scope.get("scope") or scope.get("type") or scope.get("visibility_scope")
    if scope_type in ("*", "workspace"):
        return True

    for key in (
        "visible_to_user_ids",
        "user_ids",
        "allowed_user_ids",
        "members",
        "users",
        "owner_user_ids",
        "participant_user_ids",
    ):
        values = scope.get(key)
        if values is None:
            continue
        if _scope_allows_user(values, asker_user_id):
            return True

    owner_user_id = scope.get("owner_user_id") or scope.get("user_id")
    return owner_user_id is not None and _scope_allows_user(owner_user_id, asker_user_id)


_PRIVATE_PROPERTY_KEYS = frozenset(
    {
        "addenda",
        "per_asker_addenda",
        "personal_addenda",
        "personal_context",
        "private_addenda",
        "tier_personal",
        "visibility_scoped_facts",
    }
)


def _workspace_public_properties(properties: Any) -> dict[str, Any]:
    if not isinstance(properties, dict):
        return {}
    return {key: value for key, value in properties.items() if key not in _PRIVATE_PROPERTY_KEYS}
