"""Forward webhooks to active agent environments.

Reads the slot registry and subscription files to determine which agents
should receive a copy of each webhook event. Forwarding is async and
fire-and-forget -- failures are logged but never affect production.
"""

from __future__ import annotations

import asyncio
import hashlib
import hmac as hmac_mod
import json
import logging
from pathlib import Path
from typing import Any

import httpx

AGENTS_ROOT = Path("/tmp/neura-agents")
REGISTRY_PATH = AGENTS_ROOT / "port-registry.json"

logger = logging.getLogger(__name__)


def _load_registry() -> dict[str, dict[str, Any]]:
    """Load the port registry, returning empty dict if missing."""
    if not REGISTRY_PATH.exists():
        return {}
    try:
        return json.loads(REGISTRY_PATH.read_text())
    except (json.JSONDecodeError, OSError):
        logger.warning("Failed to read port registry", exc_info=True)
        return {}


def _load_subscription(slot: str) -> dict[str, Any] | None:
    """Load a slot's webhook subscription config."""
    sub_path = AGENTS_ROOT / slot / "webhook-subscription.json"
    if not sub_path.exists():
        return None
    try:
        sub = json.loads(sub_path.read_text())
        if not sub.get("enabled", False):
            return None
        return sub
    except (json.JSONDecodeError, OSError):
        return None


def _should_forward(subscription: dict[str, Any], source: str, event_type: str) -> bool:
    """Check if this event matches the slot's subscription filter.

    Args:
        subscription: Parsed webhook-subscription.json
        source: "github" or "linear"
        event_type: e.g., "pull_request", "push", "Issue"
    """
    events = subscription.get("events", {})

    # If no event filter for this source, forward everything
    if source not in events:
        return True

    source_events = events[source]

    # Empty list means forward all events for this source
    if not source_events:
        return True

    return event_type in source_events


def resign_github_payload(body: bytes, secret: str) -> str:
    """Generate a new HMAC-SHA256 signature for the forwarded payload.

    Agent instances use the same GITHUB_WEBHOOK_SECRET as production,
    so we re-sign with the same secret. This ensures the agent's
    middleware HMAC check passes.
    """
    return "sha256=" + hmac_mod.new(secret.encode(), body, hashlib.sha256).hexdigest()


def resign_linear_payload(body: bytes, secret: str) -> str:
    """Generate a new HMAC signature for Linear webhook."""
    return hmac_mod.new(secret.encode(), body, hashlib.sha256).hexdigest()


async def _forward_to_slot(
    client: httpx.AsyncClient,
    slot: str,
    port: int,
    path: str,
    body: bytes,
    headers: dict[str, str],
    source: str,
    github_secret: str,
    linear_secret: str,
) -> None:
    """Forward a webhook to a single agent slot."""
    url = f"http://127.0.0.1:{port}{path}"

    # Build forwarded headers
    fwd_headers: dict[str, str] = {
        "Content-Type": headers.get("content-type", "application/json"),
        "X-Forwarded-By": "neura-webhook-fanout",
        "X-Fanout-Source-Slot": "production",
        "X-Fanout-Target-Slot": slot,
    }

    # Copy user-agent if present
    ua = headers.get("user-agent")
    if ua:
        fwd_headers["User-Agent"] = ua

    # Re-sign the payload so HMAC verification passes on the agent
    if source == "github":
        fwd_headers["X-Hub-Signature-256"] = resign_github_payload(body, github_secret)
        # Forward the event type header
        gh_event = headers.get("x-github-event")
        if gh_event:
            fwd_headers["X-GitHub-Event"] = gh_event
        gh_delivery = headers.get("x-github-delivery")
        if gh_delivery:
            # Use a modified delivery ID to avoid dedup collisions
            fwd_headers["X-GitHub-Delivery"] = f"fanout-{slot}-{gh_delivery}"

    elif source == "linear":
        if linear_secret:
            fwd_headers["Linear-Signature"] = resign_linear_payload(body, linear_secret)
        # Modify the delivery ID for dedup
        fwd_headers["Linear-Delivery"] = f"fanout-{slot}"

    try:
        response = await client.post(url, content=body, headers=fwd_headers, timeout=10.0)
        logger.info(
            "webhook_fanout_success slot=%s port=%d source=%s path=%s status=%d",
            slot,
            port,
            source,
            path,
            response.status_code,
        )
    except httpx.TimeoutException:
        logger.warning("webhook_fanout_timeout slot=%s port=%d source=%s", slot, port, source)
    except httpx.ConnectError:
        logger.debug("webhook_fanout_connect_failed slot=%s port=%d source=%s", slot, port, source)
    except Exception:
        logger.warning(
            "webhook_fanout_error slot=%s port=%d source=%s",
            slot,
            port,
            source,
            exc_info=True,
        )


async def fanout_webhook(
    path: str,
    body: bytes,
    headers: dict[str, str],
    source: str,
    event_type: str,
    *,
    agent_slot: str = "",
    fanout_enabled: bool = True,
    github_secret: str = "",
    linear_secret: str = "",
) -> None:
    """Forward a webhook to all subscribed agent slots.

    This function should be called as a fire-and-forget background task
    AFTER the production webhook handler has already processed the event.

    Args:
        path: The webhook endpoint path (e.g., "/webhook/github")
        body: Raw request body bytes
        headers: Original request headers (lowercase keys)
        source: "github" or "linear"
        event_type: The specific event type (e.g., "pull_request", "Issue")
        agent_slot: Current agent slot (if set, fan-out is skipped)
        fanout_enabled: Whether fan-out is enabled
        github_secret: HMAC secret for re-signing GitHub payloads
        linear_secret: HMAC secret for re-signing Linear payloads
    """
    # Don't fan out if disabled or if we're an agent instance ourselves
    if not fanout_enabled or agent_slot:
        return

    registry = _load_registry()
    if not registry:
        return

    targets: list[tuple[str, int]] = []
    for slot, info in registry.items():
        subscription = _load_subscription(slot)
        if subscription and _should_forward(subscription, source, event_type):
            backend_port = info.get("backend", info.get("backend_port"))
            if backend_port:
                targets.append((slot, int(backend_port)))

    if not targets:
        return

    logger.info(
        "webhook_fanout_start source=%s event_type=%s target_count=%d targets=%s",
        source,
        event_type,
        len(targets),
        [s for s, _ in targets],
    )

    async with httpx.AsyncClient() as client:
        tasks = [
            _forward_to_slot(
                client,
                slot,
                port,
                path,
                body,
                headers,
                source,
                github_secret,
                linear_secret,
            )
            for slot, port in targets
        ]
        await asyncio.gather(*tasks, return_exceptions=True)
