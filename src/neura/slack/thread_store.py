"""In-memory persistence for Slack thread interactions."""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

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
_user_map: dict[str, str] = {}  # slack_user_id -> canonical email (static fallback)
_email_aliases: dict[str, str] = {}  # alias email -> canonical email

# DB-backed repos for OAuth-based user resolution
_user_slack_tokens_repo: Any = None
_user_repo: Any = None
# In-memory cache: slack_user_id -> email (populated from DB lookups)
# Positive-only cache with TTL. Negative misses always hit DB (cheap) so
# multi-worker deployments don't serve stale None entries indefinitely.
_db_user_cache: dict[str, tuple[str, float]] = {}  # slack_user_id -> (email, expires_at)
_DB_USER_CACHE_TTL = 60.0  # seconds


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


def configure_repos(
    user_slack_tokens_repo: Any = None,
    user_repo: Any = None,
) -> None:
    """Set the DB repos used for OAuth-based Slack user resolution.

    When both repos are set, resolve_slack_user will query user_slack_tokens
    to find the Neura user_id for a given slack_user_id, then look up their
    email from the users table. This makes the mapping dynamic and based on
    the OAuth connection rather than a static env var.
    """
    global _user_slack_tokens_repo, _user_repo  # noqa: PLW0603
    _user_slack_tokens_repo = user_slack_tokens_repo
    _user_repo = user_repo
    if user_slack_tokens_repo and user_repo:
        logger.info("slack.thread_store.db_repos_configured")


def invalidate_user_cache(slack_user_id: str) -> None:
    """Remove a cached slack_user_id -> email entry.

    Must be called when a user disconnects their Slack account so that
    stale mappings are not served from the in-memory cache.
    """
    removed = _db_user_cache.pop(slack_user_id, None)
    if removed is not None:
        logger.info(
            "slack.thread_store.cache_invalidated",
            slack_user_id=slack_user_id,
        )


def resolve_email(email: str) -> str:
    """Normalize an email through the alias map.

    Returns the canonical email if *email* is a known alias, otherwise
    returns the input unchanged.
    """
    return _email_aliases.get(email, email)


async def resolve_slack_user(slack_user_id: str) -> str | None:
    """Resolve a Slack user ID to a Neura email address.

    Resolution order:
    1. In-memory TTL cache (positive hits only, 60s TTL)
    2. DB lookup via user_slack_tokens + users tables (OAuth-based)
    3. Static SLACK_USER_MAP fallback (legacy env var)

    Returns the email or None if the user is unmapped.
    """
    import time

    # 1. Check TTL cache (positive hits only)
    if slack_user_id in _db_user_cache:
        email, expires_at = _db_user_cache[slack_user_id]
        if time.monotonic() < expires_at:
            return email
        # Expired — evict and re-query
        del _db_user_cache[slack_user_id]

    # 2. DB lookup if repos are configured
    if _user_slack_tokens_repo and _user_repo:
        try:
            token_row = await _user_slack_tokens_repo.get_by_slack_user_id(slack_user_id)
            if token_row:
                user = await _user_repo.get_by_id(token_row["user_id"])
                if user:
                    email = user.email if hasattr(user, "email") else user.get("email")
                    if email:
                        _db_user_cache[slack_user_id] = (
                            email,
                            time.monotonic() + _DB_USER_CACHE_TTL,
                        )
                        logger.debug(
                            "slack.thread_store.user_resolved_from_db",
                            slack_user_id=slack_user_id,
                            email=email,
                        )
                        return email
            # No negative caching — DB miss is cheap and avoids stale None
            # entries across multi-worker deployments.
        except Exception:
            logger.warning(
                "slack.thread_store.db_lookup_failed",
                slack_user_id=slack_user_id,
                exc_info=True,
            )

    # 3. Static map fallback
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
