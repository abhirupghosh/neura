"""Webhook router for the FastAPI application."""

from __future__ import annotations

import logging

from fastapi import APIRouter, Header, Request

from neura.events.normalized import NormalizedEvent
from neura.server.adapters.github import parse_github_event
from neura.server.adapters.linear import parse_linear_webhook

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/webhook", tags=["webhooks"])


@router.post("/github")
async def github_webhook(
    request: Request,
    x_github_event: str = Header(default="unknown"),
    x_github_delivery: str | None = Header(default=None),
) -> dict:
    """Receive a GitHub webhook delivery.

    Returns 200 immediately. Downstream processing (via job queue) is
    handled asynchronously in a later phase.
    """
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

    # TODO: enqueue event for async processing via arq job queue
    return {"status": "accepted", "event_type": event.event_type, "action": event.action}


@router.post("/linear")
async def linear_webhook(request: Request) -> dict:
    """Receive a Linear webhook delivery.

    Returns 200 immediately. Downstream processing (via job queue) is
    handled asynchronously in a later phase.
    """
    payload: dict = await request.json()

    event = parse_linear_webhook(payload)

    logger.info(
        "Received Linear event: type=%s action=%s team=%s title=%s",
        event.event_type,
        event.action,
        event.payload.get("team_key", ""),
        event.payload.get("title", ""),
    )

    # TODO: enqueue event for async processing via arq job queue
    return {"status": "accepted", "event_type": event.event_type, "action": event.action}
