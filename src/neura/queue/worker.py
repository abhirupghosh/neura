"""arq worker configuration and job definitions.

Run the worker with:
    arq neura.queue.worker.WorkerSettings
"""

from __future__ import annotations

import logging
from typing import Any

from arq.connections import RedisSettings

from neura.browser.executor import execute_browser_test
from neura.config import get_settings
from neura.events.normalized import NormalizedEvent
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


class _LazyRedisSettings:
    """Descriptor that defers Redis settings resolution until first access."""

    def __get__(self, obj: Any, objtype: type | None = None) -> RedisSettings:
        return RedisSettings.from_dsn(get_settings().REDIS_URL)


async def _on_startup(ctx: dict[str, Any]) -> None:
    """Wire DB repos into worker context when MySQL is configured."""
    settings = get_settings()
    if settings.MYSQL_PASSWORD:
        try:
            from neura.db.connection import DatabasePool
            from neura.db.repositories.browser_test_credentials import (
                BrowserTestCredentialRepository,
            )
            from neura.db.repositories.browser_test_runs import BrowserTestRunRepository

            db_pool = DatabasePool(
                host=settings.MYSQL_HOST,
                port=settings.MYSQL_PORT,
                user=settings.MYSQL_USER,
                password=settings.MYSQL_PASSWORD,
                db=settings.MYSQL_DATABASE,
            )
            await db_pool.connect()
            ctx["db_pool"] = db_pool
            ctx["browser_test_run_repo"] = BrowserTestRunRepository(db_pool)
            ctx["browser_test_credential_repo"] = BrowserTestCredentialRepository(db_pool)
            logger.info("Worker DB repos initialised")
        except Exception:
            logger.warning("Worker DB repos unavailable", exc_info=True)


async def _on_shutdown(ctx: dict[str, Any]) -> None:
    """Close DB pool on worker shutdown."""
    db_pool = ctx.get("db_pool")
    if db_pool:
        await db_pool.disconnect()


class _LazyQueueName:
    """Descriptor that defers queue name resolution until first access."""

    def __get__(self, obj, objtype=None) -> str:
        return _prefix("arq:queue")


class WorkerSettings:
    """arq worker configuration.

    Start with: ``arq neura.queue.worker.WorkerSettings``
    """

    functions = [process_webhook_event, execute_browser_test]
    queue_name = _LazyQueueName()
    redis_settings = _LazyRedisSettings()
    max_jobs = 10
    job_timeout = 900  # 15 minutes — must exceed max allowed test timeout (600s)
    max_tries = MAX_RETRIES
    on_startup = _on_startup
    on_shutdown = _on_shutdown
