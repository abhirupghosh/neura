"""arq worker configuration and job definitions.

Run the worker with:
    arq runners.queue.worker.WorkerSettings
"""

from __future__ import annotations

import logging
from typing import Any

from arq.connections import RedisSettings

from runners.config import get_settings
from runners.flows.base import NormalizedEvent as FlowEvent
from runners.router.router import EventRouter
from runners.server.adapters.github import NormalizedEvent

logger = logging.getLogger(__name__)

# Maximum number of retry attempts for failed jobs
MAX_RETRIES = 3


def _to_flow_event(event: NormalizedEvent) -> FlowEvent:
    """Convert a GitHub adapter NormalizedEvent to a flow NormalizedEvent."""
    parts = event.repo.split("/", 1) if event.repo else ["", ""]
    owner = parts[0]
    name = parts[1] if len(parts) > 1 else ""
    return FlowEvent(
        source=event.source,
        event_type=event.event_type,
        action=event.action,
        repo_owner=owner,
        repo_name=name,
        payload=event.raw_payload,
    )


async def process_webhook_event(ctx: dict[str, Any], *, _event: dict[str, Any]) -> dict[str, Any]:
    """Process a webhook event dispatched via the queue.

    Parses the event, routes it to a matching flow, and executes it.
    Falls back to a no-op if no router is configured in the worker context.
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

    # Try to route and execute via the flow system
    router: EventRouter | None = ctx.get("router")
    if router:
        flow_event = _to_flow_event(event)
        flow_def = router.route(flow_event)
        if flow_def:
            flow_context = ctx.get("flow_context", {})
            result = await flow_def.execute(flow_event, flow_context)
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


class WorkerSettings:
    """arq worker configuration.

    Start with: ``arq runners.queue.worker.WorkerSettings``
    """

    functions = [process_webhook_event]
    redis_settings = _LazyRedisSettings()
    max_jobs = 10
    job_timeout = 300  # 5 minutes
    max_tries = MAX_RETRIES
