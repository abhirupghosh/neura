"""Stale-claim reaper for ``agent_orchestrator.ticket_claim``.

ADR-0017 §Decision 3. A background coroutine runs every
``interval_seconds`` and calls :meth:`TicketClaimRepository.reap_stale`
to release claims whose ``last_heartbeat_at`` exceeds the claim's TTL.
Released rows get ``released_reason='heartbeat_timeout'`` so downstream
auditors can distinguish from manual releases.

Multi-instance safety
---------------------
Because the reaper is gated by the per-deployment env var
``ORCHESTRATOR_REAPER_ENABLED``, we default it to **off** so that
multi-instance deploys do not run N reapers in parallel. When we flip
the flag on we will pin it to a single instance (or accept the
double-reap, which is harmless because ``reap_stale`` is idempotent —
the SQL's ``WHERE released_at IS NULL`` guard makes the second sweep
a no-op).
"""

from __future__ import annotations

import asyncio
from typing import Any

import structlog

from neura.agent_orchestrator.repositories import TicketClaimRepository

logger = structlog.get_logger(__name__)


DEFAULT_REAPER_INTERVAL_SECONDS: int = 60


async def run_reaper(pool: Any, *, interval_seconds: int = DEFAULT_REAPER_INTERVAL_SECONDS) -> None:
    """Run the stale-claim sweep loop until cancelled.

    On each tick:

    1. Call ``TicketClaimRepository.reap_stale()``.
    2. Log the list of released ``claim_token`` strings (always logged,
       even if empty, at debug — useful when validating the cadence).

    The loop swallows transient exceptions (e.g. DB pool blip) and
    waits one interval before retrying so a brief outage does not kill
    the reaper for the lifetime of the process.
    """
    if interval_seconds <= 0:
        raise ValueError("interval_seconds must be > 0")
    repo = TicketClaimRepository(pool)
    logger.info("reaper.started", interval_seconds=interval_seconds)
    try:
        while True:
            try:
                released = await repo.reap_stale()
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001 — resilient sweep
                logger.warning(
                    "reaper.sweep_failed",
                    error=f"{type(exc).__name__}: {exc}",
                )
            else:
                if released:
                    logger.info(
                        "reaper.released_stale_claims",
                        count=len(released),
                        claim_tokens=released,
                    )
                else:
                    logger.debug("reaper.tick", released=0)
            await asyncio.sleep(interval_seconds)
    except asyncio.CancelledError:
        logger.info("reaper.stopped")
        raise


__all__ = [
    "DEFAULT_REAPER_INTERVAL_SECONDS",
    "run_reaper",
]
