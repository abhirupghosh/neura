"""Slack Block Kit templates for meeting intelligence."""

from __future__ import annotations

from typing import Any


def build_pre_meeting_brief_blocks(brief: dict[str, Any]) -> list[dict[str, Any]]:
    """Build the Phase 3 five-block mobile-readable Pre-Meeting Brief."""
    title = str(brief.get("title") or "Upcoming meeting")
    context = str(brief.get("context") or "Starting soon")
    opener = str(brief.get("opener") or "Start with the latest open ask.")
    bullets = [str(item) for item in brief.get("bullets", []) if item][:3]
    if not bullets:
        bullets = ["No prior touchpoints yet", "Confirm attendees and desired outcome"]
    source_links = str(brief.get("source_links") or "Sources: calendar and meeting notes")
    meeting_url = str(brief.get("meeting_url") or "https://neura.abhirupghosh.com/meetings/phase3")
    opt_out_value = str(brief.get("opt_out_value") or "opt_out_pre_meeting_briefs")

    bullet_text = "\n".join(f"- {bullet}" for bullet in bullets)
    return [
        {"type": "header", "text": {"type": "plain_text", "text": title[:150]}},
        {"type": "context", "elements": [{"type": "mrkdwn", "text": context[:300]}]},
        {
            "type": "section",
            "text": {
                "type": "mrkdwn",
                "text": (
                    f"*Try opening with:* \"{opener}\"\n\n"
                    f"*Know this:*\n{bullet_text}"
                )[:3000],
            },
        },
        {"type": "context", "elements": [{"type": "mrkdwn", "text": source_links[:300]}]},
        {
            "type": "actions",
            "elements": [
                {
                    "type": "button",
                    "text": {"type": "plain_text", "text": "Open brief"},
                    "url": meeting_url,
                    "action_id": "open_pre_meeting_brief",
                },
                {
                    "type": "button",
                    "text": {"type": "plain_text", "text": "Opt out"},
                    "value": opt_out_value,
                    "action_id": "opt_out_pre_meeting_briefs",
                },
            ],
        },
    ]


def pre_meeting_brief_fallback_text(brief: dict[str, Any]) -> str:
    """Plain-text fallback for Slack clients and notifications."""
    bullets = [str(item) for item in brief.get("bullets", []) if item][:3]
    bullet_text = "\n".join(f"- {bullet}" for bullet in bullets)
    return (
        f"{brief.get('title') or 'Upcoming meeting'}\n"
        f"Try opening with: \"{brief.get('opener') or 'Start with the latest open ask.'}\"\n"
        f"Know this:\n{bullet_text}"
    )
