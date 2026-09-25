"""Hourly arq job for prompt features + session failure modes (project 033 §2-3).

Runs :func:`neura.telemetry.prompt_quality_derivation.run_incremental` on the
telemetry pool at minute :27 — after the productivity rollup (:17), whose
``telemetry_fact_agent_questions`` rows the avoidable-question rule reads,
and clear of the session-PR linkage (:47).

Same gate as the other telemetry rollups: a cron tick no-ops unless
``TELEMETRY_ROLLUPS_ENABLED`` is truthy (``force=True`` bypasses it).
"""

from __future__ import annotations

from typing import Any

import structlog

from neura.queue.jobs.telemetry_rollups import _resolve_telemetry_pool, _rollups_enabled
from neura.telemetry.prompt_quality_derivation import DEFAULT_LOOKBACK_HOURS, run_incremental

logger = structlog.get_logger(__name__)


async def process_prompt_quality(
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
            logger.warning("prompt_quality.rollup_failed", exc_info=True)
            raise
