"""Daily arq cron that deletes ``ingest_events`` rows past the retention window.

Logic lives in :mod:`neura.ingest.retention`. Gated by
``INGEST_EVENTS_RETENTION_ENABLED`` and the worker ``db_pool``. Safe to run on
several workers at once: each batch is one idempotent ``DELETE`` and a row
another worker already removed is simply not counted.

v1 is single-tenant (``neura.db.tenant_context``), so the job prunes
:data:`DEFAULT_TENANT_ID` inside a tenant-scoped transaction, the same binding
every other ``ingest_events`` write uses.
"""

from __future__ import annotations

from typing import Any

import structlog

from neura.config import get_settings
from neura.db.tenant_context import DEFAULT_TENANT_ID
from neura.ingest.retention import prune_ingest_events

logger = structlog.get_logger(__name__)


def _store(ctx: dict[str, Any]) -> Any | None:
    repo = ctx.get("ingest_event_repo")
    if repo is not None:
        return repo
    db_pool = ctx.get("db_pool")
    if db_pool is None:
        return None
    from neura.ingest.repository import IngestEventRepository

    repo = IngestEventRepository(db_pool)
    ctx["ingest_event_repo"] = repo
    return repo


async def process_ingest_events_retention(
    ctx: dict[str, Any],
    *,
    tenant_id: str = DEFAULT_TENANT_ID,
) -> dict[str, Any]:
    settings = get_settings()
    if not settings.INGEST_EVENTS_RETENTION_ENABLED:
        return {"status": "disabled"}
    store = _store(ctx)
    if store is None:
        return {"status": "unavailable", "reason": "db_pool_missing"}
    report = await prune_ingest_events(
        store,
        tenant_id=tenant_id,
        retention_days=settings.INGEST_EVENTS_RETENTION_DAYS,
        batch_size=settings.INGEST_EVENTS_RETENTION_BATCH_SIZE,
        max_rows=settings.INGEST_EVENTS_RETENTION_MAX_ROWS_PER_RUN,
        pause_seconds=settings.INGEST_EVENTS_RETENTION_BATCH_PAUSE_SECONDS,
    )
    logger.info(
        "ingest_events.retention.done",
        retention_days=settings.INGEST_EVENTS_RETENTION_DAYS,
        **report.as_dict(),
    )
    return {"status": "completed", **report.as_dict()}
