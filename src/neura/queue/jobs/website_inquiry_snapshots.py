"""Deferred PostHog interaction-set pull for website inquiries (project 030).

One arq job, :func:`process_website_inquiry_snapshots`, scheduled on the
quarter-hour. For every ``website_inquiries`` row still
``processing_status='pending'`` and older than the settling delay
(default 30 minutes — session recordings and the tail of a visit's
events need time to land in PostHog), it pulls a bounded summary of
what that visitor did and writes it back to ``posthog_snapshot``.

Why arq cron and not the ``neura.crons`` harness or an AutomationKind:

* The ``neura.crons`` harness is built around per-tenant lease +
  checkpoint primitives; this sweep is org-global and pre-tenant.
* An ``AutomationKind`` is an LLM-driven, ``Brief``-returning recipe
  with a dollar cap. This is a plain HTTP fetch with no model in the
  loop — the same shape as
  :mod:`neura.queue.jobs.telemetry_rollups` and
  ``process_todo_suggestion_sweep``, which is the house pattern for
  deterministic periodic work.

Gating, in order:

1. Empty ``POSTHOG_PERSONAL_API_KEY`` ⇒ quiet no-op. Nothing is
   marked, so enabling the key later back-fills every waiting row
   instead of finding them all burnt to ``snapshot_skipped``.
2. No ``db_pool`` on the worker ctx ⇒ structured no-op.
3. Per row: no usable ``posthogDistinctId`` ⇒ ``snapshot_skipped``.
4. Per row: PostHog failure ⇒ classified, because ``snapshot_failed``
   is terminal and ``list_pending_for_snapshot`` only ever re-selects
   ``pending`` rows. Stamping a row terminal for a fault that had
   nothing to do with it means the only way back is hand-written SQL.

   =============================== =========================== ==========
   Failure                         Outcome                     Batch
   =============================== =========================== ==========
   ``PostHogRateLimitError``       left ``pending``            stop tick
   ``PostHogAuthError``            left ``pending``            stop tick
   ``PostHogError`` 5xx / status 0 left ``pending``            stop tick
   ``PostHogError`` other 4xx      ``snapshot_failed``         continue
   ``ValueError`` (bad token)      ``snapshot_failed``         continue
   =============================== =========================== ==========

   Only the last two are properties of the row itself; everything else
   is a property of PostHog or our config, and would hit every row in
   the batch identically.

**Trade-off: a retryable failure retries forever.** A permanently
unreachable PostHog leaves rows ``pending`` indefinitely, and each tick
re-reads them. That is bounded and cheap — one query plus at most
``DEFAULT_BATCH_LIMIT`` rows per tick, and the tick stops at the first
retryable error rather than grinding through the batch — and it is the
right direction to fail: a stuck ``pending`` row is recoverable by
fixing the outage, whereas a wrongly-terminal row is not recoverable at
all without hand SQL. If the backlog ever needs visibility, the
``processing_status`` index makes a "pending older than N hours" alert
a one-line query.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

import structlog

from neura.config import get_settings
from neura.integrations.posthog.client import (
    PostHogAuthError,
    PostHogClient,
    PostHogError,
    PostHogRateLimitError,
    is_safe_posthog_token,
)

logger = structlog.get_logger(__name__)

# Session recordings are not queryable the instant a visit ends, and the
# last few events of a visit land asynchronously. 30 minutes is long
# enough that a snapshot is complete and short enough that a lead is
# enriched before anyone opens it.
DEFAULT_SETTLE_MINUTES = 30

# Rows per tick. The quarter-hour cadence gives 96 sweeps a day; a
# marketing form does not produce more leads than this can drain, and
# the cap protects the team-shared PostHog rate limit during a backfill.
DEFAULT_BATCH_LIMIT = 25

# Bounds on one snapshot. The person history is a summary (what pages,
# when); the submitting session is kept in full because that is the
# part a salesperson actually reads.
MAX_PERSON_EVENTS = 300
MAX_SESSION_EVENTS = 500


def _build_client(settings: Any) -> PostHogClient:
    return PostHogClient(
        settings.POSTHOG_PERSONAL_API_KEY,
        project_id=settings.POSTHOG_PROJECT_ID,
        api_host=settings.POSTHOG_API_HOST,
    )


async def _snapshot_one(
    client: PostHogClient,
    *,
    distinct_id: str,
    session_id: str | None,
) -> dict[str, Any]:
    """Build one inquiry's snapshot payload."""
    person_events = await client.fetch_person_events(
        distinct_id,
        max_events=MAX_PERSON_EVENTS,
    )
    session_events: list[dict[str, Any]] = []
    has_recording = False
    if session_id is not None:
        session_events = await client.fetch_session_events(
            session_id,
            max_events=MAX_SESSION_EVENTS,
        )
        has_recording = await client.session_recording_exists(session_id)

    return {
        "schemaVersion": 1,
        "distinctId": distinct_id,
        "sessionId": session_id,
        "hasSessionRecording": has_recording,
        "personEventCount": len(person_events),
        "personEvents": person_events,
        "sessionEventCount": len(session_events),
        "sessionEvents": session_events,
    }


async def process_website_inquiry_snapshots(
    ctx: dict[str, Any],
    *,
    settle_minutes: int = DEFAULT_SETTLE_MINUTES,
    limit: int = DEFAULT_BATCH_LIMIT,
) -> dict[str, Any]:
    """Attach PostHog interaction sets to pending website inquiries.

    Returns a stats dict so one arq log line explains the tick.
    """
    settings = get_settings()
    if not settings.POSTHOG_PERSONAL_API_KEY:
        return {"status": "disabled", "reason": "posthog_key_missing"}

    db_pool = ctx.get("db_pool")
    if db_pool is None:
        logger.warning("website_inquiry.snapshot.db_pool_missing")
        return {"status": "unavailable", "reason": "db_pool_missing"}

    from neura.db.repositories.website_inquiry_repo import WebsiteInquiryRepository

    repo = WebsiteInquiryRepository(db_pool)
    pending = await repo.list_pending_for_snapshot(
        older_than=timedelta(minutes=settle_minutes),
        limit=limit,
    )
    if not pending:
        return {"status": "completed", "considered": 0, "done": 0, "skipped": 0, "failed": 0}

    done = 0
    skipped = 0
    failed = 0
    rate_limited = 0
    transient_error = 0
    auth_error = False

    client = _build_client(settings)
    try:
        for row in pending:
            inquiry_id = str(row["id"])
            context = row.get("context") or {}
            distinct_id = context.get("posthogDistinctId")
            session_id = context.get("posthogSessionId")

            if not is_safe_posthog_token(distinct_id):
                await repo.set_posthog_snapshot(
                    inquiry_id,
                    processing_status="snapshot_skipped",
                    snapshot_at=datetime.now(tz=UTC),
                )
                skipped += 1
                continue
            if not is_safe_posthog_token(session_id):
                # A missing/unsafe session id is not fatal — the person
                # history is still worth having.
                session_id = None

            try:
                snapshot = await _snapshot_one(
                    client,
                    distinct_id=distinct_id,
                    session_id=session_id,
                )
            except PostHogRateLimitError:
                # Retryable: leave the row pending so the next tick
                # picks it up instead of recording a permanent failure.
                rate_limited += 1
                logger.warning("website_inquiry.snapshot.rate_limited", inquiry_id=inquiry_id)
                break
            except PostHogAuthError:
                # Config fault, not a property of this row. Every row in
                # the batch would fail the same way, and stamping them
                # terminal would mean a rotated key silently destroys the
                # enrichment for every lead that arrived during the gap.
                # Stop the tick and leave everything pending: fixing the
                # key back-fills.
                auth_error = True
                logger.error("website_inquiry.snapshot.auth_failed", exc_info=True)
                break
            except PostHogError as exc:
                if exc.status_code == 0 or exc.status_code >= 500:
                    # Transport failure or a PostHog 5xx. The client
                    # retries transport errors but not 5xx, and neither
                    # says anything about this row, so treat both as
                    # retryable and stop the tick.
                    transient_error += 1
                    logger.warning(
                        "website_inquiry.snapshot.transient",
                        inquiry_id=inquiry_id,
                        status_code=exc.status_code,
                        exc_info=True,
                    )
                    break
                # A 4xx that is not auth: malformed query, unknown
                # project, deleted person. Retrying cannot help.
                failed += 1
                logger.warning(
                    "website_inquiry.snapshot.failed",
                    inquiry_id=inquiry_id,
                    status_code=exc.status_code,
                    exc_info=True,
                )
                await repo.set_posthog_snapshot(
                    inquiry_id,
                    processing_status="snapshot_failed",
                    snapshot_at=datetime.now(tz=UTC),
                )
                continue
            except ValueError:
                # Bad token shape that slipped past the pre-check —
                # a property of the row, so genuinely terminal.
                failed += 1
                logger.warning(
                    "website_inquiry.snapshot.failed",
                    inquiry_id=inquiry_id,
                    exc_info=True,
                )
                await repo.set_posthog_snapshot(
                    inquiry_id,
                    processing_status="snapshot_failed",
                    snapshot_at=datetime.now(tz=UTC),
                )
                continue

            await repo.set_posthog_snapshot(
                inquiry_id,
                processing_status="snapshot_done",
                snapshot=snapshot,
                snapshot_at=datetime.now(tz=UTC),
            )
            done += 1
    finally:
        await client.close()

    logger.info(
        "website_inquiry.snapshot.done",
        considered=len(pending),
        done=done,
        skipped=skipped,
        failed=failed,
        rate_limited=rate_limited,
        transient_error=transient_error,
        auth_error=auth_error,
    )
    return {
        "status": "completed",
        "considered": len(pending),
        "done": done,
        "skipped": skipped,
        "failed": failed,
        "rate_limited": rate_limited,
        "transient_error": transient_error,
        "auth_error": auth_error,
    }
