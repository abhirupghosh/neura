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

While generation is off or unconfigured the tick still runs the free upkeep
(:func:`~neura.telemetry.session_digest_derivation.run_upkeep`): stored
digests are re-redacted after a redaction bump and orphaned ones dropped —
search serves only digests under the current redaction rules, so they must
not wait for the paid path to come back on.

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
from neura.telemetry.session_digest_derivation import (
    MAX_DIGESTS_PER_RUN,
    run_incremental,
    run_upkeep,
)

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
    reason: str | None = None
    client = None
    if not settings.TELEMETRY_DIGESTS_ENABLED:
        reason = "digests_disabled"
    else:
        client = digest_client_from_settings(settings)
        if client is None:
            reason = "gateway_unconfigured"
    try:
        pool = await _resolve_telemetry_pool(ctx)
        if pool is None:
            out: dict[str, Any] = {"status": "unavailable", "reason": "telemetry_pool_missing"}
            return out if reason is None else {**out, "generation": reason}
        async with pool.pool.acquire() as conn:
            if client is None:
                # Generation is off: the no-model upkeep still runs.
                return {"status": "disabled", "reason": reason, "upkeep": await run_upkeep(conn)}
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
        if client is not None:
            await client.aclose()
