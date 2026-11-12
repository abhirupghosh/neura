"""Age-based retention for ``ingest_events``.

The webhook request that writes a row also materializes it inline
(``neura.server.app._safe_enqueue_ingest_event``); nothing reads a row back
afterwards, so rows past the retention window only cost storage. The prune
deletes them in bounded batches, oldest first, with a pause between batches so
it never holds long locks or floods WAL in one statement, and stops at a
per-run cap so one run has a bounded duration.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Protocol

import structlog

logger = structlog.get_logger(__name__)


class IngestEventPruneStore(Protocol):
    async def delete_created_before(
        self,
        *,
        tenant_id: str,
        cutoff: datetime,
        limit: int,
    ) -> int: ...


@dataclass(frozen=True)
class RetentionReport:
    tenant_id: str
    cutoff: datetime
    deleted: int
    batches: int
    capped: bool

    def as_dict(self) -> dict[str, object]:
        return {
            "tenant_id": self.tenant_id,
            "cutoff": self.cutoff.isoformat(),
            "deleted": self.deleted,
            "batches": self.batches,
            "capped": self.capped,
        }


def retention_cutoff(retention_days: int, *, now: datetime | None = None) -> datetime:
    """Naive-UTC cutoff, matching the naive ``created_at`` column (UTC server)."""
    if retention_days < 1:
        raise ValueError("retention_days must be at least 1")
    current = now or datetime.now(UTC)
    if current.tzinfo is not None:
        current = current.astimezone(UTC).replace(tzinfo=None)
    return current - timedelta(days=retention_days)


async def prune_ingest_events(
    store: IngestEventPruneStore,
    *,
    tenant_id: str,
    retention_days: int,
    batch_size: int,
    max_rows: int,
    pause_seconds: float,
    now: datetime | None = None,
    sleep: Callable[[float], Awaitable[object]] = asyncio.sleep,
) -> RetentionReport:
    """Delete the tenant's rows older than ``retention_days``.

    Loops until a batch comes back short (nothing older is left) or the run
    has deleted ``max_rows``. The cutoff is fixed once per run.
    """
    if batch_size < 1:
        raise ValueError("batch_size must be at least 1")
    if max_rows < 1:
        raise ValueError("max_rows must be at least 1")
    cutoff = retention_cutoff(retention_days, now=now)
    deleted = 0
    batches = 0
    while deleted < max_rows:
        limit = min(batch_size, max_rows - deleted)
        try:
            removed = await store.delete_created_before(
                tenant_id=tenant_id, cutoff=cutoff, limit=limit
            )
        except Exception:
            # Earlier batches are already committed; record them before re-raising.
            logger.warning(
                "ingest_events.retention.batch_failed",
                tenant_id=tenant_id,
                cutoff=cutoff.isoformat(),
                deleted=deleted,
                batches=batches,
                exc_info=True,
            )
            raise
        batches += 1
        deleted += removed
        if removed < limit:
            break
        if deleted < max_rows and pause_seconds > 0:
            await sleep(pause_seconds)
    return RetentionReport(
        tenant_id=tenant_id,
        cutoff=cutoff,
        deleted=deleted,
        batches=batches,
        capped=deleted >= max_rows,
    )
