"""Hourly arq job for session-family digests (L2, telemetry migration 025).

Runs :func:`neura.telemetry.session_digest_derivation.run_incremental` on the
telemetry pool at minute :07 — ten minutes after the L1 projection (:57) it
reads, and clear of the other hourly telemetry ticks (:17 productivity, :27
prompt quality, :37 comment objective, :47 PR linkage).

Digests spend money, so the gates are no-op statuses rather than errors:

* ``TELEMETRY_ROLLUPS_ENABLED`` (same opt-in as every telemetry rollup;
  ``force=True`` bypasses it),
* ``TELEMETRY_DIGESTS_ENABLED`` (default off) plus ``AI_GATEWAY_API_KEY`` and
  ``TELEMETRY_DIGEST_MODEL`` — ``force`` does not bypass these,
* the telemetry pool.

Each tick is bounded by a family count, a wall-clock budget and
``TELEMETRY_DIGEST_DAILY_TOKEN_BUDGET``. The backfill is
``scripts/backfill_session_digests.py``.
"""

from __future__ import annotations

from typing import Any

import structlog

from neura.config import get_settings
from neura.queue.jobs.telemetry_rollups import _resolve_telemetry_pool, _rollups_enabled
from neura.telemetry.gateway_chat import digest_client_from_settings
from neura.telemetry.session_digest_derivation import MAX_DIGESTS_PER_RUN, run_incremental

logger = structlog.get_logger(__name__)


async def process_session_digests(
    ctx: dict[str, Any],
    *,
    max_digests: int = MAX_DIGESTS_PER_RUN,
    force: bool = False,
) -> dict[str, Any]:
    if not force and not _rollups_enabled():
        return {"status": "disabled"}
    settings = get_settings()
    if not settings.TELEMETRY_DIGESTS_ENABLED:
        return {"status": "disabled", "reason": "digests_disabled"}
    client = digest_client_from_settings(settings)
    if client is None:
        return {"status": "disabled", "reason": "gateway_unconfigured"}
    try:
        pool = await _resolve_telemetry_pool(ctx)
        if pool is None:
            return {"status": "unavailable", "reason": "telemetry_pool_missing"}
        async with pool.pool.acquire() as conn:
            return await run_incremental(
                conn,
                client,
                idle_minutes=settings.TELEMETRY_DIGEST_IDLE_MINUTES,
                budget_tokens=settings.TELEMETRY_DIGEST_DAILY_TOKEN_BUDGET,
                max_digests=max_digests,
            )
    except Exception:
        logger.warning("session_digest.rollup_failed", exc_info=True)
        raise
    finally:
        await client.aclose()
