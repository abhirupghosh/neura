"""Webhook router for the FastAPI application."""

from __future__ import annotations

import logging

from fastapi import APIRouter, BackgroundTasks, Header, Request

from neura.events.normalized import NormalizedEvent
from neura.server.adapters.github import parse_github_event
from neura.server.adapters.linear import parse_linear_webhook
from neura.server.webhook_fanout import fanout_webhook

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/webhook", tags=["webhooks"])


@router.post("/github")
async def github_webhook(
    request: Request,
    background_tasks: BackgroundTasks,
    x_github_event: str = Header(default="unknown"),
    x_github_delivery: str | None = Header(default=None),
) -> dict:
    """Receive a GitHub webhook delivery.

    Returns 200 immediately. Downstream processing (via job queue) is
    handled asynchronously in a later phase. Fan-out to agent slots
    runs as a background task after the response is sent.
    """
    body = await request.body()
    payload: dict = await request.json()

    headers = {
        "x-github-event": x_github_event,
        "x-github-delivery": x_github_delivery or "",
    }

    event: NormalizedEvent = parse_github_event(headers, payload)

    logger.info(
        "Received GitHub event: type=%s action=%s repo=%s/%s pr=%s sender=%s",
        event.event_type,
        event.action,
        event.repo_owner,
        event.repo_name,
        event.pr_number,
        event.sender,
    )

    # Fan-out to agent slots (fire-and-forget background task)
    from neura.config import get_settings

    settings = get_settings()
    background_tasks.add_task(
        fanout_webhook,
        path="/webhook/github",
        body=body,
        headers={k.lower(): v for k, v in request.headers.items()},
        source="github",
        event_type=x_github_event,
        agent_slot=settings.AGENT_SLOT,
        fanout_enabled=settings.WEBHOOK_FANOUT_ENABLED,
        github_secret=settings.GITHUB_WEBHOOK_SECRET,
        linear_secret=settings.LINEAR_WEBHOOK_SECRET,
    )

    # TODO: enqueue event for async processing via arq job queue
    return {"status": "accepted", "event_type": event.event_type, "action": event.action}


@router.post("/linear")
async def linear_webhook(
    request: Request,
    background_tasks: BackgroundTasks,
) -> dict:
    """Receive a Linear webhook delivery.

    Returns 200 immediately. Downstream processing (via job queue) is
    handled asynchronously in a later phase. Fan-out to agent slots
    runs as a background task after the response is sent.
    """
    body = await request.body()
    payload: dict = await request.json()

    event = parse_linear_webhook(payload)

    logger.info(
        "Received Linear event: type=%s action=%s team=%s title=%s",
        event.event_type,
        event.action,
        event.payload.get("team_key", ""),
        event.payload.get("title", ""),
    )

    # Fan-out to agent slots (fire-and-forget background task)
    from neura.config import get_settings

    settings = get_settings()
    linear_event_type = payload.get("type", "unknown")
    background_tasks.add_task(
        fanout_webhook,
        path="/webhook/linear",
        body=body,
        headers={k.lower(): v for k, v in request.headers.items()},
        source="linear",
        event_type=linear_event_type,
        agent_slot=settings.AGENT_SLOT,
        fanout_enabled=settings.WEBHOOK_FANOUT_ENABLED,
        github_secret=settings.GITHUB_WEBHOOK_SECRET,
        linear_secret=settings.LINEAR_WEBHOOK_SECRET,
    )

    # Update local cache only when HMAC verification is possible.
    # The HMACMiddleware verifies the Linear-Signature header using the env-var
    # LINEAR_WEBHOOK_SECRET.  If no env-var is set we also check the DB-stored
    # webhook_secret (admin config) so operators who configure via the UI are
    # still protected.
    webhook_secret_available = bool(settings.LINEAR_WEBHOOK_SECRET)
    if not webhook_secret_available:
        ctx_check = getattr(request.app.state, "ctx", None)
        config_repo = getattr(ctx_check, "linear_oauth_config_repo", None) if ctx_check else None
        if config_repo:
            try:
                config = await config_repo.get()
                webhook_secret_available = bool(config and config.get("webhook_secret"))
            except Exception:
                pass

    if webhook_secret_available:
        ctx = getattr(request.app.state, "ctx", None)
        issue_repo = getattr(ctx, "linear_issue_repo", None) if ctx else None
        if issue_repo:
            from neura.linear.webhook_processor import LinearWebhookProcessor

            processor = LinearWebhookProcessor(issue_repo=issue_repo)
            background_tasks.add_task(processor.process, payload)

    # TODO: enqueue event for async processing via arq job queue
    return {"status": "accepted", "event_type": event.event_type, "action": event.action}
