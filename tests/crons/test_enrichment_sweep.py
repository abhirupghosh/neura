"""Tests for enrichment-sweep queue behavior."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from neura.crons.enrichment_sweep import EnrichmentEntityRecord, EnrichmentSweepJob
from neura.crons.harness import CronHarness, CronRunStatus, InMemoryCronStateStore


class FakeEnrichmentSweepStore:
    def __init__(self, entities: tuple[EnrichmentEntityRecord, ...]) -> None:
        self.entities = entities
        self.enqueued: list[tuple[EnrichmentEntityRecord, str]] = []

    async def list_entities_for_enrichment(
        self,
        *,
        tenant_id: str,
        stale_before: datetime,
        cursor: str | None,
        limit: int,
    ) -> tuple[EnrichmentEntityRecord, ...]:
        candidates = [
            entity
            for entity in sorted(self.entities, key=lambda row: row.id)
            if entity.tenant_id == tenant_id
            and (entity.last_enriched_at is None or entity.last_enriched_at <= stale_before)
            and (cursor is None or entity.id > cursor)
        ]
        return tuple(candidates[:limit])

    async def enqueue_entity_enrichment(
        self,
        *,
        entity: EnrichmentEntityRecord,
        idempotency_key: str,
    ) -> int:
        self.enqueued.append((entity, idempotency_key))
        return len(self.enqueued)


async def test_enrichment_sweep_enqueues_entities_stale_for_90_days() -> None:
    now = datetime(2026, 5, 10, tzinfo=UTC)
    store = FakeEnrichmentSweepStore(
        (
            EnrichmentEntityRecord(
                id="e1",
                tenant_id="platform",
                entity_type="person",
                display_name="Old",
                last_enriched_at=now - timedelta(days=91),
            ),
            EnrichmentEntityRecord(
                id="e2",
                tenant_id="platform",
                entity_type="person",
                display_name="Fresh",
                last_enriched_at=now - timedelta(days=3),
            ),
        )
    )

    result = await CronHarness(InMemoryCronStateStore()).run_once(
        EnrichmentSweepJob(store),
        now=now,
    )

    assert result.status == CronRunStatus.COMPLETED
    assert result.processed == 1
    assert result.enqueued == 1
    assert store.enqueued[0][0].id == "e1"
    assert store.enqueued[0][1] == "enrichment-sweep:platform:e1"


async def test_enrichment_sweep_respects_budget_and_checkpoints() -> None:
    now = datetime(2026, 5, 10, tzinfo=UTC)
    store = FakeEnrichmentSweepStore(
        (
            EnrichmentEntityRecord("e1", "platform", "person", "One", None),
            EnrichmentEntityRecord("e2", "platform", "person", "Two", None),
        )
    )
    state = InMemoryCronStateStore()
    harness = CronHarness(state)
    job = EnrichmentSweepJob(store)

    first = await harness.run_once(job, budget_limit=1, now=now)
    second = await harness.run_once(job, budget_limit=1, now=now + timedelta(minutes=1))

    assert first.budget_exhausted is True
    assert first.checkpoint is not None
    assert first.checkpoint.cursor == "e1"
    assert second.checkpoint is not None
    assert second.checkpoint.cursor == "e2"
    assert [entity.id for entity, _ in store.enqueued] == ["e1", "e2"]


async def test_enrichment_sweep_idempotency_avoids_duplicate_queue_jobs() -> None:
    now = datetime(2026, 5, 10, tzinfo=UTC)
    store = FakeEnrichmentSweepStore(
        (EnrichmentEntityRecord("e1", "platform", "person", "One", None),)
    )
    state = InMemoryCronStateStore()
    harness = CronHarness(state)
    job = EnrichmentSweepJob(store)

    first = await harness.run_once(job, now=now)
    await state.save_checkpoint(
        job_name=job.name, tenant_id="platform", checkpoint=first.checkpoint
    )
    second = await harness.run_once(job, now=now + timedelta(minutes=1))

    assert first.enqueued == 1
    assert second.enqueued == 0
    assert len(store.enqueued) == 1
