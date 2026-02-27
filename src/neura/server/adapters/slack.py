"""Slack event adapter.

Parses raw Slack event payloads (from Bolt) into a NormalizedEvent
for downstream flow processing.
"""

from __future__ import annotations

import re
from typing import Any

from neura.events.normalized import NormalizedEvent


def parse_slack_event(event: dict[str, Any]) -> NormalizedEvent:
    """Parse a Slack app_mention (or message) event into a NormalizedEvent.

    Args:
        event: The Slack event dict (the inner ``event`` object from the
               Events API envelope, as provided by Bolt's event handler).

    Returns:
        A NormalizedEvent with source="slack".
    """
    event_type = event.get("type", "unknown")
    text = event.get("text", "")

    # Strip the @mention tag (e.g. "<@U12345>") to get the clean user message
    clean_text = re.sub(r"<@[A-Z0-9]+>\s*", "", text).strip()

    ts = event.get("ts", "")
    thread_ts = event.get("thread_ts") or ts

    # Determine action: thread replies (message events in an existing thread)
    # get action="thread_reply"; everything else defaults to "mention".
    if event_type == "message" and event.get("thread_ts") and event.get("thread_ts") != ts:
        action = "thread_reply"
    else:
        action = "mention"

    return NormalizedEvent(
        source="slack",
        event_type=event_type,
        action=action,
        payload={
            "channel": event.get("channel", ""),
            "user": event.get("user", ""),
            "text": clean_text,
            "ts": ts,
            "thread_ts": thread_ts,
            "team": event.get("team", ""),
            "raw_text": text,
        },
    )
