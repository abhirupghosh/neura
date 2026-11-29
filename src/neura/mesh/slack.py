"""Slack DM blocks and posting for agent-mesh deliveries."""

from __future__ import annotations

from typing import Any

import structlog

logger = structlog.get_logger(__name__)

_BODY_LIMIT = 2500


def mesh_dm_blocks(
    *,
    message: dict[str, Any],
    sender_name: str,
    reason: str,
    message_id: str,
) -> list[dict[str, Any]]:
    """Section plus a Reply button. ``reason`` is chosen by the caller."""
    body = str(message["body"])[:_BODY_LIMIT]
    text = f"*{sender_name}* sent a *{message['kind']}* {reason}\n{body}"
    return [
        {"type": "section", "text": {"type": "mrkdwn", "text": text}},
        {
            "type": "actions",
            "elements": [
                {
                    "type": "button",
                    "text": {"type": "plain_text", "text": "Reply", "emoji": True},
                    "action_id": "mesh_open_reply_modal",
                    "value": str(message_id),
                }
            ],
        },
    ]


async def post_mesh_dm(
    slack_client: Any,
    *,
    email: str,
    blocks: list[dict[str, Any]],
    text: str,
) -> str | None:
    """DM ``blocks`` to ``email``. Returns the Slack message ts.

    Every early return logs a warning, matching
    ``_post_question_to_slack``.
    """
    user_id = await slack_client.lookup_user_by_email(email)
    if not user_id:
        logger.warning(
            "agent_mesh.slack_dm_skipped",
            reason="lookup_user_by_email_returned_none",
            email=email,
        )
        return None
    channel = await slack_client.open_dm(user_id)
    if not channel:
        logger.warning(
            "agent_mesh.slack_dm_skipped",
            reason="open_dm_returned_none",
            email=email,
            slack_user_id=user_id,
        )
        return None
    resp = await slack_client.post_blocks(channel=channel, text=text, blocks=blocks)
    if isinstance(resp, dict):
        ts = resp.get("ts")
        if ts:
            return str(ts)
        logger.warning(
            "agent_mesh.slack_dm_skipped",
            reason="post_blocks_response_missing_ts",
            email=email,
            slack_user_id=user_id,
            channel=channel,
            resp_keys=sorted(resp.keys()),
        )
        return None
    logger.warning(
        "agent_mesh.slack_dm_skipped",
        reason="post_blocks_returned_non_dict",
        email=email,
        slack_user_id=user_id,
        channel=channel,
        resp_type=type(resp).__name__,
    )
    return None
