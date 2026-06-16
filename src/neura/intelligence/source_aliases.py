"""Shared source-key normalization for Neura intelligence surfaces."""

from __future__ import annotations

from typing import Any

SOURCE_KEY_ALIASES: dict[str, str] = {
    "brief": "briefs",
    "daily_brief": "briefs",
    "daily_briefs": "briefs",
    "daily_digest": "briefs",
    "digest": "briefs",
    "github_pr": "github",
    "github_pr_comment": "github",
    "github_pr_comments": "github",
    "github_pr_issue_comment": "github",
    "github_pr_review": "github",
    "github_pr_review_comment": "github",
    "github_prs": "github",
    "github_pull_request": "github",
    "github_pull_requests": "github",
    "linear_comment": "linear",
    "linear_cycle": "linear",
    "linear_issue": "linear",
    "linear_issue_thread": "linear",
    "linear_issues": "linear",
    "linear_label": "linear",
    "linear_project": "linear",
    "linear_ticket": "linear",
    "linear_tickets": "linear",
    "notion_database": "notion",
    "notion_meeting_note": "notion",
    "notion_page": "notion",
    "notion_pages": "notion",
    "operations_monitor": "operations",
    "ops": "operations",
    "outlook calendar": "calendar",
    "outlook-calendar": "calendar",
    "outlook_calendar": "calendar",
    "outlook_calendar_event": "calendar",
    "outlook_event": "calendar",
    "calendar_event": "calendar",
    "calendar_events": "calendar",
    "circleback_meeting": "circleback",
    "circleback_meetings": "circleback",
    "knowledge_refresh": "knowledge",
    "slack_canvas": "slack",
    "slack_channel": "slack",
    "slack_message": "slack",
    "slack_messages": "slack",
    "slack_thread": "slack",
}


def normalize_source_key(value: Any) -> str:
    """Return the canonical Neura source key for a provider-specific source token."""

    rendered = str(value or "").strip().lower()
    return SOURCE_KEY_ALIASES.get(rendered, rendered)
