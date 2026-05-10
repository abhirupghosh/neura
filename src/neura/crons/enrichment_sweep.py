"""Enrichment sweep cron for stale org-brain entities."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Protocol

from neura.crons.harness import CronCheckpoint, CronJobResult, CronRunContext


@dataclass(frozen=True)
class EnrichmentEntityRecord:
    """Entity eligible for queue-backed enrichment."""

    id: str
    tenant_id: str
    entity_type: str
    display_name: str
    last_enriched_at: datetime | None = None


class EnrichmentSweepStore(Protocol):
    """Existing enrich_queue seam used by the sweep."""

    async def list_entities_for_enrichment(
        self,
        *,
        tenant_id: str,
        stale_before: datetime,
        cursor: str | None,
        limit: int,
    ) -> tuple[EnrichmentEntityRecord, ...]: ...

    async def enqueue_entity_enrichment(
        self,
        *,
        entity: EnrichmentEntityRecord,
        idempotency_key: str,
    ) -> int: ...


class EnrichmentSweepJob:
    """Find entities not enriched in 90+ days and queue refresh work."""

    name = "enrichment-sweep"
    default_budget = 250
    lease_ttl_seconds = 600

    def __init__(self, store: EnrichmentSweepStore, *, stale_days: int = 90) -> None:
        self._store = store
        self._stale_days = stale_days

    async def run(self, context: CronRunContext) -> CronJobResult:
        stale_before = context.now - timedelta(days=self._stale_days)
        entities = await self._store.list_entities_for_enrichment(
            tenant_id=context.tenant_id,
            stale_before=stale_before,
            cursor=context.checkpoint.cursor,
            limit=context.budget.max_items + 1,
        )
        enqueued = 0
        processed = 0
        last_cursor = context.checkpoint.cursor
        for entity in entities:
            if not context.consume_budget():
                break
            processed += 1
            last_cursor = entity.id
            idempotency_key = f"enrichment-sweep:{entity.tenant_id}:{entity.id}"
            is_new = await context.claim_idempotency_key(
                idempotency_key,
                {"entity_id": entity.id, "entity_type": entity.entity_type},
            )
            if not is_new:
                continue
            await self._store.enqueue_entity_enrichment(
                entity=entity,
                idempotency_key=idempotency_key,
            )
            enqueued += 1

        return CronJobResult(
            processed=processed,
            enqueued=enqueued,
            news_count=enqueued,
            checkpoint=CronCheckpoint(cursor=last_cursor),
        )
