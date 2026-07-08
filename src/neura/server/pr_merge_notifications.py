"""Slack PR merge notifications gated by Greptile confidence.

This module listens to GitHub webhook payloads that carry Greptile comments or
reviews. When Greptile explicitly reports a 5/5 confidence score, it posts a
Block Kit notification to the configured Slack channel with a one-click merge
button. The button callback is handled by the existing Slack interactivity
webhook.
"""

from __future__ import annotations

import json
import os
import re
from typing import Any

import structlog

logger = structlog.get_logger(__name__)

MERGE_ACTION_ID = "greptile_merge_pr"
_CHANNEL_ENV_KEYS = ("PR_MERGE_NOTIFICATION_CHANNEL", "GITHUB_PR_MERGE_SLACK_CHANNEL")
_GREPTILE_BOT_LOGINS = frozenset({"greptile-apps[bot]", "greptileai[bot]", "greptile[bot]"})
_SCORE_PATTERNS = (
    re.compile(r"\bconfidence(?:\s+score)?\b\s*[:=\-–—]\s*([1-5])\s*/\s*5\b", re.I),
    re.compile(r"\b([1-5])\s*/\s*5\b[^\n\r]{0,80}\bconfidence\b", re.I),
)


def configured_merge_notification_channel() -> str:
    """Return the Slack channel ID configured for Greptile merge prompts."""
    for key in _CHANNEL_ENV_KEYS:
        value = os.getenv(key, "").strip()
        if value:
            return value
    return ""


def extract_greptile_confidence_score(text: str | None) -> int | None:
    """Extract Greptile's confidence score when the body contains one.

    Greptile's markdown has changed over time, so this intentionally matches the
    semantic phrase "confidence" near a ``N/5`` score rather than a single exact
    template. It returns ``None`` for unrelated ratings so the notification gate
    fails closed.
    """
    if not text:
        return None
    for pattern in _SCORE_PATTERNS:
        match = pattern.search(text)
        if match:
            return int(match.group(1))
    return None


def is_greptile_author(author_login: str | None) -> bool:
    """Return whether a GitHub actor login is the Greptile app/bot."""
    if not author_login:
        return False
    normalized = author_login.strip().lower()
    return normalized in _GREPTILE_BOT_LOGINS or normalized.startswith("greptile")


def _score_from_webhook_payload(event_type: str, payload: dict[str, Any]) -> int | None:
    body = ""
    author = ""
    if event_type == "issue_comment":
        comment = payload.get("comment") or {}
        if isinstance(comment, dict):
            body = str(comment.get("body") or "")
            author = str((comment.get("user") or {}).get("login") or "")
    elif event_type == "pull_request_review":
        review = payload.get("review") or {}
        if isinstance(review, dict):
            body = str(review.get("body") or "")
            author = str((review.get("user") or {}).get("login") or "")
    elif event_type == "pull_request_review_comment":
        comment = payload.get("comment") or {}
        if isinstance(comment, dict):
            body = str(comment.get("body") or "")
            author = str((comment.get("user") or {}).get("login") or "")

    if not is_greptile_author(author):
        return None
    return extract_greptile_confidence_score(body)


def _pr_from_payload(event_type: str, payload: dict[str, Any]) -> dict[str, Any] | None:
    if event_type in {"pull_request_review", "pull_request_review_comment"}:
        pr = payload.get("pull_request")
        return pr if isinstance(pr, dict) else None
    if event_type == "issue_comment":
        issue = payload.get("issue")
        if isinstance(issue, dict) and isinstance(issue.get("pull_request"), dict):
            return issue
    return None


def _repo_parts(payload: dict[str, Any]) -> tuple[str, str, str] | None:
    repo_obj = payload.get("repository") or {}
    if not isinstance(repo_obj, dict):
        return None
    full_name = str(repo_obj.get("full_name") or "")
    owner, sep, repo_name = full_name.partition("/")
    if not sep or not owner or not repo_name:
        return None
    return full_name, owner, repo_name


def _button_value(*, repo_full_name: str, pr_number: int, confidence_score: int) -> str:
    return json.dumps(
        {
            "repo_full_name": repo_full_name,
            "pr_number": pr_number,
            "confidence_score": confidence_score,
        },
        separators=(",", ":"),
    )


def build_merge_notification_blocks(
    *,
    repo_full_name: str,
    pr_number: int,
    pr_title: str,
    pr_url: str,
    author_login: str,
    confidence_score: int,
) -> list[dict[str, Any]]:
    """Build a compact Slack message with a one-click merge button."""
    safe_title = pr_title or f"PR #{pr_number}"
    safe_author = author_login or "unknown author"
    return [
        {
            "type": "section",
            "text": {
                "type": "mrkdwn",
                "text": (
                    f"*Greptile 5/5 — ready to merge*\n"
                    f"<{pr_url}|{repo_full_name}#{pr_number}> — {safe_title}\n"
                    f"Author: `{safe_author}` · Greptile confidence: `{confidence_score}/5`"
                ),
            },
        },
        {
            "type": "actions",
            "elements": [
                {
                    "type": "button",
                    "text": {"type": "plain_text", "text": "Merge PR", "emoji": True},
                    "style": "primary",
                    "action_id": MERGE_ACTION_ID,
                    "value": _button_value(
                        repo_full_name=repo_full_name,
                        pr_number=pr_number,
                        confidence_score=confidence_score,
                    ),
                    "confirm": {
                        "title": {"type": "plain_text", "text": "Merge this PR?"},
                        "text": {
                            "type": "mrkdwn",
                            "text": (
                                f"Merge <{pr_url}|{repo_full_name}#{pr_number}> "
                                "with GitHub's configured protections."
                            ),
                        },
                        "confirm": {"type": "plain_text", "text": "Merge"},
                        "deny": {"type": "plain_text", "text": "Cancel"},
                    },
                },
                {
                    "type": "button",
                    "text": {"type": "plain_text", "text": "Open PR", "emoji": True},
                    "url": pr_url,
                    "action_id": "open_github_pr",
                },
            ],
        },
    ]


async def maybe_notify_greptile_merge_ready(
    *,
    event_type: str,
    payload: dict[str, Any],
    slack_client: Any | None,
    channel: str | None = None,
) -> bool:
    """Post a merge prompt when a GitHub webhook carries Greptile 5/5 confidence.

    Returns ``True`` only when a Slack message was posted. All gates fail closed:
    no Slack client/channel, non-Greptile author, non-PR event, or score other
    than 5/5 all return ``False`` without side effects.
    """
    if slack_client is None:
        return False
    target_channel = (channel or configured_merge_notification_channel()).strip()
    if not target_channel:
        return False
    if payload.get("action") not in {"created", "submitted"}:
        return False

    confidence_score = _score_from_webhook_payload(event_type, payload)
    if confidence_score != 5:
        return False

    repo_parts = _repo_parts(payload)
    pr = _pr_from_payload(event_type, payload)
    if repo_parts is None or pr is None:
        return False
    repo_full_name, _, _ = repo_parts
    pr_number = pr.get("number")
    if pr_number is None:
        return False
    pr_number = int(pr_number)
    pr_url = str(pr.get("html_url") or f"https://github.com/{repo_full_name}/pull/{pr_number}")
    pr_title = str(pr.get("title") or "")
    author_login = str((pr.get("user") or {}).get("login") or "")

    text = f"Greptile 5/5: {repo_full_name}#{pr_number} is ready to merge"
    await slack_client.post_blocks(
        target_channel,
        text,
        build_merge_notification_blocks(
            repo_full_name=repo_full_name,
            pr_number=pr_number,
            pr_title=pr_title,
            pr_url=pr_url,
            author_login=author_login,
            confidence_score=confidence_score,
        ),
    )
    logger.info(
        "pr_merge_notifications.posted",
        repo=repo_full_name,
        pr_number=pr_number,
        channel=target_channel,
    )
    return True


def extract_merge_action_value(payload: dict[str, Any]) -> dict[str, Any] | None:
    """Return the decoded merge button value from a Slack interactivity payload."""
    if payload.get("type") != "block_actions":
        return None
    for action in payload.get("actions") or []:
        if not isinstance(action, dict):
            continue
        if action.get("action_id") != MERGE_ACTION_ID:
            continue
        value = action.get("value")
        if not isinstance(value, str):
            return None
        try:
            parsed = json.loads(value)
        except json.JSONDecodeError:
            return None
        return parsed if isinstance(parsed, dict) else None
    return None


async def handle_merge_button(payload: dict[str, Any]) -> dict[str, Any] | None:
    """Handle the one-click Slack merge action.

    The button value is self-contained so this endpoint does not need to rely on
    Slack channel state. GitHub branch protection still controls whether the
    merge is accepted; failures are returned into the Slack message.
    """
    value = extract_merge_action_value(payload)
    if value is None:
        return None

    repo_full_name = str(value.get("repo_full_name") or "")
    pr_number_raw = value.get("pr_number")
    confidence_score = value.get("confidence_score")
    owner, sep, repo_name = repo_full_name.partition("/")
    if not sep or not owner or not repo_name or not pr_number_raw:
        return _replace_original("Invalid merge action payload.")
    if confidence_score != 5:
        return _replace_original(
            "Refusing to merge: this action was not gated by Greptile 5/5 confidence."
        )

    pr_number = int(pr_number_raw)
    user = payload.get("user") or {}
    actor = str(user.get("username") or user.get("id") or "someone")
    pr_url = f"https://github.com/{repo_full_name}/pull/{pr_number}"

    try:
        from neura.github.app_auth import resolve_github_client_for_repo

        github = await resolve_github_client_for_repo(owner)
        if github is None:
            return _replace_original(
                f"Could not merge <{pr_url}|{repo_full_name}#{pr_number}>: "
                "GitHub App installation is unavailable."
            )
        result = await github.merge_pull_request(owner, repo_name, pr_number, merge_method="squash")
    except Exception as exc:  # noqa: BLE001 — Slack should receive a human-readable failure
        logger.warning(
            "pr_merge_notifications.merge_failed",
            repo=repo_full_name,
            pr_number=pr_number,
            exc_info=True,
        )
        return _replace_original(
            f"Could not merge <{pr_url}|{repo_full_name}#{pr_number}>: "
            f"`{type(exc).__name__}: {exc}`"
        )

    if result.get("merged"):
        sha = str(result.get("sha") or "")[:12]
        suffix = f" (`{sha}`)" if sha else ""
        return _replace_original(
            f"✅ {actor} merged <{pr_url}|{repo_full_name}#{pr_number}>{suffix}."
        )

    message = str(result.get("message") or "GitHub did not merge the PR")
    return _replace_original(
        f"Could not merge <{pr_url}|{repo_full_name}#{pr_number}>: `{message}`"
    )


def _replace_original(text: str) -> dict[str, Any]:
    return {
        "replace_original": True,
        "text": text,
        "blocks": [{"type": "section", "text": {"type": "mrkdwn", "text": text}}],
    }
