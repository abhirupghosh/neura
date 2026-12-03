"""Hourly arq job for jev repository attribution (telemetry migration 028).

Runs :func:`neura.telemetry.repo_attribution_derivation.run_incremental` on the
telemetry pool at minute :12 — fifteen minutes after the L1 projection (:57)
it reads, five after the digests (:07), and clear of the other hourly
telemetry ticks (:17 productivity, :27 prompt quality, :37 comment objective,
:47 PR linkage).

jev calls spend money, so the gates are no-op statuses rather than errors:

* ``TELEMETRY_ROLLUPS_ENABLED`` (same opt-in as every telemetry rollup;
  ``force=True`` bypasses it),
* ``TELEMETRY_REPO_INFERENCE_ENABLED`` (default off) plus
  ``AI_GATEWAY_API_KEY`` — ``force`` does not bypass these,
* the telemetry pool.

While inference is off or unconfigured the tick still runs the free upkeep
(:func:`~neura.telemetry.repo_attribution_derivation.run_upkeep`). While it is
on, each tick first normalizes attributions spelled other than their catalog
repository (``platform-worktrees`` → ``platform``, no model call), then
infers. Each tick is bounded by ``TELEMETRY_REPO_INFERENCE_MAX_FAMILIES``, a
wall-clock budget and ``TELEMETRY_REPO_INFERENCE_DAILY_TOKEN_BUDGET``. The backfill and the
evaluation are ``scripts/backfill_session_repo_attribution.py``.
"""

from __future__ import annotations

from typing import Any

import structlog

from neura.config import get_settings
from neura.queue.jobs.telemetry_rollups import _resolve_telemetry_pool, _rollups_enabled
from neura.telemetry.jev import JevClient
from neura.telemetry.repo_attribution_derivation import run_incremental, run_upkeep

logger = structlog.get_logger(__name__)


def repo_inference_client(settings: Any) -> JevClient | None:
    """A jev client when repository inference is on and the gateway key is set."""
    if not getattr(settings, "TELEMETRY_REPO_INFERENCE_ENABLED", False):
        return None
    key = getattr(settings, "AI_GATEWAY_API_KEY", "")
    if not key:
        return None
    return JevClient(key, model=getattr(settings, "JEV_MODEL", "typesafe-ai/jev"))


async def process_repo_inference(
    ctx: dict[str, Any],
    *,
    max_families: int | None = None,
    force: bool = False,
) -> dict[str, Any]:
    if not force and not _rollups_enabled():
        return {"status": "disabled"}
    settings = get_settings()
    reason: str | None = None
    client: JevClient | None = None
    if not settings.TELEMETRY_REPO_INFERENCE_ENABLED:
        reason = "repo_inference_disabled"
    else:
        client = repo_inference_client(settings)
        if client is None:
            reason = "gateway_unconfigured"
    try:
        pool = await _resolve_telemetry_pool(ctx)
        if pool is None:
            out: dict[str, Any] = {"status": "unavailable", "reason": "telemetry_pool_missing"}
            return out if reason is None else {**out, "inference": reason}
        async with pool.pool.acquire() as conn:
            if client is None:
                return {"status": "disabled", "reason": reason, "upkeep": await run_upkeep(conn)}
            return await run_incremental(
                conn,
                client,
                idle_minutes=settings.TELEMETRY_REPO_INFERENCE_IDLE_MINUTES,
                budget_tokens=settings.TELEMETRY_REPO_INFERENCE_DAILY_TOKEN_BUDGET,
                max_families=max_families or settings.TELEMETRY_REPO_INFERENCE_MAX_FAMILIES,
            )
    except Exception:
        logger.warning("repo_inference.rollup_failed", exc_info=True)
        raise
    finally:
        if client is not None:
            await client.aclose()
