"""Database repository for org-brain auto-link extraction."""

from __future__ import annotations

import json
import uuid
from typing import Any

import aiomysql

from neura.autolink.models import (
    AmbiguousReference,
    AutoLinkEntity,
    AutoLinkExtraction,
    AutoLinkResult,
    AutoLinkSource,
    EdgeType,
    EntityType,
    ExtractedEdge,
)
from neura.db.connection import looks_like_select, translate_placeholders
from neura.db.repositories.base import BaseRepository
from neura.db.sql_dialect import upsert_sql
from neura.db.tenant_context import with_tenant
from neura.identity.models import normalize_alias

MYSQL_LOCK_TIMEOUT_SECONDS = 10


class AutoLinkRepository(BaseRepository):
    """Repository for deterministic auto-link reads and stale-source reconciliation."""

    async def list_entities(self, *, tenant_id: str) -> tuple[AutoLinkEntity, ...]:
        rows = await self._execute_scoped(
            """
            SELECT id, tenant_id, entity_type, slug, display_name, aliases, properties
            FROM entities
            WHERE tenant_id = %s
              AND entity_type IN (%s, %s, %s, %s, %s)
            """,
            (
                tenant_id,
                EntityType.PERSON.value,
                EntityType.ORGANIZATION.value,
                EntityType.PROJECT.value,
                EntityType.MEETING.value,
                EntityType.DECISION.value,
            ),
            tenant_id=tenant_id,
        )
        return tuple(_row_to_entity(row) for row in rows)

    async def replace_source_links(
        self,
        *,
        source: AutoLinkSource,
        extraction: AutoLinkExtraction,
    ) -> AutoLinkResult:
        """Replace this source document's auto-link edges without touching other sources."""
        if self._dialect == "postgres":
            async with with_tenant(self._db, source.tenant_id) as conn:
                if conn is None:
                    return AutoLinkResult(
                        edges_written=0,
                        edges_dropped=0,
                        ambiguous_references_written=0,
                    )
                await _lock_source_reconciliation(conn, source)
                return await self._replace_source_links(
                    source=source, extraction=extraction, conn=conn
                )
        async with self._transaction() as (conn, _cur):
            await _lock_source_reconciliation(conn, source, dialect="mysql")
            try:
                return await self._replace_source_links(
                    source=source, extraction=extraction, conn=conn
                )
            finally:
                await _unlock_source_reconciliation(conn, source)

    async def _replace_source_links(
        self,
        *,
        source: AutoLinkSource,
        extraction: AutoLinkExtraction,
        conn: Any | None = None,
    ) -> AutoLinkResult:
        """Reconcile source edges; Postgres callers pass one transaction-scoped connection."""
        existing_edges = await self._list_existing_autolink_edges(source, conn=conn)
        desired_edges = {
            (edge.from_entity_id, edge.to_entity_id, edge.edge_type): edge
            for edge in extraction.edges
        }

        edges_dropped = 0
        for edge_id, key in existing_edges.items():
            if key in desired_edges:
                await self._update_edge_metadata(
                    source=source, edge_id=edge_id, edge=desired_edges[key], conn=conn
                )
                continue
            await self._delete_edge(source=source, edge_id=edge_id, conn=conn)
            edges_dropped += 1

        edges_written = 0
        existing_keys = set(existing_edges.values())
        for key, edge in desired_edges.items():
            if key in existing_keys:
                continue
            await self._insert_edge(source=source, edge=edge, conn=conn)
            edges_written += 1

        ambiguous_written = await self._replace_ambiguous_references(
            source=source,
            ambiguous_references=extraction.ambiguous_references,
            conn=conn,
        )
        return AutoLinkResult(
            edges_written=edges_written,
            edges_dropped=edges_dropped,
            ambiguous_references_written=ambiguous_written,
        )

    async def _list_existing_autolink_edges(
        self,
        source: AutoLinkSource,
        *,
        conn: Any | None = None,
    ) -> dict[str, tuple[str, str, EdgeType]]:
        rows = await self._execute_scoped(
            """
            SELECT id, from_entity_id, to_entity_id, edge_type, metadata
            FROM edges
            WHERE tenant_id = %s
              AND source = %s
              AND source_id = %s
              AND from_entity_id = %s
            """,
            (source.tenant_id, source.source, source.source_id, source.source_entity_id),
            tenant_id=source.tenant_id,
            conn=conn,
        )
        existing: dict[str, tuple[str, str, EdgeType]] = {}
        for row in rows:
            if not _is_autolink_metadata(row.get("metadata")):
                continue
            edge_type = _edge_type(row.get("edge_type"))
            if edge_type is None:
                continue
            existing[str(row["id"])] = (
                str(row["from_entity_id"]),
                str(row["to_entity_id"]),
                edge_type,
            )
        return existing

    async def _insert_edge(
        self,
        *,
        source: AutoLinkSource,
        edge: ExtractedEdge,
        conn: Any | None = None,
    ) -> None:
        insert_columns = (
            "id",
            "tenant_id",
            "from_entity_id",
            "to_entity_id",
            "edge_type",
            "confidence",
            "source",
            "source_id",
            "source_ref",
            "metadata",
        )
        await self._execute_scoped(
            upsert_sql(
                table="edges",
                insert_columns=insert_columns,
                conflict_columns=(
                    "tenant_id",
                    "source",
                    "source_id",
                    "from_entity_id",
                    "to_entity_id",
                    "edge_type",
                ),
                update_columns=("confidence", "source_ref", "metadata"),
                dialect=self._dialect,
            ),
            (
                str(uuid.uuid4()),
                source.tenant_id,
                edge.from_entity_id,
                edge.to_entity_id,
                edge.edge_type.value,
                "1.0000",
                source.source,
                source.source_id,
                source.source_ref,
                _json_dumps(_edge_metadata(source, edge)),
            ),
            tenant_id=source.tenant_id,
            conn=conn,
        )

    async def _update_edge_metadata(
        self,
        *,
        source: AutoLinkSource,
        edge_id: str,
        edge: ExtractedEdge,
        conn: Any | None = None,
    ) -> None:
        await self._execute_scoped(
            """
            UPDATE edges
            SET source_ref = %s,
                metadata = %s
            WHERE tenant_id = %s AND id = %s
            """,
            (
                source.source_ref,
                _json_dumps(_edge_metadata(source, edge)),
                source.tenant_id,
                edge_id,
            ),
            tenant_id=source.tenant_id,
            conn=conn,
        )

    async def _delete_edge(
        self,
        *,
        source: AutoLinkSource,
        edge_id: str,
        conn: Any | None = None,
    ) -> None:
        await self._execute_scoped(
            "DELETE FROM edges WHERE tenant_id = %s AND id = %s",
            (source.tenant_id, edge_id),
            tenant_id=source.tenant_id,
            conn=conn,
        )

    async def _replace_ambiguous_references(
        self,
        *,
        source: AutoLinkSource,
        ambiguous_references: tuple[AmbiguousReference, ...],
        conn: Any | None = None,
    ) -> int:
        existing = await self._list_existing_ambiguous_references(source, conn=conn)
        desired = {_ambiguous_key(reference): reference for reference in ambiguous_references}

        for row_id, key in existing.items():
            if key in desired:
                continue
            await self._drop_ambiguous_reference(source=source, row_id=row_id, conn=conn)

        existing_keys = set(existing.values())
        written = 0
        for key, reference in desired.items():
            if key in existing_keys:
                continue
            await self._insert_ambiguous_reference(source=source, reference=reference, conn=conn)
            written += 1
        return written

    async def _list_existing_ambiguous_references(
        self,
        source: AutoLinkSource,
        *,
        conn: Any | None = None,
    ) -> dict[int, tuple[str, tuple[str, ...]]]:
        rows = await self._execute_scoped(
            """
            SELECT id, reference_text, candidate_entity_ids, metadata
            FROM ambiguous_reference
            WHERE tenant_id = %s
              AND source = %s
              AND source_id = %s
              AND status = %s
            """,
            (source.tenant_id, source.source, source.source_id, "open"),
            tenant_id=source.tenant_id,
            conn=conn,
        )
        existing: dict[int, tuple[str, tuple[str, ...]]] = {}
        for row in rows:
            if not _is_autolink_metadata(row.get("metadata")):
                continue
            existing[int(row["id"])] = (
                normalize_alias(str(row["reference_text"])),
                tuple(str(value) for value in _json_loads(row.get("candidate_entity_ids"), [])),
            )
        return existing

    async def _drop_ambiguous_reference(
        self,
        *,
        source: AutoLinkSource,
        row_id: int,
        conn: Any | None = None,
    ) -> None:
        await self._execute_scoped(
            """
            UPDATE ambiguous_reference
            SET status = %s
            WHERE tenant_id = %s AND id = %s
            """,
            ("dropped", source.tenant_id, row_id),
            tenant_id=source.tenant_id,
            conn=conn,
        )

    async def _insert_ambiguous_reference(
        self,
        *,
        source: AutoLinkSource,
        reference: AmbiguousReference,
        conn: Any | None = None,
    ) -> None:
        await self._execute_scoped(
            """
            INSERT INTO ambiguous_reference (
                tenant_id,
                asker_user_id,
                source,
                source_id,
                source_ref,
                reference_text,
                context_excerpt,
                candidate_entity_ids,
                confidence_per_candidate,
                metadata
            )
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            """,
            (
                source.tenant_id,
                source.asker_user_id,
                source.source,
                source.source_id,
                source.source_ref,
                reference.reference_text,
                reference.context_excerpt,
                _json_dumps(list(reference.candidate_entity_ids)),
                _json_dumps(reference.confidence_per_candidate),
                _json_dumps(_ambiguous_metadata(reference)),
            ),
            tenant_id=source.tenant_id,
            conn=conn,
        )

    async def _execute_scoped(
        self,
        query: str,
        args: tuple = (),
        *,
        tenant_id: str,
        conn: Any | None = None,
    ) -> list[dict[str, Any]]:
        if self._dialect != "postgres":
            if conn is not None:
                async with conn.cursor(aiomysql.DictCursor) as cur:
                    await cur.execute(query, args)
                    if cur.description:
                        return await cur.fetchall()
                    return []
            return await self._execute(query, args)
        if conn is not None:
            pg_query = translate_placeholders(query, len(args))
            if looks_like_select(pg_query):
                records = await conn.fetch(pg_query, *args)
                return [dict(row) for row in records]
            await conn.execute(pg_query, *args)
            return []
        async with with_tenant(self._db, tenant_id) as conn:
            if conn is None:
                return []
            pg_query = translate_placeholders(query, len(args))
            if looks_like_select(pg_query):
                records = await conn.fetch(pg_query, *args)
                return [dict(row) for row in records]
            await conn.execute(pg_query, *args)
            return []


async def _lock_source_reconciliation(
    conn: Any,
    source: AutoLinkSource,
    *,
    dialect: str = "postgres",
) -> None:
    key = _source_lock_key(source)
    if dialect == "postgres":
        await conn.execute("SELECT pg_advisory_xact_lock(hashtext($1))", key)
        return
    async with conn.cursor(aiomysql.DictCursor) as cur:
        await cur.execute("SELECT GET_LOCK(%s, %s) AS acquired", (key, MYSQL_LOCK_TIMEOUT_SECONDS))
        row = await cur.fetchone()
    if not row or int(row.get("acquired", 0) or 0) != 1:
        raise TimeoutError("Timed out acquiring auto-link source reconciliation lock")


async def _unlock_source_reconciliation(conn: Any, source: AutoLinkSource) -> None:
    async with conn.cursor(aiomysql.DictCursor) as cur:
        await cur.execute("SELECT RELEASE_LOCK(%s)", (_source_lock_key(source),))


def _source_lock_key(source: AutoLinkSource) -> str:
    key = ":".join(
        (
            source.tenant_id,
            source.source,
            source.source_id,
            source.source_entity_id,
        )
    )
    return key


def _row_to_entity(row: dict[str, Any]) -> AutoLinkEntity:
    return AutoLinkEntity(
        id=str(row["id"]),
        tenant_id=str(row["tenant_id"]),
        entity_type=EntityType(str(row["entity_type"])),
        slug=str(row["slug"]),
        display_name=str(row["display_name"]),
        aliases=tuple(str(alias) for alias in _json_loads(row.get("aliases"), []) if alias),
        properties=_json_loads(row.get("properties"), {}),
    )


def _edge_metadata(source: AutoLinkSource, edge: ExtractedEdge) -> dict[str, Any]:
    return {
        "autolink": {
            "generated": True,
            "source_entity_type": source.source_entity_type.value,
            "references": [
                {
                    "reference_text": reference.reference_text,
                    "reference_kind": reference.reference_kind,
                    "start": reference.start,
                    "end": reference.end,
                    "context_excerpt": reference.context_excerpt,
                }
                for reference in edge.references
            ],
        }
    }


def _ambiguous_metadata(reference: AmbiguousReference) -> dict[str, Any]:
    metadata = dict(reference.metadata)
    metadata["autolink"] = {
        "generated": True,
        "reference_kind": reference.reference_kind,
        "candidate_count": len(reference.candidate_entity_ids),
    }
    return metadata


def _ambiguous_key(reference: AmbiguousReference) -> tuple[str, tuple[str, ...]]:
    return normalize_alias(reference.reference_text), reference.candidate_entity_ids


def _edge_type(value: Any) -> EdgeType | None:
    try:
        return EdgeType(str(value))
    except ValueError:
        return None


def _is_autolink_metadata(value: Any) -> bool:
    metadata = _json_loads(value, {})
    autolink = metadata.get("autolink")
    return isinstance(autolink, dict) and autolink.get("generated") is True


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
