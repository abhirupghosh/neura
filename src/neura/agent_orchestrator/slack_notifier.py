"""Slack DM fan-out for the agent-orchestrator.

Phase 3 of project 013 (NEU-4). Pairs with
:mod:`neura.agent_orchestrator.linear_writer`: every
``post_progress`` / ``claim_ticket`` / ``release_ticket`` tool call
schedules a fire-and-forget fan-out that posts a Linear comment AND a
Slack DM in parallel. This module owns the Slack half.

Coalescing
----------
A burst of progress posts on the same ``(linear_issue_id, claim_token)``
should not blast the assignee with N independent DMs. Instead, the
notifier looks up the most recent ``ticket_progress`` row within a
``coalesce_window_seconds`` window (default 60s) that already carries a
``slack_thread_ts``; if found, the new DM is posted as a thread reply.
Otherwise a fresh top-level DM is sent and its ``message_ts`` is
returned for the caller to persist on the new row's
``slack_thread_ts`` column.

Failure mode
------------
Same non-raising contract as :func:`linear_writer.post_claim_comment` —
every failure path returns a :class:`SlackDmResult`. The caller writes
the result back to ``ticket_progress.mirrored_to_slack`` /
``slack_thread_ts`` / ``slack_channel``.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Literal

import structlog

from neura.agent_orchestrator.repositories import TicketProgressRepository
from neura.slack.client import SlackClient
from neura.slack.markdown import md_to_slack

logger = structlog.get_logger(__name__)


# ---------------------------------------------------------------------------
# Public types
# ---------------------------------------------------------------------------


MirrorStatus = Literal["ok", "skipped", "failed"]


@dataclass(slots=True)
class SlackDmResult:
    """Outcome of one Slack DM fan-out attempt."""

    status: MirrorStatus
    reason: str | None = None
    channel: str | None = None
    thread_ts: str | None = None
    coalesced: bool = False
    raw: dict[str, Any] | None = None


# ---------------------------------------------------------------------------
# Block Kit body builders
# ---------------------------------------------------------------------------


def _section_block(text: str) -> dict[str, Any]:
    """Build a Slack mrkdwn section block (≤3000 chars).

    Callers must pre-chunk longer bodies; the helper does not split.
    """
    return {"type": "section", "text": {"type": "mrkdwn", "text": text}}


def _progress_blocks(
    *,
    linear_issue_id: str,
    summary: str,
    details: str | None,
) -> list[dict[str, Any]]:
    """Build a 2-section Block Kit body for a progress DM."""
    header = f":memo: *Progress on `{linear_issue_id}`*\n\n{md_to_slack(summary.strip())}"
    blocks = [_section_block(header)]
    if details and details.strip():
        # Slack mrkdwn section blocks cap at 3000 chars; keep the
        # bulletproof slice short — long details belong on the kanban.
        body = md_to_slack(details.strip())[:2900]
        blocks.append(_section_block(body))
    return blocks


def _claim_blocks(
    *, linear_issue_id: str, ttl_seconds: int, agent_label: str | None
) -> list[dict[str, Any]]:
    who = agent_label or "agent"
    text = (
        f":wave: *`{who}` claimed `{linear_issue_id}`*\n\n"
        f"TTL: `{ttl_seconds}s` — agent will heartbeat at least every "
        f"`{max(ttl_seconds // 3, 1)}s`."
    )
    return [_section_block(text)]


def _release_blocks(*, linear_issue_id: str, reason: str) -> list[dict[str, Any]]:
    text = f":checkered_flag: *Released claim on `{linear_issue_id}`*\n\nreason: `{reason}`"
    return [_section_block(text)]


# ---------------------------------------------------------------------------
# Channel resolution
# ---------------------------------------------------------------------------


async def _resolve_dm_channel(
    slack_client: SlackClient, assignee_email: str
) -> tuple[str | None, str | None]:
    """Resolve a DM channel id for an email address.

    Returns ``(channel_id, skip_reason)``. ``users.lookupByEmail`` and
    ``conversations.open`` log their own failures; we only translate
    the missing values into a stable ``skip_reason`` string for the
    caller's mirror state.
    """
    if not assignee_email:
        return None, "no_assignee_email"
    user_id = await slack_client.lookup_user_by_email(assignee_email)
    if not user_id:
        return None, "slack_user_not_found"
    channel_id = await slack_client.open_dm(user_id)
    if not channel_id:
        return None, "dm_open_failed"
    return channel_id, None


# ---------------------------------------------------------------------------
# Internal post helper
# ---------------------------------------------------------------------------


async def _post_with_coalesce(
    *,
    slack_client: SlackClient,
    progress_repo: TicketProgressRepository | None,
    linear_issue_id: str,
    assignee_email: str,
    claim_token: str | None,
    text_fallback: str,
    blocks: list[dict[str, Any]],
    coalesce_window_seconds: int,
    allow_coalesce: bool,
) -> SlackDmResult:
    """Shared resolve → coalesce → post path for all three DM helpers."""
    channel, skip = await _resolve_dm_channel(slack_client, assignee_email)
    if channel is None:
        logger.info(
            "slack_notifier.skipped",
            linear_issue_id=linear_issue_id,
            reason=skip,
        )
        return SlackDmResult(status="skipped", reason=skip)

    thread_ts: str | None = None
    coalesced = False
    if allow_coalesce and progress_repo is not None:
        try:
            recent = await progress_repo.find_recent_slack_thread(
                linear_issue_id=linear_issue_id,
                claim_token=claim_token,
                within_seconds=coalesce_window_seconds,
            )
        except Exception as exc:  # noqa: BLE001 — coalesce lookup is best-effort
            logger.warning(
                "slack_notifier.coalesce_lookup_failed",
                linear_issue_id=linear_issue_id,
                error=f"{type(exc).__name__}: {exc}",
            )
            recent = None
        if recent is not None and recent.slack_thread_ts:
            thread_ts = recent.slack_thread_ts
            coalesced = True

    try:
        resp = await slack_client.post_blocks(
            channel=channel,
            text=text_fallback,
            blocks=blocks,
            thread_ts=thread_ts,
        )
    except Exception as exc:  # noqa: BLE001 — never raise from fan-out
        logger.warning(
            "slack_notifier.post_failed",
            linear_issue_id=linear_issue_id,
            channel=channel,
            thread_ts=thread_ts,
            error=f"{type(exc).__name__}: {exc}",
        )
        return SlackDmResult(status="failed", reason="post_failed", channel=channel)

    new_ts = resp.get("ts") if isinstance(resp, dict) else None
    # When coalesced, we keep the *parent* thread_ts as the persisted
    # value (so the next message threads under the same parent).
    persist_ts = thread_ts if coalesced and thread_ts else new_ts
    logger.info(
        "slack_notifier.posted",
        linear_issue_id=linear_issue_id,
        channel=channel,
        thread_ts=persist_ts,
        coalesced=coalesced,
    )
    return SlackDmResult(
        status="ok",
        channel=channel,
        thread_ts=persist_ts if isinstance(persist_ts, str) else None,
        coalesced=coalesced,
        raw=resp if isinstance(resp, dict) else None,
    )


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


async def post_progress_dm(
    *,
    linear_issue_id: str,
    assignee_email: str,
    summary: str,
    claim_token: str | None,
    slack_client: SlackClient | None,
    progress_repo: TicketProgressRepository | None = None,
    details: str | None = None,
    coalesce_window_seconds: int = 60,
) -> SlackDmResult:
    """Post a progress DM to the Linear assignee.

    Coalesces with any prior progress row on the same
    ``(linear_issue_id, claim_token)`` posted within the last
    ``coalesce_window_seconds``. The caller persists the returned
    ``thread_ts`` and ``channel`` on the new ``ticket_progress`` row
    so the next DM in the window threads under the same parent.
    """
    if slack_client is None:
        return SlackDmResult(status="skipped", reason="no_slack_client")
    blocks = _progress_blocks(linear_issue_id=linear_issue_id, summary=summary, details=details)
    return await _post_with_coalesce(
        slack_client=slack_client,
        progress_repo=progress_repo,
        linear_issue_id=linear_issue_id,
        assignee_email=assignee_email,
        claim_token=claim_token,
        text_fallback=f"Progress on {linear_issue_id}: {summary[:200]}",
        blocks=blocks,
        coalesce_window_seconds=coalesce_window_seconds,
        allow_coalesce=True,
    )


async def post_claim_dm(
    *,
    linear_issue_id: str,
    assignee_email: str,
    ttl_seconds: int,
    agent_label: str | None = None,
    slack_client: SlackClient | None,
) -> SlackDmResult:
    """Post a "claim opened" DM to the Linear assignee.

    Claim events do not coalesce — every claim is a fresh interaction
    that deserves a top-level DM so the assignee knows an agent has
    started work.
    """
    if slack_client is None:
        return SlackDmResult(status="skipped", reason="no_slack_client")
    blocks = _claim_blocks(
        linear_issue_id=linear_issue_id,
        ttl_seconds=ttl_seconds,
        agent_label=agent_label,
    )
    return await _post_with_coalesce(
        slack_client=slack_client,
        progress_repo=None,
        linear_issue_id=linear_issue_id,
        assignee_email=assignee_email,
        claim_token=None,
        text_fallback=f"Agent claimed {linear_issue_id}",
        blocks=blocks,
        coalesce_window_seconds=0,
        allow_coalesce=False,
    )


async def post_release_dm(
    *,
    linear_issue_id: str,
    assignee_email: str,
    reason: str,
    slack_client: SlackClient | None,
) -> SlackDmResult:
    """Post a "claim released" DM to the Linear assignee.

    Release events do not coalesce — a release is the end of an
    interaction, not a continuation.
    """
    if slack_client is None:
        return SlackDmResult(status="skipped", reason="no_slack_client")
    blocks = _release_blocks(linear_issue_id=linear_issue_id, reason=reason)
    return await _post_with_coalesce(
        slack_client=slack_client,
        progress_repo=None,
        linear_issue_id=linear_issue_id,
        assignee_email=assignee_email,
        claim_token=None,
        text_fallback=f"Agent released {linear_issue_id} ({reason})",
        blocks=blocks,
        coalesce_window_seconds=0,
        allow_coalesce=False,
    )


__all__ = [
    "MirrorStatus",
    "SlackDmResult",
    "post_claim_dm",
    "post_progress_dm",
    "post_release_dm",
]
