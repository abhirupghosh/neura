"""Hourly arq job for the L1 session-text projection (telemetry migration 024).

Runs :func:`neura.telemetry.session_text_derivation.run_incremental` on the
telemetry pool at minute :57, clear of the other hourly telemetry ticks
(:17 productivity, :27 prompt quality, :37 comment objective, :47 PR linkage).
Each run is bounded by what was ingested since the last one and by a wall-clock
budget under the cron's timeout: sessions are projected in batches from their
own ``seq`` watermark, one transaction per page of events, so a tick that is
cut short (``partial``, or cancelled) loses nothing and the next one continues.

Same gate as the other telemetry rollups: a cron tick no-ops unless
``TELEMETRY_ROLLUPS_ENABLED`` is truthy (``force=True`` bypasses it). The
full-history backfill is ``scripts/backfill_session_text.py``.
"""

from __future__ import annotations

from typing import Any

import structlog

from neura.queue.jobs.telemetry_rollups import _resolve_telemetry_pool, _rollups_enabled
from neura.telemetry.session_text_derivation import DEFAULT_LOOKBACK_HOURS, run_incremental

logger = structlog.get_logger(__name__)


async def process_session_text(
    ctx: dict[str, Any],
    *,
    lookback_hours: int = DEFAULT_LOOKBACK_HOURS,
    force: bool = False,
) -> dict[str, Any]:
    if not force and not _rollups_enabled():
        return {"status": "disabled"}
    pool = await _resolve_telemetry_pool(ctx)
    if pool is None:
        return {"status": "unavailable", "reason": "telemetry_pool_missing"}
    async with pool.pool.acquire() as conn:
        try:
            return await run_incremental(conn, lookback_hours=lookback_hours)
        except Exception:
            logger.warning("session_text.rollup_failed", exc_info=True)
            raise
