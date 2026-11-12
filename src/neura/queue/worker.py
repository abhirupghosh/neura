"""arq worker configuration and job definitions.

Run the worker with:
    arq neura.queue.worker.WorkerSettings
"""

from __future__ import annotations

import logging
from typing import Any

from arq.connections import RedisSettings
from arq.cron import cron
from arq.worker import func

from neura.config import get_settings
from neura.db.tenant_context import DEFAULT_TENANT_ID
from neura.events.normalized import NormalizedEvent
from neura.ingest.event_processor import EventProcessor
from neura.queue.jobs.comment_objective import process_comment_objective
from neura.queue.jobs.evidence_transcode import process_evidence_transcode
from neura.queue.jobs.gitnexus_nightly import run_gitnexus_nightly
from neura.queue.jobs.ingest_events_retention import process_ingest_events_retention
from neura.queue.jobs.lineage_roots import process_lineage_roots
from neura.queue.jobs.native_session_cleanup import (
    process_native_session_orphan_sweep,
    process_native_session_upload_cleanup,
)
from neura.queue.jobs.native_session_finalize import (
    FINALIZE_JOB_TIMEOUT_SEC,
    process_native_session_finalize,
)
from neura.queue.jobs.productivity_rollup import (
    PRODUCTIVITY_JOB_TIMEOUT_SEC,
    process_productivity_rollup,
)
from neura.queue.jobs.prompt_quality import process_prompt_quality
from neura.queue.jobs.repo_inference import process_repo_inference
from neura.queue.jobs.session_digests import process_session_digests
from neura.queue.jobs.session_pr_linkage import process_session_pr_linkage
from neura.queue.jobs.session_text import process_session_text
from neura.queue.jobs.telemetry_rollups import (
    process_parallelism_rollup,
    process_transitions_rollup,
)
from neura.queue.jobs.website_inquiry_snapshots import process_website_inquiry_snapshots
from neura.redis_keys import _prefix
from neura.router.router import EventRouter
from neura.workbench.github_evidence_comment import (
    process_evidence_github_comment,
    sweep_failed_github_comments,
)

logger = logging.getLogger(__name__)

# Maximum number of retry attempts for failed jobs
MAX_RETRIES = 3


async def process_webhook_event(ctx: dict[str, Any], *, _event: dict[str, Any]) -> dict[str, Any]:
    """Process a webhook event dispatched via the queue.

    Parses the event, routes it to a matching flow, and executes it.
    Falls back to a no-op if no router is configured in the worker context.
    """
    event = NormalizedEvent(**_event)
    job_id = ctx.get("job_id", "unknown")
    retry_count = ctx.get("job_try", 1) - 1

    repo_full = f"{event.repo_owner}/{event.repo_name}"
    logger.info(
        "Processing event job_id=%s retry=%d type=%s repo=%s pr=%s",
        job_id,
        retry_count,
        event.event_type,
        repo_full,
        event.pr_number,
    )

    # Try to route and execute via the flow system
    router: EventRouter | None = ctx.get("router")
    if router:
        flow_def = router.route(event)
        if flow_def:
            flow_context = ctx.get("flow_context", {})
            result = await flow_def.execute(event, flow_context)
            return {
                "status": "completed" if result.success else "failed",
                "event_type": event.event_type,
                "pr": event.pr_number,
                "flow": flow_def.name,
                "error": result.error,
            }
        return {
            "status": "no_matching_flow",
            "event_type": event.event_type,
            "pr": event.pr_number,
        }

    # No router configured — placeholder behavior
    return {"status": "processed", "event_type": event.event_type, "pr": event.pr_number}


async def process_automation_run(ctx: dict[str, Any], *, run_id: str) -> dict[str, Any]:
    """Execute one ``automation_runs`` row via :class:`AutomationRunner`.

    Pre-conditions: ``ctx`` carries a ``db_pool``. When the pool isn't
    wired (legacy non-DB worker invocations) the job is a structured
    no-op so an accidental enqueue doesn't crash the worker.
    """
    settings = get_settings()
    if not settings.AUTOMATIONS_ENABLED:  # pragma: no cover - feature flag
        return {"status": "disabled", "run_id": run_id}

    db_pool = ctx.get("db_pool")
    if db_pool is None:
        logger.warning("automations.worker.db_pool_missing run_id=%s", run_id)
        return {"status": "unavailable", "reason": "db_pool_missing"}

    # Lazy imports — keep the worker module import cheap when the
    # automations subsystem isn't in play.
    from neura.automations.runner import AutomationRunner
    from neura.db.repositories.automation_repo import AutomationRepository
    from neura.db.repositories.automation_run_repo import AutomationRunRepository
    from neura.db.repositories.conversation_repo import ConversationRepository

    runner = AutomationRunner(
        automation_repo=AutomationRepository(db_pool),
        run_repo=AutomationRunRepository(db_pool),
        conversation_repo=ConversationRepository(db_pool),
        redis=ctx.get("redis"),
    )
    outcome = await runner.execute(run_id)
    return {
        "status": outcome.status,
        "run_id": run_id,
        "cost_usd": float(outcome.cost_usd),
        "tokens_in": outcome.tokens_in,
        "tokens_out": outcome.tokens_out,
        "error": outcome.error,
    }


async def process_todo_suggestion_sweep(
    ctx: dict[str, Any],
    *,
    older_than_days: int = 7,
    limit: int = 500,
) -> dict[str, Any]:
    """Auto-dismiss ``suggested`` to-dos with no response past the TTL.

    Project 016 §Capture flow step 6: a ``suggested`` to-do that gets no
    confirm / edit / dismiss within ``older_than_days`` (default 7) is
    auto-dismissed as ``todo_events(dismissed, actor='system')``. This is the
    sweep the existing worker/cron path invokes — it builds NO new scheduler;
    Railway-cron (or the automations tick) enqueues this job on whatever cadence
    is configured, and :meth:`TodoRepository.sweep_stale_suggestions` does the
    owner-agnostic scan + per-row atomic dismiss.

    A missing ``db_pool`` (legacy non-DB worker) is a structured no-op.
    """
    from datetime import timedelta

    db_pool = ctx.get("db_pool")
    if db_pool is None:
        logger.warning("todo.sweep.db_pool_missing")
        return {"status": "unavailable", "reason": "db_pool_missing"}

    from neura.db.repositories.todo_repo import TodoRepository

    repo = TodoRepository(db_pool)
    dismissed = await repo.sweep_stale_suggestions(
        older_than=timedelta(days=older_than_days),
        limit=limit,
    )
    logger.info("todo.sweep.done dismissed=%d", len(dismissed))
    return {"status": "swept", "dismissed": len(dismissed)}


async def process_ingest_events(
    ctx: dict[str, Any],
    *,
    tenant_id: str = DEFAULT_TENANT_ID,
    batch_size: int = 10,
) -> dict[str, Any]:
    """Lease normalized ingest rows and enqueue enrichment jobs."""
    repo = ctx.get("ingest_event_repo")
    if repo is None:
        db_pool = ctx.get("db_pool")
        if db_pool is not None:
            from neura.ingest.repository import IngestEventRepository

            repo = IngestEventRepository(db_pool)
            ctx["ingest_event_repo"] = repo
    if repo is None:
        return {"status": "unavailable", "reason": "ingest_event_repo_missing"}

    processor = EventProcessor(repo, tenant_id=tenant_id, batch_size=batch_size)
    result = await processor.process_once()
    return {
        "status": "processed",
        "leased": result.leased,
        "processed": result.processed,
        "failed": result.failed,
    }


async def process_source_refresh_requests(
    ctx: dict[str, Any],
    *,
    tenant_id: str = DEFAULT_TENANT_ID,
    batch_size: int = 5,
    max_retries: int = 3,
) -> dict[str, Any]:
    """Org-brain source-refresh processor removed."""
    return {"status": "disabled", "reason": "source_refresh_removed"}


class _LazyRedisSettings:
    """Descriptor that defers Redis settings resolution until first access."""

    def __get__(self, obj: Any, objtype: type | None = None) -> RedisSettings:
        return RedisSettings.from_dsn(get_settings().REDIS_URL)


async def _on_startup(ctx: dict[str, Any]) -> None:
    """Wire DB repos into worker context when Postgres is configured."""
    settings = get_settings()
    db_configured = _is_database_configured(settings)
    if db_configured:
        try:
            from neura.db.connection import DatabasePool
            from neura.db.repositories.github_app_config_repo import GitHubAppConfigRepo
            from neura.db.repositories.github_app_installations_repo import (
                GitHubAppInstallationsRepo,
            )
            from neura.db.repositories.gitnexus_snapshot_repo import (
                GitnexusSnapshotRepository,
            )
            from neura.ingest.repository import IngestEventRepository

            db_pool = DatabasePool(
                host=settings.POSTGRES_HOST,
                port=settings.POSTGRES_PORT,
                user=settings.POSTGRES_USER,
                password=settings.POSTGRES_PASSWORD,
                db=settings.POSTGRES_DATABASE,
                dialect="postgres",
                ssl=settings.postgres_ssl_mode,
            )
            await db_pool.connect()
            ctx["db_pool"] = db_pool
            ctx["ingest_event_repo"] = IngestEventRepository(db_pool)
            github_app_config_repo = GitHubAppConfigRepo(db_pool)
            github_app_installations_repo = GitHubAppInstallationsRepo(db_pool)
            ctx["github_app_config_repo"] = github_app_config_repo
            ctx["github_app_installations_repo"] = github_app_installations_repo
            ctx["gitnexus_snapshot_repo"] = GitnexusSnapshotRepository(db_pool)

            from neura.github.app_auth import (
                set_config_repo_getter,
                set_installations_repo_getter,
            )

            set_config_repo_getter(lambda: github_app_config_repo)
            set_installations_repo_getter(lambda: github_app_installations_repo)
            logger.info("Worker DB repos initialised")
        except Exception:
            logger.warning("Worker DB repos unavailable", exc_info=True)
    _report_native_session_readiness(settings, ctx)


def _report_native_session_readiness(settings: Any, ctx: dict[str, Any]) -> None:
    """The worker does not run the API bootstrap: finalize and cleanup jobs read the
    key and R2 settings from this process's own environment via get_settings(). Check
    them here, once, so a key missing from the worker service is an error event and a
    /health component at startup, not a surprise inside the first finalize job.
    Never raises: a worker must not crash-loop on this.
    """
    try:
        from neura.sessions.readiness import report_native_session_readiness

        report_native_session_readiness(
            settings, process="worker", database_ready=ctx.get("db_pool") is not None
        )
    except Exception:
        logger.warning("native_session.readiness.unavailable", exc_info=True)


async def _on_shutdown(ctx: dict[str, Any]) -> None:
    """Close DB pool on worker shutdown."""
    db_pool = ctx.get("db_pool")
    if db_pool:
        await db_pool.disconnect()


def _get_queue_name() -> str:
    """Resolve the prefixed arq queue name at import time."""
    return _prefix("arq:queue")


def _is_database_configured(settings: Any) -> bool:
    """Return whether settings carry enough DB config to attempt pool wiring."""
    default_local = settings.POSTGRES_HOST in ("localhost", "127.0.0.1", "::1")
    return bool(
        settings.DATABASE_URL
        or settings.POSTGRES_PASSWORD
        or (settings.POSTGRES_HOST and settings.POSTGRES_DATABASE and not default_local)
        or settings.POSTGRES_DATABASE != "neura"
    )


async def process_gitnexus_nightly(ctx: dict[str, Any]) -> dict[str, Any]:
    """Nightly GitNexus analyze for GitHub App repos.

    No-ops unless ``GITNEXUS_NIGHTLY_ENABLED``. Clone, analyze, and upsert
    snapshots when the flag is on; LadybugDB lives under ``GITNEXUS_INDEX_ROOT``.
    """
    return await run_gitnexus_nightly(ctx)


class WorkerSettings:
    """arq worker configuration.

    Start with: ``arq neura.queue.worker.WorkerSettings``
    """

    functions = [
        process_webhook_event,
        process_ingest_events,
        process_source_refresh_requests,
        process_automation_run,
        process_todo_suggestion_sweep,
        process_parallelism_rollup,
        process_transitions_rollup,
        # Enqueued by POST /api/productivity/refresh. A full backfill runs for
        # hours: the default 900 s job_timeout would cancel it and the default
        # retries would restart it in a loop. One try, a long timeout; the
        # backfill resumes from its saved cursor if it is still cut short.
        func(
            process_productivity_rollup,
            timeout=PRODUCTIVITY_JOB_TIMEOUT_SEC,
            max_tries=1,
        ),
        process_session_pr_linkage,
        process_prompt_quality,
        process_session_text,
        process_lineage_roots,
        process_session_digests,
        process_repo_inference,
        process_comment_objective,
        process_website_inquiry_snapshots,
        process_evidence_transcode,
        process_evidence_github_comment,
        sweep_failed_github_comments,
        # Also a daily cron below; registered so an operator can enqueue a run.
        func(process_ingest_events_retention, timeout=3600, max_tries=1),
        process_gitnexus_nightly,
        process_native_session_upload_cleanup,
        process_native_session_orphan_sweep,
        # Enqueued by POST .../v2/uploads/<id>/finalize. One try: outcomes are
        # recorded on the upload row and the owner's next request re-claims.
        func(
            process_native_session_finalize,
            timeout=FINALIZE_JOB_TIMEOUT_SEC,
            max_tries=1,
        ),
    ]
    # Nightly telemetry rollups (NEURA-651). Two arq cron entries fire on
    # UTC daily schedules — 04:00 for parallelism, 04:30 for
    # transitions. Each job no-ops when ``TELEMETRY_ROLLUPS_ENABLED``
    # is unset / falsy, so a multi-instance deploy doesn't fan out N
    # rollups per tick; the operator opts a single instance in.
    cron_jobs = [
        cron(
            process_parallelism_rollup,
            hour={4},
            minute={0},
            run_at_startup=False,
            keep_result=300,
        ),
        cron(
            process_transitions_rollup,
            hour={4},
            minute={30},
            run_at_startup=False,
            keep_result=300,
        ),
        # Productivity dashboard facts (project 032): hourly incremental
        # re-derivation, same TELEMETRY_ROLLUPS_ENABLED gate as above.
        cron(
            process_productivity_rollup,
            minute={17},
            run_at_startup=False,
            keep_result=300,
            timeout=1800,
            max_tries=1,
        ),
        # Session -> PR / branch linkage (project 033 §1): hourly, offset
        # from the productivity tick so the two never contend.
        cron(
            process_session_pr_linkage,
            minute={47},
            run_at_startup=False,
            keep_result=300,
            timeout=1800,
            max_tries=1,
        ),
        # Prompt features + session failure modes (project 033 §2-3): hourly
        # at :27, after the productivity tick whose question facts it reads.
        cron(
            process_prompt_quality,
            minute={27},
            run_at_startup=False,
            keep_result=300,
            timeout=1800,
            max_tries=1,
        ),
        # L1 session text (redacted natural-language units, telemetry
        # migration 024): hourly at :57, same gate as above.
        cron(
            process_session_text,
            minute={57},
            run_at_startup=False,
            keep_result=300,
            timeout=1800,
            max_tries=1,
        ),
        # Session lineage (telemetry migration 031): hourly at :52, a full
        # id-ranged pass repairing what ingest's own refresh could not. Not
        # behind TELEMETRY_ROLLUPS_ENABLED: the transcript lists depend on it.
        # Also at worker start, so the post-deploy backfill (a whole pass
        # while any session has no root) runs right after a deploy instead
        # of at the next :52.
        cron(
            process_lineage_roots,
            minute={52},
            run_at_startup=True,
            keep_result=300,
            timeout=1800,
            max_tries=1,
        ),
        # Session-family digests (telemetry migration 025): hourly at :07,
        # after the :57 L1 projection; also no-ops unless
        # TELEMETRY_DIGESTS_ENABLED (it spends model tokens).
        cron(
            process_session_digests,
            minute={7},
            run_at_startup=False,
            keep_result=300,
            timeout=1800,
            max_tries=1,
        ),
        # jev repository attribution (telemetry migration 028): hourly at :12,
        # after the :57 L1 projection and the :07 digests; also no-ops unless
        # TELEMETRY_REPO_INFERENCE_ENABLED (it spends jev tokens).
        cron(
            process_repo_inference,
            minute={12},
            run_at_startup=False,
            keep_result=300,
            timeout=1800,
            max_tries=1,
        ),
        # Review comment vs originating prompts, scored by jev (project 033
        # §6): hourly at :37; also no-ops without a jev client.
        cron(
            process_comment_objective,
            minute={37},
            run_at_startup=False,
            keep_result=300,
            timeout=1800,
            max_tries=1,
        ),
        cron(
            process_source_refresh_requests,
            minute={0, 5, 10, 15, 20, 25, 30, 35, 40, 45, 50, 55},
            run_at_startup=False,
            keep_result=300,
        ),
        # Website-inquiry PostHog snapshots (project 030). Quarter-hour
        # cadence; the job itself only touches rows older than the
        # 30-minute settling delay, and no-ops entirely when
        # POSTHOG_PERSONAL_API_KEY is empty.
        cron(
            process_website_inquiry_snapshots,
            minute={0, 15, 30, 45},
            run_at_startup=False,
            keep_result=300,
        ),
        # Retry sticky-comment rows that only have last_error after a
        # Redis/enqueue blip (attach still returned success).
        cron(
            sweep_failed_github_comments,
            minute={0, 5, 10, 15, 20, 25, 30, 35, 40, 45, 50, 55},
            run_at_startup=False,
            keep_result=300,
        ),
        # Native-session object reclamation (project 034): abandoned/failed uploads
        # hourly at :22; aged orphans under employee-sessions/ daily at 03:52. Both
        # are SKIP LOCKED / idempotent, gated by SESSION_OBJECT_CLEANUP_ENABLED.
        cron(
            process_native_session_upload_cleanup,
            minute={22},
            run_at_startup=False,
            keep_result=300,
            timeout=1800,
            max_tries=1,
        ),
        cron(
            process_native_session_orphan_sweep,
            hour={3},
            minute={52},
            run_at_startup=False,
            keep_result=300,
            timeout=1800,
            max_tries=1,
        ),
        # ingest_events retention: daily at 05:30 UTC (low webhook traffic),
        # after the 05:00 GitNexus tick. Batched deletes with a per-run cap;
        # gated by INGEST_EVENTS_RETENTION_ENABLED.
        cron(
            process_ingest_events_retention,
            hour={5},
            minute={30},
            run_at_startup=False,
            keep_result=300,
            timeout=3600,
            max_tries=1,
        ),
        cron(
            process_gitnexus_nightly,
            hour={5},
            minute={0},
            run_at_startup=False,
            keep_result=300,
            timeout=7200,
            max_tries=1,
        ),
    ]
    queue_name = _get_queue_name()
    redis_settings = _LazyRedisSettings()
    max_jobs = 10
    job_timeout = 900  # 15 minutes — must exceed max allowed test timeout (600s)
    max_tries = MAX_RETRIES
    on_startup = _on_startup
    on_shutdown = _on_shutdown
