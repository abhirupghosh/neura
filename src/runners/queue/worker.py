"""arq worker configuration and job definitions.

Run the worker with:
    arq runners.queue.worker.WorkerSettings
"""

from __future__ import annotations

import logging
from typing import Any

from arq.connections import RedisSettings

from runners.config import get_settings
from runners.server.adapters.github import NormalizedEvent

logger = logging.getLogger(__name__)

# Maximum number of retry attempts for failed jobs
MAX_RETRIES = 3


async def process_webhook_event(ctx: dict[str, Any], *, _event: dict[str, Any]) -> dict[str, Any]:
    """Process a webhook event dispatched via the queue.

    This is a placeholder that logs the event; downstream processing
    (flow routing, agent dispatch, etc.) will be wired in later.
    """
    event = NormalizedEvent(**_event)
    job_id = ctx.get("job_id", "unknown")
    retry_count = ctx.get("job_try", 1) - 1

    logger.info(
        "Processing event job_id=%s retry=%d type=%s repo=%s pr=%s",
        job_id,
        retry_count,
        event.event_type,
        event.repo,
        event.pr_number,
    )

    # Placeholder: actual work will be added by later tasks
    return {"status": "processed", "event_type": event.event_type, "pr": event.pr_number}


def _redis_settings() -> RedisSettings:
    """Build arq RedisSettings from the application REDIS_URL."""
    return RedisSettings.from_dsn(get_settings().REDIS_URL)


class WorkerSettings:
    """arq worker configuration.

    Start with: ``arq runners.queue.worker.WorkerSettings``
    """

    functions = [process_webhook_event]
    redis_settings = _redis_settings()
    max_jobs = 10
    job_timeout = 300  # 5 minutes
    max_tries = MAX_RETRIES
