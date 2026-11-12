"""Table-backed repositories for org-brain ingest and enrichment queues."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from typing import Any

from neura.db.connection import looks_like_select, translate_placeholders
from neura.db.repositories.base import BaseRepository, _rowcount_from_asyncpg_status
from neura.db.sql_dialect import upsert_sql
from neura.db.tenant_context import set_tenant_context, with_tenant
from neura.entities.compiled_truth import compiled_truth_regen_metadata
from neura.ingest.models import IngestEventDraft, IngestEventRecord

PENDING_STATUSES: tuple[str, str] = ("pending", "retry")
PROCESSING_STATUS = "processing"
MANUAL_REFRESH_PENDING_STATUSES: tuple[str, str] = ("manual_request", "manual_retry")
MANUAL_REFRESH_PROCESSING_STATUS = "manual_processing"
PROCESSING_LEASE_TIMEOUT_SECONDS = 15 * 60
RETRY_BACKOFF_BASE_SECONDS = 5 * 60
RETRY_BACKOFF_MAX_SECONDS = 2 * 60 * 60


class IngestEventRepository(BaseRepository):
    """Persist and lease ``ingest_events`` rows."""

    async def enqueue_event(self, event: IngestEventDraft) -> IngestEventRecord:
        """Insert an ingest event idempotently and return the stored row."""
        metadata = {"provenance": event.provenance}
        insert_columns = (
            "tenant_id",
            "source",
            "source_id",
            "source_ref",
            "event_type",
            "idempotency_key",
            "event_payload",
            "status",
            "attempts",
            "metadata",
        )
        query = upsert_sql(
            table="ingest_events",
            insert_columns=insert_columns,
            conflict_columns=("tenant_id", "source", "idempotency_key"),
            update_columns=(),
            dialect=self._dialect,
        )
        args = (
            event.tenant_id,
            event.source,
            event.source_event_id,
            event.source_ref,
            event.event_type,
            event.idempotency_key,
            _json_dumps(event.payload),
            event.status,
            0,
            _json_dumps(metadata),
        )
        await self._execute_scoped(query, args, tenant_id=event.tenant_id)
        row = await self.get_by_idempotency_key(
            tenant_id=event.tenant_id,
            source=event.source,
            idempotency_key=event.idempotency_key,
        )
        if row is None:
            raise RuntimeError("ingest event was not persisted")
        return row

    async def get_by_idempotency_key(
        self,
        *,
        tenant_id: str,
        source: str,
        idempotency_key: str,
    ) -> IngestEventRecord | None:
        rows = await self._execute_scoped(
            """
            SELECT *
            FROM ingest_events
            WHERE tenant_id = %s AND source = %s AND idempotency_key = %s
            LIMIT 1
            """,
            (tenant_id, source, idempotency_key),
            tenant_id=tenant_id,
        )
        return _row_to_ingest_event(rows[0]) if rows else None

    async def lease_pending_events(
        self,
        *,
        tenant_id: str,
        worker_id: str,
        limit: int = 10,
    ) -> list[IngestEventRecord]:
        """Lease pending/retry events with row locks so workers do not collide."""
        if limit <= 0:
            return []
        limit = min(limit, 100)
        stale_locked_before = datetime.now(UTC).replace(tzinfo=None) - timedelta(
            seconds=PROCESSING_LEASE_TIMEOUT_SECONDS
        )
        async with self._transaction() as (conn, cur):
            if self._dialect == "postgres":
                await set_tenant_context(conn, tenant_id)
            await cur.execute(
                f"""
                SELECT *
                FROM ingest_events
                WHERE tenant_id = %s
                  AND (
                    (
                      status IN (%s, %s)
                      AND (next_attempt_at IS NULL OR next_attempt_at <= CURRENT_TIMESTAMP)
                    )
                    OR (
                      status = %s
                      AND locked_at IS NOT NULL
                      AND locked_at <= %s
                    )
                  )
                ORDER BY
                  CASE
                    WHEN status = %s THEN locked_at
                    ELSE COALESCE(next_attempt_at, created_at)
                  END,
                  id
                LIMIT {limit}
                FOR UPDATE SKIP LOCKED
                """,
                (
                    tenant_id,
                    *PENDING_STATUSES,
                    PROCESSING_STATUS,
                    stale_locked_before,
                    PROCESSING_STATUS,
                ),
            )
            rows = await cur.fetchall()
            if not rows:
                return []

            ids = [int(row["id"]) for row in rows]
            id_placeholders = ", ".join(["%s"] * len(ids))
            await cur.execute(
                f"""
                UPDATE ingest_events
                SET status = %s,
                    locked_at = CURRENT_TIMESTAMP,
                    locked_by = %s
                WHERE tenant_id = %s AND id IN ({id_placeholders})
                """,
                (PROCESSING_STATUS, worker_id, tenant_id, *ids),
            )
            return [_row_to_ingest_event({**row, "status": PROCESSING_STATUS}) for row in rows]

    async def lease_manual_refresh_requests(
        self,
        *,
        tenant_id: str,
        worker_id: str,
        source: str = "github",
        limit: int = 5,
    ) -> list[IngestEventRecord]:
        """Lease manual source-refresh requests without exposing them to enrichment workers."""
        if limit <= 0:
            return []
        limit = min(limit, 25)
        stale_locked_before = datetime.now(UTC).replace(tzinfo=None) - timedelta(
            seconds=PROCESSING_LEASE_TIMEOUT_SECONDS
        )
        async with self._transaction() as (conn, cur):
            if self._dialect == "postgres":
                await set_tenant_context(conn, tenant_id)
            await cur.execute(
                f"""
                SELECT *
                FROM ingest_events
                WHERE tenant_id = %s
                  AND source = %s
                  AND event_type = 'manual_refresh_request'
                  AND (
                    (
                      status IN (%s, %s)
                      AND (next_attempt_at IS NULL OR next_attempt_at <= CURRENT_TIMESTAMP)
                    )
                    OR (
                      status = %s
                      AND locked_at IS NOT NULL
                      AND locked_at <= %s
                    )
                  )
                ORDER BY
                  CASE
                    WHEN status = %s THEN locked_at
                    ELSE COALESCE(next_attempt_at, created_at)
                  END,
                  id
                LIMIT {limit}
                FOR UPDATE SKIP LOCKED
                """,
                (
                    tenant_id,
                    source,
                    *MANUAL_REFRESH_PENDING_STATUSES,
                    MANUAL_REFRESH_PROCESSING_STATUS,
                    stale_locked_before,
                    MANUAL_REFRESH_PROCESSING_STATUS,
                ),
            )
            rows = await cur.fetchall()
            if not rows:
                return []

            ids = [int(row["id"]) for row in rows]
            id_placeholders = ", ".join(["%s"] * len(ids))
            await cur.execute(
                f"""
                UPDATE ingest_events
                SET status = %s,
                    locked_at = CURRENT_TIMESTAMP,
                    locked_by = %s
                WHERE tenant_id = %s AND id IN ({id_placeholders})
                """,
                (MANUAL_REFRESH_PROCESSING_STATUS, worker_id, tenant_id, *ids),
            )
            return [
                _row_to_ingest_event({**row, "status": MANUAL_REFRESH_PROCESSING_STATUS})
                for row in rows
            ]

    async def enqueue_enrichment(self, event: IngestEventRecord) -> int:
        """Create an ``enrich_queue`` job for a processed ingest event."""
        query = """
            INSERT INTO enrich_queue (
                tenant_id,
                ingest_event_id,
                job_type,
                priority,
                status,
                attempts,
                payload,
                metadata
            )
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
        """
        payload = {
            "source": event.source,
            "source_event_id": event.source_event_id,
            "source_ref": event.source_ref,
            "event_type": event.event_type,
            "event_payload": event.payload,
        }
        metadata = {
            "provenance": event.provenance,
            "ingest_event_id": event.id,
            "compiled_truth_regen": compiled_truth_regen_metadata(event.source),
        }
        if self._dialect == "postgres":
            return await self._execute_insert_scoped(
                query,
                (
                    event.tenant_id,
                    event.id,
                    "source_event_enrichment",
                    100,
                    "pending",
                    0,
                    _json_dumps(payload),
                    _json_dumps(metadata),
                ),
                tenant_id=event.tenant_id,
            )
        return await self._execute_insert(
            query,
            (
                event.tenant_id,
                event.id,
                "source_event_enrichment",
                100,
                "pending",
                0,
                _json_dumps(payload),
                _json_dumps(metadata),
            ),
        )

    async def mark_processed(self, event: IngestEventRecord) -> None:
        await self._execute_scoped(
            """
            UPDATE ingest_events
            SET status = %s,
                processed_at = CURRENT_TIMESTAMP,
                locked_at = NULL,
                locked_by = NULL,
                error_message = NULL
            WHERE tenant_id = %s AND id = %s
            """,
            ("processed", event.tenant_id, event.id),
            tenant_id=event.tenant_id,
        )

    async def mark_manual_refresh_processed(
        self,
        event: IngestEventRecord,
        *,
        result: dict[str, Any],
    ) -> None:
        metadata = {
            "provenance": event.provenance,
            "manual_refresh_result": result,
        }
        await self._execute_scoped(
            """
            UPDATE ingest_events
            SET status = %s,
                processed_at = CURRENT_TIMESTAMP,
                locked_at = NULL,
                locked_by = NULL,
                error_message = NULL,
                metadata = %s
            WHERE tenant_id = %s AND id = %s
            """,
            ("processed", _json_dumps(metadata), event.tenant_id, event.id),
            tenant_id=event.tenant_id,
        )

    async def mark_failed_or_retry(
        self,
        event: IngestEventRecord,
        *,
        error_message: str,
        max_retries: int,
    ) -> None:
        attempts = event.attempts + 1
        terminal = attempts >= max_retries
        status = "failed" if terminal else "retry"
        processed_expr = "CURRENT_TIMESTAMP" if terminal else "NULL"
        next_attempt_at = None if terminal else _next_retry_at(attempts)
        await self._execute_scoped(
            f"""
            UPDATE ingest_events
            SET status = %s,
                attempts = %s,
                next_attempt_at = %s,
                locked_at = NULL,
                locked_by = NULL,
                processed_at = {processed_expr},
                error_message = %s
            WHERE tenant_id = %s AND id = %s
            """,
            (
                status,
                attempts,
                next_attempt_at,
                error_message[:4000],
                event.tenant_id,
                event.id,
            ),
            tenant_id=event.tenant_id,
        )

    async def mark_manual_refresh_failed_or_retry(
        self,
        event: IngestEventRecord,
        *,
        error_message: str,
        max_retries: int,
        result: dict[str, Any] | None = None,
    ) -> None:
        attempts = event.attempts + 1
        terminal = attempts >= max_retries
        status = "failed" if terminal else "manual_retry"
        processed_expr = "CURRENT_TIMESTAMP" if terminal else "NULL"
        next_attempt_at = None if terminal else _next_retry_at(attempts)
        metadata = {
            "provenance": event.provenance,
            "manual_refresh_result": result or {"status": status},
        }
        await self._execute_scoped(
            f"""
            UPDATE ingest_events
            SET status = %s,
                attempts = %s,
                next_attempt_at = %s,
                locked_at = NULL,
                locked_by = NULL,
                processed_at = {processed_expr},
                error_message = %s,
                metadata = %s
            WHERE tenant_id = %s AND id = %s
            """,
            (
                status,
                attempts,
                next_attempt_at,
                error_message[:4000],
                _json_dumps(metadata),
                event.tenant_id,
                event.id,
            ),
            tenant_id=event.tenant_id,
        )

    async def notion_workspace_sync_status(
        self,
        *,
        tenant_id: str,
        workspace_id: str,
    ) -> dict[str, Any]:
        """Summarise ingest activity for one Notion workspace binding.

        Aggregates the ``ingest_events`` rows whose ``source = 'notion'``
        and whose stored provenance ``workspace_id`` matches, returning
        the counts the settings UI shows (total / processed / pending /
        failed) plus the most recent enqueue + processed timestamps. The
        provenance lives at ``metadata->'provenance'->>'workspace_id'``
        (Postgres JSONB) and is matched in Python on other dialects so the
        method stays test-friendly under SQLite.
        """
        empty = {
            "workspace_id": workspace_id,
            "total_events": 0,
            "processed_events": 0,
            "pending_events": 0,
            "failed_events": 0,
            "last_enqueued_at": None,
            "last_processed_at": None,
        }
        if not workspace_id:
            return empty

        if self._dialect == "postgres":
            rows = await self._execute_scoped(
                """
                SELECT status, created_at, processed_at
                FROM ingest_events
                WHERE tenant_id = %s
                  AND source = 'notion'
                  AND metadata -> 'provenance' ->> 'workspace_id' = %s
                """,
                (tenant_id, workspace_id),
                tenant_id=tenant_id,
            )
        else:
            all_rows = await self._execute_scoped(
                """
                SELECT status, created_at, processed_at, metadata
                FROM ingest_events
                WHERE tenant_id = %s AND source = 'notion'
                """,
                (tenant_id,),
                tenant_id=tenant_id,
            )
            rows = [
                r
                for r in all_rows
                if _json_loads(_json_loads(r.get("metadata")).get("provenance")).get("workspace_id")
                == workspace_id
            ]

        if not rows:
            return empty

        processed = sum(1 for r in rows if r.get("status") == "processed")
        failed = sum(1 for r in rows if r.get("status") in ("failed", "dead"))
        pending = sum(1 for r in rows if r.get("status") in PENDING_STATUSES)
        enqueued_times = [r.get("created_at") for r in rows if r.get("created_at")]
        processed_times = [r.get("processed_at") for r in rows if r.get("processed_at")]
        return {
            "workspace_id": workspace_id,
            "total_events": len(rows),
            "processed_events": processed,
            "pending_events": pending,
            "failed_events": failed,
            "last_enqueued_at": max(enqueued_times) if enqueued_times else None,
            "last_processed_at": max(processed_times) if processed_times else None,
        }

    async def list_recent_activity(
        self,
        *,
        tenant_id: str,
        limit: int = 10,
    ) -> list[dict[str, Any]]:
        """Return recent ingest metadata without source payloads or references."""

        if limit <= 0:
            return []
        limit = min(limit, 50)
        return await self._execute_scoped(
            f"""
            SELECT
                id,
                tenant_id,
                source,
                event_type,
                status,
                attempts,
                created_at,
                updated_at,
                processed_at
            FROM ingest_events
            WHERE tenant_id = %s
            ORDER BY
                COALESCE(processed_at, updated_at, created_at) DESC,
                id DESC
            LIMIT {limit}
            """,
            (tenant_id,),
            tenant_id=tenant_id,
        )

    async def source_activity_summary(
        self,
        *,
        tenant_id: str,
        recent_after: datetime,
    ) -> list[dict[str, Any]]:
        """Return recent per-source ingest counts and timestamps without payloads."""

        return await self._execute_scoped(
            """
            SELECT
                source,
                COUNT(*) AS total_events,
                SUM(CASE WHEN status = 'processed' THEN 1 ELSE 0 END) AS processed_events,
                SUM(
                    CASE
                        WHEN status IN ('pending', 'retry', 'processing') THEN 1
                        WHEN status IN (
                            'manual_request',
                            'manual_retry',
                            'manual_processing'
                        ) THEN 1
                        ELSE 0
                    END
                ) AS open_events,
                SUM(CASE WHEN status IN ('failed', 'dead') THEN 1 ELSE 0 END) AS failed_events,
                MAX(created_at) AS last_enqueued_at,
                MAX(processed_at) AS last_processed_at,
                MAX(COALESCE(processed_at, updated_at, created_at)) AS last_activity_at
            FROM ingest_events
            WHERE tenant_id = %s
              AND COALESCE(processed_at, updated_at, created_at) >= %s
            GROUP BY source
            ORDER BY source ASC
            """,
            (tenant_id, recent_after),
            tenant_id=tenant_id,
        )

    async def delete_created_before(
        self,
        *,
        tenant_id: str,
        cutoff: datetime,
        limit: int,
    ) -> int:
        """Delete up to ``limit`` of the tenant's oldest rows created before ``cutoff``.

        Oldest first by ``id``: the bigserial key follows insert order, so the
        primary-key index serves the ordering without a ``created_at`` index.
        ``= ANY(ARRAY(...))`` keeps the outer delete on primary-key lookups; an
        ``IN (subquery)`` can plan as a hash join over a full table scan.
        Runs in one tenant-scoped transaction so FORCE row-level security
        applies. ``enrich_queue.ingest_event_id`` is ON DELETE SET NULL, so no
        child row blocks the delete. Returns the number of rows deleted.
        """
        if limit <= 0:
            return 0
        async with with_tenant(self._db, tenant_id) as conn:
            if conn is None:
                return 0
            status = await conn.execute(
                """
                DELETE FROM ingest_events
                WHERE id = ANY(ARRAY(
                    SELECT id
                    FROM ingest_events
                    WHERE tenant_id = $1 AND created_at < $2
                    ORDER BY id
                    LIMIT $3
                ))
                """,
                tenant_id,
                cutoff,
                limit,
            )
        return _rowcount_from_asyncpg_status(status)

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

    async def _execute_insert_scoped(
        self,
        query: str,
        args: tuple,
        *,
        tenant_id: str,
    ) -> int:
        async with with_tenant(self._db, tenant_id) as conn:
            if conn is None:
                raise RuntimeError("Postgres tenant connection unavailable")
            pg_query = translate_placeholders(query, len(args))
            return await conn.fetchval(pg_query + " RETURNING id", *args)


def _json_dumps(value: dict[str, Any]) -> str:
    return json.dumps(value, sort_keys=True, default=str)


def _json_loads(value: Any) -> dict[str, Any]:
    if value is None:
        return {}
    if isinstance(value, dict):
        return value
    if isinstance(value, str):
        parsed = json.loads(value)
        return parsed if isinstance(parsed, dict) else {}
    return {}


def _row_to_ingest_event(row: dict[str, Any]) -> IngestEventRecord:
    payload = _json_loads(row.get("event_payload"))
    metadata = _json_loads(row.get("metadata"))
    provenance = _json_loads(metadata.get("provenance"))
    return IngestEventRecord(
        id=int(row["id"]),
        tenant_id=row["tenant_id"],
        source=row["source"],
        source_event_id=row.get("source_id") or row.get("idempotency_key", ""),
        source_ref=row.get("source_ref"),
        event_type=row["event_type"],
        idempotency_key=row["idempotency_key"],
        payload=payload,
        provenance=provenance,
        status=row["status"],
        attempts=int(row.get("attempts") or 0),
        created_at=row.get("created_at"),
        updated_at=row.get("updated_at"),
        next_attempt_at=row.get("next_attempt_at"),
        error_message=row.get("error_message"),
        metadata=metadata,
    )


def _next_retry_at(attempts: int) -> datetime:
    backoff_seconds = min(
        RETRY_BACKOFF_BASE_SECONDS * (5 ** max(attempts - 1, 0)),
        RETRY_BACKOFF_MAX_SECONDS,
    )
    return datetime.now(UTC).replace(tzinfo=None) + timedelta(seconds=backoff_seconds)


class EnrichmentQueueRepository(IngestEventRepository):
    """Backward-compatible alias for code that wants the enrichment queue seam."""
