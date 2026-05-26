"""Slack-DM reminder cron for unanswered ticket questions.

Project 013 §Open question 1 (confirmed 2026-05-26). Runs every 2
hours: for every ``agent_orchestrator.ticket_question`` row where
``answered_at IS NULL`` AND ``released_at IS NULL`` AND
``created_at > now() - interval '7 days'``, post a "still waiting"
reminder reply in the same Slack thread (or as a fresh DM if the
thread reference has expired).

Gated by ``ORCHESTRATOR_REMINDER_ENABLED`` so multi-instance deploys
don't fan out N reminders per question.
"""

from __future__ import annotations

import asyncio
from typing import Any

import structlog

from neura.slack.client import SlackClient

logger = structlog.get_logger(__name__)


DEFAULT_REMINDER_INTERVAL_SECONDS: int = 2 * 60 * 60
"""2 hours between sweeps."""


_REMINDER_QUERY = """
SELECT question_id, linear_issue_id, prompt, slack_message_ts, asker_user_id
  FROM agent_orchestrator.ticket_question
 WHERE answered_at IS NULL
   AND released_at IS NULL
   AND created_at > now() - interval '7 days'
 ORDER BY created_at ASC
"""


async def _resolve_assignee_email_for_question(
    pool: Any,
    *,
    linear_issue_id: str,
    linear_issue_repo: Any,
) -> str | None:
    """Mirror of orchestrator_mcp._resolve_assignee_email — kept local
    so the reminder cron can run without importing the MCP module
    (which would create an import cycle when the cron is wired in
    main.py before the MCP registration finishes)."""
    if linear_issue_repo is None:
        return None
    try:
        issue = await linear_issue_repo.get(linear_issue_id)
    except Exception as exc:  # noqa: BLE001
        logger.warning(
            "reminder_cron.assignee_lookup_failed",
            linear_issue_id=linear_issue_id,
            error=f"{type(exc).__name__}: {exc}",
        )
        return None
    if not issue:
        return None
    assignee_linear_id = issue.get("assignee_id")
    if not assignee_linear_id:
        return None
    async with pool.acquire() as conn:
        row = await conn.fetchrow(
            "SELECT u.email FROM users u "
            "JOIN user_linear_tokens t ON t.user_id::text = u.id::text "
            "WHERE t.linear_user_id = $1 AND u.is_active = TRUE LIMIT 1",
            str(assignee_linear_id),
        )
    if row is None:
        return None
    email = row["email"]
    return str(email) if email else None


async def _send_one_reminder(
    *,
    slack_client: SlackClient,
    assignee_email: str,
    linear_issue_id: str,
    prompt: str,
    slack_message_ts: str | None,
) -> None:
    user_id = await slack_client.lookup_user_by_email(assignee_email)
    if not user_id:
        return
    channel = await slack_client.open_dm(user_id)
    if not channel:
        return
    body = (
        f":hourglass_flowing_sand: *Still waiting on your answer for "
        f"`{linear_issue_id}`*\n\n>{prompt[:600]}"
    )
    blocks = [{"type": "section", "text": {"type": "mrkdwn", "text": body}}]
    try:
        await slack_client.post_blocks(
            channel=channel,
            text=f"Reminder: {linear_issue_id} still waiting on you",
            blocks=blocks,
            thread_ts=slack_message_ts,
        )
    except Exception as exc:  # noqa: BLE001
        logger.warning(
            "reminder_cron.post_failed",
            linear_issue_id=linear_issue_id,
            error=f"{type(exc).__name__}: {exc}",
        )


async def run_reminder_cron(
    pool: Any,
    *,
    slack_client: SlackClient | None,
    linear_issue_repo: Any | None,
    interval_seconds: int = DEFAULT_REMINDER_INTERVAL_SECONDS,
) -> None:
    """Run the reminder sweep loop until cancelled.

    Each tick fetches every unanswered question newer than 7 days and
    posts a single DM reminder per question. Failures on one question
    do not stop the loop.
    """
    if interval_seconds <= 0:
        raise ValueError("interval_seconds must be > 0")
    if slack_client is None:
        logger.info("reminder_cron.disabled", reason="no_slack_client")
        return
    logger.info("reminder_cron.started", interval_seconds=interval_seconds)
    try:
        while True:
            try:
                async with pool.acquire() as conn:
                    rows = await conn.fetch(_REMINDER_QUERY)
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001
                logger.warning(
                    "reminder_cron.fetch_failed",
                    error=f"{type(exc).__name__}: {exc}",
                )
                rows = []
            for row in rows:
                linear_issue_id = row["linear_issue_id"]
                assignee_email = await _resolve_assignee_email_for_question(
                    pool,
                    linear_issue_id=linear_issue_id,
                    linear_issue_repo=linear_issue_repo,
                )
                if not assignee_email:
                    continue
                await _send_one_reminder(
                    slack_client=slack_client,
                    assignee_email=assignee_email,
                    linear_issue_id=linear_issue_id,
                    prompt=row["prompt"],
                    slack_message_ts=row["slack_message_ts"],
                )
            if rows:
                logger.info("reminder_cron.swept", reminded=len(rows))
            await asyncio.sleep(interval_seconds)
    except asyncio.CancelledError:
        logger.info("reminder_cron.stopped")
        raise


__all__ = [
    "DEFAULT_REMINDER_INTERVAL_SECONDS",
    "run_reminder_cron",
]
