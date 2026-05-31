"""Nightly arq rollup jobs for the Phase 5 fact tables (NEURA-651).

Two jobs:

* :func:`process_parallelism_rollup` — for every (user_id, day) pair
  with sessions in the last ``window_days`` (default 30), recompute
  ``telemetry_fact_parallelism`` via
  :func:`neura.telemetry.parallelism.compute_user_parallelism` and
  UPSERT the result.

* :func:`process_transitions_rollup` — for every session whose
  ``last_event_at`` advanced since ``since`` (default 24h ago),
  recompute ``telemetry_fact_transitions`` via
  :func:`neura.telemetry.transitions.compute_session_transitions` and
  replace the row set per-session-atomically.

Schedule (arq ``cron_jobs``):

* Parallelism — 04:00 UTC daily.
* Transitions — 04:30 UTC daily.

Both are gated by the presence of the telemetry pool — when
``TELEMETRY_DATABASE_URL`` is unset the job is a structured no-op so
an accidental enqueue in dev doesn't crash the worker.

Why arq cron and not the ``neura.crons`` harness:

* The ``neura.crons`` harness (used by ``brain_lint`` /
  ``tier_leak_canary`` / ``enrichment_sweep``) is built around the
  main app DB's lease + checkpoint primitives — it expects the org-
  brain workspace tables. The telemetry rollups talk to a separate
  Timescale instance and need no per-tenant lease (the rollup is
  org-global). Plain arq cron with a single-instance gate is the
  simpler fit.
* Re-running either job is idempotent (UPSERT for parallelism,
  DELETE-then-INSERT inside a transaction for transitions), so a
  duplicate cron tick on a multi-instance deploy is harmless — the
  second run overwrites the first.
"""

from __future__ import annotations

import os
from datetime import UTC, datetime, timedelta
from typing import Any

import structlog

from neura.telemetry.parallelism import (
    compute_user_parallelism,
    list_user_day_pairs,
    upsert_parallelism,
)
from neura.telemetry.transitions import (
    compute_session_transitions,
    list_sessions_updated_since,
    replace_session_transitions,
)

logger = structlog.get_logger(__name__)


# Default window for the parallelism rollup. 30 days is wider than the
# dashboard's default 7d view so a brief outage doesn't leave a hole;
# UPSERT semantics make the wider window cheap (existing rows are
# overwritten with the freshly-computed value).
DEFAULT_PARALLELISM_WINDOW_DAYS = 30

# Default lookback for the transitions rollup. The job rebuilds every
# session whose ``last_event_at`` is within the window — a 24h default
# catches the previous-day's activity while skipping the long tail of
# inactive sessions that don't need re-derivation.
DEFAULT_TRANSITIONS_LOOKBACK_HOURS = 24

# Gating env flag — when set to one of the truthy literals, the rollup
# jobs actually run. Default OFF so a multi-worker deploy doesn't fan
# out N rollups per tick; the operator opts a single instance in.
_ENABLE_ENV = "TELEMETRY_ROLLUPS_ENABLED"


def _rollups_enabled() -> bool:
    return os.environ.get(_ENABLE_ENV, "").lower() in ("1", "true", "yes", "on")


# ---------------------------------------------------------------------------
# Pool resolution
# ---------------------------------------------------------------------------


async def _resolve_telemetry_pool(ctx: dict[str, Any]) -> Any | None:
    """Return a live telemetry DatabasePool, building one if necessary.

    Caches on ``ctx['telemetry_db_pool']`` so subsequent ticks reuse
    the same pool. Returns None when ``TELEMETRY_DATABASE_URL`` is
    unset — the caller short-circuits in that case.
    """
    pool = ctx.get("telemetry_db_pool")
    if pool is not None:
        return pool

    # Lazy import — keeps the worker bootstrap cheap when the telemetry
    # subsystem isn't in play.
    from neura.db.telemetry_pool import (
        TelemetryNotConfiguredError,
        get_telemetry_pool,
    )

    try:
        pool = await get_telemetry_pool()
    except TelemetryNotConfiguredError:
        return None
    except Exception:
        logger.warning("telemetry.rollup.pool_unavailable", exc_info=True)
        return None
    ctx["telemetry_db_pool"] = pool
    return pool


# ---------------------------------------------------------------------------
# Parallelism rollup
# ---------------------------------------------------------------------------


async def process_parallelism_rollup(
    ctx: dict[str, Any],
    *,
    window_days: int = DEFAULT_PARALLELISM_WINDOW_DAYS,
) -> dict[str, Any]:
    """Recompute ``telemetry_fact_parallelism`` for the trailing window.

    Walks every distinct ``(user_id, day)`` with at least one
    ``telemetry_sessions`` row in the window. UPSERT semantics make
    the wider window cheap.

    Returns a stats dict the arq job log carries forward.
    """
    if not _rollups_enabled():
        return {"status": "disabled"}

    pool = await _resolve_telemetry_pool(ctx)
    if pool is None:
        return {"status": "unavailable", "reason": "telemetry_pool_missing"}

    until = datetime.now(tz=UTC)
    since = until - timedelta(days=window_days)

    processed = 0
    errors = 0

    async with pool.pool.acquire() as conn:
        pairs = await list_user_day_pairs(conn, since, until)
        for user_id, day in pairs:
            try:
                row = await compute_user_parallelism(conn, user_id, day)
                await upsert_parallelism(conn, row)
                processed += 1
            except Exception:
                errors += 1
                logger.warning(
                    "telemetry.parallelism_rollup.row_failed",
                    user_id=user_id,
                    day=str(day),
                    exc_info=True,
                )

    logger.info(
        "telemetry.parallelism_rollup.done",
        processed=processed,
        errors=errors,
        window_days=window_days,
    )
    return {
        "status": "completed",
        "processed": processed,
        "errors": errors,
        "window_days": window_days,
    }


# ---------------------------------------------------------------------------
# Transitions rollup
# ---------------------------------------------------------------------------


async def process_transitions_rollup(
    ctx: dict[str, Any],
    *,
    lookback_hours: int = DEFAULT_TRANSITIONS_LOOKBACK_HOURS,
) -> dict[str, Any]:
    """Recompute ``telemetry_fact_transitions`` for sessions touched in the window.

    Walks every distinct ``session_id`` with ``last_event_at >= now -
    lookback_hours``. Per-session DELETE-then-INSERT inside one
    asyncpg transaction; ``ON CONFLICT DO NOTHING`` on the INSERT
    half makes a concurrent re-run harmless.
    """
    if not _rollups_enabled():
        return {"status": "disabled"}

    pool = await _resolve_telemetry_pool(ctx)
    if pool is None:
        return {"status": "unavailable", "reason": "telemetry_pool_missing"}

    since = datetime.now(tz=UTC) - timedelta(hours=lookback_hours)

    processed = 0
    transitions_written = 0
    errors = 0

    async with pool.pool.acquire() as conn:
        session_ids = await list_sessions_updated_since(conn, since)
        for sid in session_ids:
            try:
                transitions = await compute_session_transitions(conn, sid)
                async with conn.transaction():
                    await replace_session_transitions(conn, sid, transitions)
                transitions_written += len(transitions)
                processed += 1
            except Exception:
                errors += 1
                logger.warning(
                    "telemetry.transitions_rollup.session_failed",
                    session_id=sid,
                    exc_info=True,
                )

    logger.info(
        "telemetry.transitions_rollup.done",
        processed=processed,
        transitions_written=transitions_written,
        errors=errors,
        lookback_hours=lookback_hours,
    )
    return {
        "status": "completed",
        "processed": processed,
        "transitions_written": transitions_written,
        "errors": errors,
        "lookback_hours": lookback_hours,
    }
