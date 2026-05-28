"""In-memory persistence for Slack thread interactions."""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime

import structlog

logger = structlog.get_logger(__name__)


@dataclass
class SlackMessage:
    """A single message within a Slack thread."""

    message_id: str
    thread_ts: str
    sender: str  # "user" or "neura"
    content: str
    timestamp: str  # ISO 8601
    neura_user_email: str | None = None


@dataclass
class SlackThread:
    """A tracked Slack thread including all messages."""

    thread_ts: str
    channel_id: str
    channel_name: str
    user_text: str  # original user message
    neura_response: str
    slack_user_id: str
    neura_user_email: str | None = None
    success: bool = True
    message_count: int = 2
    created_at: str = ""  # ISO 8601
    last_activity: str = ""  # ISO 8601
    messages: list[SlackMessage] = field(default_factory=list)


@dataclass
class SlackChannelSummary:
    """Aggregate summary of thread activity in a Slack channel."""

    channel_id: str
    channel_name: str
    thread_count: int
    last_activity: str  # ISO 8601


# ---------------------------------------------------------------------------
# Module-level state
# ---------------------------------------------------------------------------

_slack_threads: dict[str, SlackThread] = {}  # thread_ts -> SlackThread
_channel_threads: dict[str, list[str]] = {}  # channel_id -> [thread_ts, ...]
_user_map: dict[str, str] = {}  # slack_user_id -> canonical email (static map)
_email_aliases: dict[str, str] = {}  # alias email -> canonical email


# ---------------------------------------------------------------------------
# CRUD functions
# ---------------------------------------------------------------------------


def configure_user_map(mapping: dict[str, str | list[str]]) -> None:
    """Replace the global Slack-user-id to email mapping.

    Values can be a single email string or a list of emails.  When a list is
    provided, the first element is the canonical email and the rest are aliases
    that resolve to it.
    """
    global _user_map, _email_aliases  # noqa: PLW0603
    _user_map = {}
    _email_aliases = {}
    for uid, value in mapping.items():
        if isinstance(value, list):
            if not value:
                continue
            canonical = value[0]
            _user_map[uid] = canonical
            for alias in value[1:]:
                _email_aliases[alias] = canonical
        else:
            _user_map[uid] = value
    logger.info(
        "slack.thread_store.user_map_configured",
        count=len(_user_map),
        aliases=len(_email_aliases),
    )


def resolve_email(email: str) -> str:
    """Normalize an email through the alias map.

    Returns the canonical email if *email* is a known alias, otherwise
    returns the input unchanged.
    """
    return _email_aliases.get(email, email)


async def resolve_slack_user(slack_user_id: str) -> str | None:
    """Resolve a Slack user ID to a Neura email address via the static map.

    After the per-user Slack OAuth flow was retired, the only mapping
    source is :func:`configure_user_map` (driven by the
    ``SLACK_USER_MAP`` env var). Returns ``None`` when the user is
    unmapped.
    """
    return _user_map.get(slack_user_id)


def record_interaction(
    thread_ts: str,
    channel_id: str,
    channel_name: str,
    slack_user_id: str,
    user_text: str,
    neura_response: str,
    *,
    success: bool = True,
    neura_user_email: str | None = None,
) -> SlackThread:
    """Create or append to a tracked Slack thread.

    When creating a new thread, two messages are added (user + neura).
    When appending to an existing thread, two more messages are added.
    If *success* is ``False``, the neura message is prefixed with ``[Error] ``.

    If *neura_user_email* is provided (from async resolution), it is used directly.
    Otherwise falls back to the static _user_map.
    """
    now = datetime.now(UTC).isoformat()
    email = neura_user_email or _user_map.get(slack_user_id)

    neura_content = f"[Error] {neura_response}" if not success else neura_response

    user_msg = SlackMessage(
        message_id=uuid.uuid4().hex[:12],
        thread_ts=thread_ts,
        sender="user",
        content=user_text,
        timestamp=now,
        neura_user_email=email,
    )
    neura_msg = SlackMessage(
        message_id=uuid.uuid4().hex[:12],
        thread_ts=thread_ts,
        sender="neura",
        content=neura_content,
        timestamp=now,
        neura_user_email=None,
    )

    existing = _slack_threads.get(thread_ts)
    if existing is not None:
        existing.messages.extend([user_msg, neura_msg])
        existing.message_count += 2
        existing.last_activity = now
        existing.neura_response = neura_response
        existing.success = success
        logger.info(
            "slack.thread_store.interaction_appended",
            thread_ts=thread_ts,
            message_count=existing.message_count,
        )
        return existing

    thread = SlackThread(
        thread_ts=thread_ts,
        channel_id=channel_id,
        channel_name=channel_name,
        user_text=user_text,
        neura_response=neura_response,
        slack_user_id=slack_user_id,
        neura_user_email=email,
        success=success,
        message_count=2,
        created_at=now,
        last_activity=now,
        messages=[user_msg, neura_msg],
    )
    _slack_threads[thread_ts] = thread
    _channel_threads.setdefault(channel_id, []).append(thread_ts)
    logger.info(
        "slack.thread_store.interaction_recorded",
        thread_ts=thread_ts,
        channel_id=channel_id,
    )
    return thread


def list_threads(channel_id: str | None = None) -> list[SlackThread]:
    """Return threads sorted by *last_activity* descending.

    If *channel_id* is provided, only threads in that channel are returned.
    """
    if channel_id is not None:
        ts_list = _channel_threads.get(channel_id, [])
        threads = [_slack_threads[ts] for ts in ts_list if ts in _slack_threads]
    else:
        threads = list(_slack_threads.values())

    return sorted(threads, key=lambda t: t.last_activity, reverse=True)


def get_thread(thread_ts: str) -> SlackThread | None:
    """Return a single thread by its *thread_ts*, or ``None`` if not found."""
    return _slack_threads.get(thread_ts)


def list_channels() -> list[SlackChannelSummary]:
    """Aggregate channel summaries from all stored threads."""
    channel_data: dict[str, dict[str, str | int]] = {}

    for thread in _slack_threads.values():
        cid = thread.channel_id
        if cid not in channel_data:
            channel_data[cid] = {
                "channel_name": thread.channel_name,
                "thread_count": 0,
                "last_activity": thread.last_activity,
            }
        entry = channel_data[cid]
        entry["thread_count"] = int(entry["thread_count"]) + 1
        if thread.last_activity > str(entry["last_activity"]):
            entry["last_activity"] = thread.last_activity

    return [
        SlackChannelSummary(
            channel_id=cid,
            channel_name=str(info["channel_name"]),
            thread_count=int(info["thread_count"]),
            last_activity=str(info["last_activity"]),
        )
        for cid, info in channel_data.items()
    ]
