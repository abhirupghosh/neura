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

    return NormalizedEvent(
        source="slack",
        event_type=event_type,
        action="mention",
        payload={
            "channel": event.get("channel", ""),
            "user": event.get("user", ""),
            "text": clean_text,
            "ts": event.get("ts", ""),
            "thread_ts": event.get("thread_ts") or event.get("ts", ""),
            "team": event.get("team", ""),
            "raw_text": text,
        },
    )
