"""Hourly arq job that keeps the session lineage right (telemetry migration 031).

Migration 031 only adds the session table's ``parent_via`` and
``lineage_root_id`` columns; this job fills them (all its SQL lives in the
telemetry repository, on the telemetry pool), and ingest
(:meth:`TelemetrySessionRepository.refresh_lineage_roots`) keeps each
uploaded session current. The sweep catches what ingest cannot: every row
stored before 031 or by the previous release during a rolling deploy, a
parent and child uploaded by two batches that committed without seeing each
other, and anything an ingest refresh's bounds or timeout left behind.

It walks the whole table by id, ``batch`` sessions per transaction (each
statement under ``LINEAGE_SWEEP_TIMEOUT_MS``), committing between batches, so
it never holds more than one batch's row locks and always finishes a pass: a
row it cannot repair is looked at once per pass, not ahead of the rest. A
tick stops after ``time_budget_s`` and leaves its cursor in Redis for the
next tick; the pass after the last batch starts over.

The post-deploy backfill is automatic: the cron also runs at worker start,
and whenever a session has no materialized root (every row, right after
migration 031) the run ignores the time budget and finishes the table. Not
gated by ``TELEMETRY_ROLLUPS_ENABLED``: the transcript lists read these
columns, so this is correctness, not an optional rollup. ``force=True`` runs
one complete pass from the first id with no time budget (the manual
fallback; from a shell, ``await process_lineage_roots({}, force=True)``).
"""

from __future__ import annotations

import uuid
from time import monotonic
from typing import Any

import structlog

from neura.db.repositories.telemetry_repo import TelemetrySessionRepository
from neura.queue.jobs.telemetry_rollups import _resolve_telemetry_pool
from neura.redis_keys import _prefix

logger = structlog.get_logger(__name__)

#: Where a tick leaves off (the last session id it repaired).
CURSOR_KEY = "telemetry:lineage_sweep:cursor"
#: A cursor older than this is dropped (the next tick starts a fresh pass).
_CURSOR_TTL_SECONDS = 7 * 24 * 3600


async def _load_cursor(redis: Any) -> str | None:
    """The saved cursor, or ``None``; a value that is not a session id is dropped."""
    if redis is None:
        return None
    try:
        raw = await redis.get(_prefix(CURSOR_KEY))
    except Exception:
        logger.warning("telemetry.lineage_roots.cursor_read_failed", exc_info=True)
        return None
    if raw is None:
        return None
    text = raw.decode(errors="replace") if isinstance(raw, bytes) else str(raw)
    try:
        return str(uuid.UUID(text))
    except ValueError:
        logger.warning("telemetry.lineage_roots.cursor_malformed", cursor=text[:64])
        await _save_cursor(redis, None)
        return None


async def _save_cursor(redis: Any, cursor: str | None) -> None:
    if redis is None:
        return
    try:
        if cursor is None:
            await redis.delete(_prefix(CURSOR_KEY))
        else:
            await redis.set(_prefix(CURSOR_KEY), cursor, ex=_CURSOR_TTL_SECONDS)
    except Exception:
        logger.warning("telemetry.lineage_roots.cursor_write_failed", exc_info=True)


async def process_lineage_roots(
    ctx: dict[str, Any],
    *,
    batch: int = 2000,
    time_budget_s: float = 600.0,
    force: bool = False,
) -> dict[str, Any]:
    """One tick of the sweep; see the module docstring.

    Modes, in ``mode`` of the result: ``forced`` (``force=True``: a whole
    pass from the first id, no time budget, no cursor); ``backfill`` (some
    session has no materialized root yet, e.g. right after migration 031 or
    a rolling deploy: from the saved cursor to the end of the table, no time
    budget, so the lists are right within one run rather than spread over
    hourly ticks; the cron also runs at worker start); ``tick`` (otherwise:
    from the saved cursor until ``time_budget_s``).
    """
    pool = await _resolve_telemetry_pool(ctx)
    if pool is None:
        return {"status": "unavailable", "reason": "telemetry_pool_missing"}
    repo = TelemetrySessionRepository(pool)
    redis = None if force else ctx.get("redis")
    cursor = await _load_cursor(redis)
    if force:
        mode = "forced"
    elif await repo.has_unrooted_sessions():
        mode = "backfill"
    else:
        mode = "tick"
    started = monotonic()
    totals: dict[str, Any] = {
        "mode": mode,
        "batches": 0,
        "scanned": 0,
        "kinds_corrected": 0,
        "parent_via_filled": 0,
        "rerooted": 0,
        "pass_complete": False,
    }
    try:
        while True:
            step = await repo.sweep_lineage_range(after_id=cursor, limit=batch)
            # Only a committed batch moves the cursor.
            cursor = step["next_after"]
            totals["batches"] += 1
            for key in ("scanned", "kinds_corrected", "parent_via_filled", "rerooted"):
                totals[key] += step[key]
            if cursor is None:
                totals["pass_complete"] = True
                break
            if mode == "tick" and monotonic() - started >= time_budget_s:
                break
    finally:
        # Also when a batch raised (a deadlock victim, a statement timeout):
        # the next tick resumes after the last batch that committed.
        await _save_cursor(redis, cursor)
    logger.info("telemetry.lineage_roots.swept", **totals)
    return {"status": "ok", **totals}
