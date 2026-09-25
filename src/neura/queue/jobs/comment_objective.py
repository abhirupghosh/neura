"""Hourly arq job: could the prompt have prevented this review comment? (project 033 §6).

Runs :func:`neura.github.comment_objective_derivation.run` at minute :37,
clear of the productivity (:17), prompt-quality (:27) and session-PR linkage
(:47) ticks.

Gated three ways, each a no-op status rather than an error:

* ``TELEMETRY_ROLLUPS_ENABLED`` (same opt-in as every telemetry rollup;
  ``force=True`` bypasses it),
* a jev client (``JEV_ENABLED`` + ``AI_GATEWAY_API_KEY``),
* both pools: ``ctx['db_pool']`` (main DB: comments, results) and the
  telemetry pool (sessions, prompts).

Commit trailers and line blame come from the GitHub App installation that owns
each repo (:func:`neura.github.pr_commit_source.from_app_installations`; the
worker registers the installation getters); without one the stored commit list
is used.

Each tick evaluates at most ``max_comments`` pending comments, bounding jev
spend; failures land in ``github_pr_comment_objective_queue`` and are retried
with backoff by later ticks.
"""

from __future__ import annotations

from typing import Any

import structlog

from neura.config import get_settings
from neura.github.comment_objective_derivation import DEFAULT_MAX_COMMENTS, MainStore, run
from neura.github.pr_commit_source import from_app_installations
from neura.queue.jobs.telemetry_rollups import _resolve_telemetry_pool, _rollups_enabled
from neura.telemetry.jev import client_from_settings
from neura.telemetry.originating_sessions import AsyncpgTelemetryReader

logger = structlog.get_logger(__name__)


async def process_comment_objective(
    ctx: dict[str, Any],
    *,
    max_comments: int = DEFAULT_MAX_COMMENTS,
    force: bool = False,
) -> dict[str, Any]:
    if not force and not _rollups_enabled():
        return {"status": "disabled"}
    main_pool = getattr(ctx.get("db_pool"), "pool", None)
    if main_pool is None:
        return {"status": "unavailable", "reason": "db_pool_missing"}
    telemetry = await _resolve_telemetry_pool(ctx)
    if telemetry is None:
        return {"status": "unavailable", "reason": "telemetry_pool_missing"}
    shared = ctx.get("jev_client")
    jev = shared or client_from_settings(get_settings())
    if jev is None:
        return {"status": "disabled", "reason": "jev_unavailable"}
    source = from_app_installations()
    try:
        async with main_pool.acquire() as main_conn, telemetry.pool.acquire() as tconn:
            return await run(
                MainStore(main_conn),
                AsyncpgTelemetryReader(tconn),
                jev,
                max_comments=max_comments,
                commit_source=source,
            )
    except Exception:
        logger.warning("comment_objective.run_failed", exc_info=True)
        raise
    finally:
        await source.aclose()
        if shared is None:
            await jev.aclose()
