"""Slack @mention → to-do capture orchestration (project 016).

This is the body of the **capture flow** (spec §Capture flow (@mention)). It is
a *Slack event flow* concern, deliberately separate from the Automations
primitive: a mention on a thread fans out into suggested to-dos.

Pipeline (spec steps 2–6):

2. Fetch the thread via ``conversations.replies`` (:class:`SlackClient`).
3. Render the thread to text and run the structured-output extractor
   (:func:`neura.agents.todo_extraction.extract_todos`).
4. Each surviving item → ``todos(status=suggested)`` + ``todo_events(inferred,
   confidence)`` + ``todo_sources(source_type='slack')`` — written atomically by
   :meth:`TodoRepository.create_todo`.
5. Resolve the Slack user behind ``owner_hint`` / the thread author to a Neura
   ``users`` row via ``user_identity_links`` (``provider='slack'``). An
   **unresolved owner is dropped, never guessed** (spec step 5).
6. Idempotent: re-running capture on the same thread is a no-op for items whose
   ``source_ref`` was already captured under that owner (dedup on ``source_ref``
   within the thread — spec §CONSTITUTION-equivalent / Idempotency).

Privacy: every persisted row is owner-scoped — ``todos.owner_user_id`` is the
resolved Neura user, and the ``raw_excerpt`` is stored only on that owner's row.
Nothing is written for a Slack user with no verified Neura identity link.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

import structlog

from neura.agents.todo_extraction import ExtractedTodo, extract_todos
from neura.slack.logging import content_log_fields

logger = structlog.get_logger(__name__)

_SLACK_PROVIDER = "slack"
# <@U123>, <@U123|name>, or a bare @handle the model may echo back.
_MENTION_RE = re.compile(r"<@([A-Z0-9]+)(?:\|[^>]+)?>")


@dataclass
class CaptureOutcome:
    """Summary of one capture run over a single thread."""

    extracted: int = 0
    captured: int = 0
    skipped_existing: int = 0
    dropped_unresolved: int = 0

    @property
    def summary(self) -> str:
        return (
            f"extracted={self.extracted} captured={self.captured} "
            f"skipped_existing={self.skipped_existing} "
            f"dropped_unresolved={self.dropped_unresolved}"
        )


def _slack_deep_link(channel: str, message_ts: str) -> str:
    """Build a Slack archive deep link for ``(channel, message_ts)``.

    Slack's archive permalink drops the dot from the ts and prefixes ``p``,
    e.g. ``https://slack.com/archives/C123/p1700000000000100``. The thread root
    ts is used so every item captured from one thread shares a stable prefix.
    """
    ts_compact = message_ts.replace(".", "")
    return f"https://slack.com/archives/{channel}/p{ts_compact}"


def _item_slug(item: ExtractedTodo) -> str:
    """Stable, thread-local discriminator for one extracted item.

    Idempotency keys on ``source_ref``; two distinct commitments captured from
    the same thread must not collide, so the deep link is suffixed with a
    normalized slug of the source excerpt (falling back to the title). Re-running
    extraction yields the same excerpt → the same slug → the same
    ``source_ref`` → a dedup hit.
    """
    basis = (item.source_excerpt or item.title).strip().lower()
    normalized = re.sub(r"\s+", " ", basis)
    return normalized[:200]


def _render_thread(messages: list[dict[str, Any]]) -> str:
    """Render simplified thread messages to a single plain-text block.

    Bot messages are dropped so the extractor never treats Neura's own replies
    as commitments.
    """
    lines: list[str] = []
    for msg in messages:
        if msg.get("bot_id"):
            continue
        author = str(msg.get("user") or "unknown")
        text = str(msg.get("text") or "").strip()
        if not text:
            continue
        lines.append(f"<@{author}>: {text}")
    return "\n".join(lines)


def _resolve_slack_user_id(item: ExtractedTodo, fallback_slack_user: str) -> str | None:
    """Resolve the Slack user id an item is *for* from its ``owner_hint``.

    The model is told to echo the in-thread Slack mention for the owner. When it
    returns a ``<@U…>`` (or ``@U…``) token, that id is used; otherwise the
    capture falls back to the thread author (the person who @mentioned Neura).
    A free-text name with no resolvable Slack id yields ``None`` so the caller
    drops it rather than guessing across users.
    """
    hint = (item.owner_hint or "").strip()
    if hint:
        match = _MENTION_RE.search(hint)
        if match:
            return match.group(1)
        bare = hint.lstrip("@").strip()
        # A bare uppercase token that looks like a Slack id (U…/W…) is honored;
        # any other free-text name is NOT — we never guess which user it maps to.
        if re.fullmatch(r"[UW][A-Z0-9]{6,}", bare):
            return bare
        return None
    return fallback_slack_user or None


class TodoCaptureService:
    """Owner-scoped capture of suggested to-dos from a Slack @mention thread."""

    def __init__(
        self,
        *,
        slack_client: Any,
        todo_repo: Any,
        identity_repo: Any,
        extractor: Any = extract_todos,
    ) -> None:
        self._slack = slack_client
        self._todos = todo_repo
        self._identity = identity_repo
        self._extractor = extractor

    async def capture_from_thread(
        self,
        *,
        channel: str,
        thread_ts: str,
        fallback_slack_user: str = "",
    ) -> CaptureOutcome:
        """Run the full capture pipeline for one thread; return a run summary."""
        outcome = CaptureOutcome()
        messages = await self._slack.get_thread_replies(channel, thread_ts)
        thread_text = _render_thread(messages)
        if not thread_text.strip():
            logger.info("todo_capture.empty_thread", channel=channel, thread_ts=thread_ts)
            return outcome

        items = await self._extractor(thread_text)
        outcome.extracted = len(items)
        if not items:
            return outcome

        thread_link = _slack_deep_link(channel, thread_ts)
        # Cache of (slack_user_id -> Neura user_id|None) so one thread resolves
        # each distinct owner exactly once.
        resolved: dict[str, str | None] = {}
        # Per-owner set of already-seen source_refs: the persisted set is read
        # once per owner (bounding the dedup scan), then every write in THIS run
        # is folded back in so two extracted items sharing a source_ref within
        # the same thread can't both land (within-run idempotency).
        seen_refs: dict[str, set[str]] = {}

        for item in items:
            slack_user_id = _resolve_slack_user_id(item, fallback_slack_user)
            if not slack_user_id:
                outcome.dropped_unresolved += 1
                logger.info(
                    "todo_capture.dropped_no_owner",
                    **content_log_fields(item.title, prefix="title"),
                )
                continue

            if slack_user_id not in resolved:
                resolved[slack_user_id] = await self._resolve_owner(slack_user_id)
            owner_user_id = resolved[slack_user_id]
            if not owner_user_id:
                outcome.dropped_unresolved += 1
                logger.info(
                    "todo_capture.dropped_unresolved_owner",
                    slack_user_id=slack_user_id,
                    **content_log_fields(item.title, prefix="title"),
                )
                continue

            if owner_user_id not in seen_refs:
                seen_refs[owner_user_id] = await self._existing_source_refs(owner_user_id)

            source_ref = f"{thread_link}#{_item_slug(item)}"
            if source_ref in seen_refs[owner_user_id]:
                outcome.skipped_existing += 1
                logger.info(
                    "todo_capture.skipped_duplicate",
                    owner_user_id=owner_user_id,
                    **content_log_fields(source_ref, prefix="source_ref"),
                )
                continue

            await self._todos.create_todo(
                owner_user_id=owner_user_id,
                title=item.title.strip(),
                event_kind="inferred",
                actor="neura",
                confidence=Decimal(str(item.confidence)),
                due_is_inferred=bool(item.due_hint),
                event_payload={
                    "confidence": item.confidence,
                    "owner_hint": item.owner_hint,
                    "due_hint": item.due_hint,
                    "slack_user_id": slack_user_id,
                },
                source={
                    "source_type": _SLACK_PROVIDER,
                    "source_ref": source_ref,
                    "raw_excerpt": item.source_excerpt or item.title,
                    "captured_via": "slack_mention",
                },
            )
            seen_refs[owner_user_id].add(source_ref)
            outcome.captured += 1

        logger.info(
            "todo_capture.done",
            channel=channel,
            thread_ts=thread_ts,
            **{
                "extracted": outcome.extracted,
                "captured": outcome.captured,
                "skipped_existing": outcome.skipped_existing,
                "dropped_unresolved": outcome.dropped_unresolved,
            },
        )
        return outcome

    async def _resolve_owner(self, slack_user_id: str) -> str | None:
        """Resolve a Slack user id → Neura ``users.id`` via ``user_identity_links``.

        Returns ``None`` (drop, never guess) when no verified link exists.
        """
        link = await self._identity.lookup_by_external(_SLACK_PROVIDER, slack_user_id)
        if not link:
            return None
        # Only honor a verified link — an unverified row is not a trusted owner.
        if link.get("verified_at") is None:
            return None
        user_id = link.get("user_id")
        return str(user_id) if user_id else None

    async def _existing_source_refs(self, owner_user_id: str) -> set[str]:
        """Owner-scoped set of every ``source_ref`` already captured for the owner.

        Read once per owner per run (not once per item), then folded forward with
        in-run writes — bounding the dedup scan. Walks the owner's own to-dos
        (including terminal ones, so a dismissed suggestion still suppresses a
        re-capture) and their provenance rows. Owner-scoped end-to-end —
        :meth:`TodoRepository.list_todos` and :meth:`TodoRepository.list_sources`
        both gate on ``owner_user_id`` — so one user can never see or dedup
        against another user's sources.
        """
        refs: set[str] = set()
        todos = await self._todos.list_todos(owner_user_id=owner_user_id, include_terminal=True)
        for todo in todos:
            todo_id = todo.get("id")
            if not todo_id:
                continue
            sources = await self._todos.list_sources(todo_id, owner_user_id=owner_user_id)
            for src in sources:
                ref = src.get("source_ref")
                if ref:
                    refs.add(ref)
        return refs
