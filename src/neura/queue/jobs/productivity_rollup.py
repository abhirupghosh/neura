"""Hourly arq job for the productivity fact tables (project 032).

:func:`process_productivity_rollup` re-derives every session touched in the
trailing ``lookback_hours`` and rebuilds the affected users' hourly rows via
:func:`neura.telemetry.productivity_derivation.run_incremental`. With
``full=True`` it runs the whole-history backfill instead (the admin
``POST /api/productivity/refresh?full=true`` path).

Gated like the other telemetry rollups: a cron tick no-ops unless
``TELEMETRY_ROLLUPS_ENABLED`` is truthy, so only the opted-in worker runs
it. ``force=True`` (set by the admin refresh endpoint, which enqueues a
single job) bypasses the gate. An advisory lock inside the derivation makes
concurrent runs harmless: the loser returns ``{"status": "locked"}``.
"""

from __future__ import annotations

from typing import Any

import structlog

from neura.queue.jobs.telemetry_rollups import _resolve_telemetry_pool, _rollups_enabled
from neura.telemetry.productivity_derivation import (
    DEFAULT_LOOKBACK_HOURS,
    run_backfill,
    run_incremental,
)

logger = structlog.get_logger(__name__)

# Worker-side timeout for the enqueued job (a full backfill takes hours).
PRODUCTIVITY_JOB_TIMEOUT_SEC = 6 * 3600


async def process_productivity_rollup(
    ctx: dict[str, Any],
    *,
    lookback_hours: int = DEFAULT_LOOKBACK_HOURS,
    full: bool = False,
    force: bool = False,
) -> dict[str, Any]:
    if not force and not _rollups_enabled():
        return {"status": "disabled"}
    pool = await _resolve_telemetry_pool(ctx)
    if pool is None:
        return {"status": "unavailable", "reason": "telemetry_pool_missing"}
    async with pool.pool.acquire() as conn:
        try:
            if full:
                return await run_backfill(conn)
            return await run_incremental(conn, lookback_hours=lookback_hours)
        except Exception:
            logger.warning("productivity.rollup_failed", full=full, exc_info=True)
            raise
