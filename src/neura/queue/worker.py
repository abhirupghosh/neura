"""arq worker configuration and job definitions.

Run the worker with:
    arq neura.queue.worker.WorkerSettings
"""

from __future__ import annotations

import logging
from typing import Any

from arq.connections import RedisSettings
from arq.cron import cron

from neura.browser.executor import execute_browser_test
from neura.config import get_settings
from neura.db.tenant_context import DEFAULT_TENANT_ID
from neura.events.normalized import NormalizedEvent
from neura.ingest.event_processor import EventProcessor
from neura.ingest.source_refresh_processor import SourceRefreshRequestProcessor
from neura.queue.jobs.coding_session import process_coding_session
from neura.queue.jobs.telemetry_rollups import (
    process_parallelism_rollup,
    process_transitions_rollup,
)
from neura.redis_keys import _prefix
from neura.router.router import EventRouter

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
    """Process bounded manual source-refresh requests.

    This is intentionally separate from :func:`process_ingest_events` because
    manual refresh requests are control-plane envelopes, not source events ready
    for enrichment.
    """
    settings = get_settings()
    if not (settings.AUTOMATIONS_ENABLED and settings.NEURA_SLACK_SOURCE_REFRESH_ENABLED):
        return {"status": "disabled", "reason": "source_refresh_disabled"}

    repo = ctx.get("ingest_event_repo")
    if repo is None:
        db_pool = ctx.get("db_pool")
        if db_pool is not None:
            from neura.ingest.repository import IngestEventRepository

            repo = IngestEventRepository(db_pool)
            ctx["ingest_event_repo"] = repo
    if repo is None:
        return {"status": "unavailable", "reason": "ingest_event_repo_missing"}

    source_refresh_repos = _get_source_refresh_repos(ctx)
    if source_refresh_repos is None:
        return {"status": "unavailable", "reason": "source_refresh_repos_missing"}

    processor = SourceRefreshRequestProcessor(
        repo,
        tenant_id=tenant_id,
        batch_size=batch_size,
        max_retries=max_retries,
        github_pr_repo=source_refresh_repos["github_pr_repo"],
        github_comment_repo=source_refresh_repos["github_pr_comment_repo"],
        project_integration_repo=source_refresh_repos["project_integration_repo"],
        linear_issue_repo=source_refresh_repos.get("linear_issue_repo"),
        linear_state_repo=source_refresh_repos.get("linear_workflow_state_repo"),
        linear_team_repo=source_refresh_repos.get("linear_team_repo"),
        slack_client=_get_source_refresh_slack_client(ctx, settings),
    )
    result = await processor.process_once()
    return {
        "status": "processed",
        "leased": result.leased,
        "processed": result.processed,
        "failed": result.failed,
        "synced_repos": result.synced_repos,
        "synced_prs": result.synced_prs,
        "synced_comments": result.synced_comments,
        "synced_issues": result.synced_issues,
        "synced_pages": result.synced_pages,
        "synced_conversations": result.synced_conversations,
        "synced_calendar_events": result.synced_calendar_events,
        "synced_meetings": result.synced_meetings,
    }


def _get_source_refresh_slack_client(ctx: dict[str, Any], settings: Any) -> Any | None:
    slack_client = ctx.get("slack_client")
    if slack_client is not None:
        return slack_client
    bot_token = str(getattr(settings, "SLACK_BOT_TOKEN", "") or "").strip()
    if not bot_token:
        return None

    from neura.slack.client import SlackClient

    slack_client = SlackClient(token=bot_token)
    ctx["slack_client"] = slack_client
    return slack_client


def _get_source_refresh_repos(ctx: dict[str, Any]) -> dict[str, Any] | None:
    repos = {
        "github_pr_repo": ctx.get("github_pr_repo"),
        "github_pr_comment_repo": ctx.get("github_pr_comment_repo"),
        "project_integration_repo": ctx.get("project_integration_repo"),
        "linear_issue_repo": ctx.get("linear_issue_repo"),
        "linear_workflow_state_repo": ctx.get("linear_workflow_state_repo"),
        "linear_team_repo": ctx.get("linear_team_repo"),
    }
    required = ("github_pr_repo", "github_pr_comment_repo", "project_integration_repo")
    if all(repos[key] for key in required):
        if all(repos[key] for key in ("linear_issue_repo", "linear_workflow_state_repo")):
            return repos
        if ctx.get("db_pool") is None:
            return repos
    if all(repos.values()):
        return repos
    db_pool = ctx.get("db_pool")
    if db_pool is None:
        return None

    from neura.db.repositories.github_pr_comment_repo import GitHubPRCommentRepository
    from neura.db.repositories.github_pr_repo import GitHubPRRepository
    from neura.db.repositories.linear_issue_repo import LinearIssueRepository
    from neura.db.repositories.linear_team_repo import LinearTeamRepository
    from neura.db.repositories.linear_workflow_state_repo import LinearWorkflowStateRepository
    from neura.db.repositories.project_integration_repo import ProjectIntegrationRepository

    if repos["github_pr_repo"] is None:
        repos["github_pr_repo"] = GitHubPRRepository(db_pool)
        ctx["github_pr_repo"] = repos["github_pr_repo"]
    if repos["github_pr_comment_repo"] is None:
        repos["github_pr_comment_repo"] = GitHubPRCommentRepository(db_pool)
        ctx["github_pr_comment_repo"] = repos["github_pr_comment_repo"]
    if repos["project_integration_repo"] is None:
        repos["project_integration_repo"] = ProjectIntegrationRepository(db_pool)
        ctx["project_integration_repo"] = repos["project_integration_repo"]
    if repos["linear_issue_repo"] is None:
        repos["linear_issue_repo"] = LinearIssueRepository(db_pool)
        ctx["linear_issue_repo"] = repos["linear_issue_repo"]
    if repos["linear_workflow_state_repo"] is None:
        repos["linear_workflow_state_repo"] = LinearWorkflowStateRepository(db_pool)
        ctx["linear_workflow_state_repo"] = repos["linear_workflow_state_repo"]
    if repos["linear_team_repo"] is None:
        repos["linear_team_repo"] = LinearTeamRepository(db_pool)
        ctx["linear_team_repo"] = repos["linear_team_repo"]
    return repos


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
            from neura.db.repositories.browser_test_credentials import (
                BrowserTestCredentialRepository,
            )
            from neura.db.repositories.browser_test_runs import BrowserTestRunRepository
            from neura.db.repositories.github_app_config_repo import GitHubAppConfigRepo
            from neura.db.repositories.github_app_installations_repo import (
                GitHubAppInstallationsRepo,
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
            ctx["browser_test_run_repo"] = BrowserTestRunRepository(db_pool)
            ctx["browser_test_credential_repo"] = BrowserTestCredentialRepository(db_pool)
            ctx["ingest_event_repo"] = IngestEventRepository(db_pool)
            github_app_config_repo = GitHubAppConfigRepo(db_pool)
            github_app_installations_repo = GitHubAppInstallationsRepo(db_pool)
            ctx["github_app_config_repo"] = github_app_config_repo
            ctx["github_app_installations_repo"] = github_app_installations_repo

            from neura.github.app_auth import (
                set_config_repo_getter,
                set_installations_repo_getter,
            )

            set_config_repo_getter(lambda: github_app_config_repo)
            set_installations_repo_getter(lambda: github_app_installations_repo)
            logger.info("Worker DB repos initialised")
        except Exception:
            logger.warning("Worker DB repos unavailable", exc_info=True)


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


class WorkerSettings:
    """arq worker configuration.

    Start with: ``arq neura.queue.worker.WorkerSettings``
    """

    functions = [
        process_webhook_event,
        process_ingest_events,
        process_source_refresh_requests,
        execute_browser_test,
        process_automation_run,
        process_coding_session,
        process_todo_suggestion_sweep,
        process_parallelism_rollup,
        process_transitions_rollup,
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
        cron(
            process_source_refresh_requests,
            minute={0, 5, 10, 15, 20, 25, 30, 35, 40, 45, 50, 55},
            run_at_startup=False,
            keep_result=300,
        ),
    ]
    queue_name = _get_queue_name()
    redis_settings = _LazyRedisSettings()
    max_jobs = 10
    job_timeout = 900  # 15 minutes — must exceed max allowed test timeout (600s)
    max_tries = MAX_RETRIES
    on_startup = _on_startup
    on_shutdown = _on_shutdown
