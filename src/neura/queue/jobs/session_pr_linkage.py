"""Hourly arq job for session -> PR / branch linkage (project 033, pipeline §1).

Runs :func:`neura.telemetry.session_pr_derivation.run_incremental` on the
telemetry pool. Branch-based links read ``github_prs`` from the main DB via
``ctx['db_pool']``; when that pool is absent the run still writes URL links
and branches and reports ``branch_linking: false``.

Same gate as the other telemetry rollups: a cron tick no-ops unless
``TELEMETRY_ROLLUPS_ENABLED`` is truthy (``force=True`` bypasses it). Kept
out of the request-path ingest on purpose: extraction reads whole-session
payloads, which must never add latency to ``/api/telemetry`` uploads.
"""

from __future__ import annotations

from typing import Any

import structlog

from neura.queue.jobs.telemetry_rollups import _resolve_telemetry_pool, _rollups_enabled
from neura.telemetry.session_pr_derivation import (
    DEFAULT_LOOKBACK_HOURS,
    lookup_from_db_pool,
    run_incremental,
)

logger = structlog.get_logger(__name__)


async def process_session_pr_linkage(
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
    lookup = lookup_from_db_pool(ctx.get("db_pool"))
    async with pool.pool.acquire() as conn:
        try:
            return await run_incremental(conn, lookup=lookup, lookback_hours=lookback_hours)
        except Exception:
            logger.warning("session_prs.rollup_failed", exc_info=True)
            raise
