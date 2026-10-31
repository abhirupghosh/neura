"""Status bridge: map review inbox events and verifier verdicts onto the D12 status machine.

neura-review owns the rules (``neura_review.feedback.status``: who may clear a blocking
finding, what a reply or a thread resolve does). This module only translates:

* a ``review_findings`` row into a ``FindingState``;
* a ``review_inbox`` row (``thread_reply``, ``thread_resolved``, ``thread_unresolved``) or a
  polled thread state into a feedback ``Event`` with the right ``Actor``;
* the resulting ``Transition`` into a :class:`StatusChange` the store writes (status columns,
  ``disputed_by_human``, one ``review_finding_events`` row).

Rules kept here (LIVE-CONTRACT 3.4, F4):

* our own comments (``neura[bot]`` or a ``neura-review:reply`` marker) never feed the
  machine; other bots feed it as ``ActorKind.BOT`` (no stance), coding agents as ``AGENT``;
* a human reply whose stance is ``dispute`` sets ``disputed_by_human``; nothing in this module
  clears it, so the verifier path can see a dispute even after the status moved on;
* a refused or no-op transition still records an event when it carries information (a reply
  stance, a verifier verdict), so the panel can show it, but never changes status.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from neura_review.feedback.classifier import LexiconClassifier
from neura_review.feedback.events import (
    SYSTEM,
    Actor,
    ActorKind,
    Event,
    FixVerified,
    ReplyPosted,
    Reraised,
    ThreadResolved,
    ThreadUnresolved,
)
from neura_review.feedback.lexicon import ReplyClass
from neura_review.feedback.status import (
    ClearancePolicy,
    FindingState,
    Status,
    StatusSource,
    Transition,
    apply,
)
from neura_review.feedback.text import claimed_fix_sha

from neura.github.reviewer_kind import _AI_REVIEWER_LOGINS, _CI_BOT_LOGINS, normalize_login

BOT_LOGIN = "neura"
OWN_LOGINS = frozenset({BOT_LOGIN, f"{BOT_LOGIN}[bot]"})
REPLY_MARKER = re.compile(r"<!--\s*neura-review:reply\b")
TRUSTED_ASSOCIATIONS = frozenset({"OWNER", "MEMBER", "COLLABORATOR"})
# Coding agents act for the PR author: they can argue, never clear (D12 ``AGENT``).
AGENT_LOGINS = frozenset({"devin-ai-integration", "copilot", "cursor", "codex", "claude"})
POLICY = ClearancePolicy(own_logins=OWN_LOGINS)

# review_findings.status_source (087) has no ``command``/``system``: a command that changed status
# without clearing is a GitHub comment (``reply``); engine bookkeeping is the review run.
_DB_SOURCE = {
    StatusSource.COMMAND: "reply",
    StatusSource.SYSTEM: "review_run",
}
_DB_SOURCES = frozenset(
    {
        "review_run",
        "verifier_recheck",
        "defend_withdraw",
        "maintainer_dismiss",
        "outdated",
        "resolved",
        "reply",
        "companion_ui",
    }
)
# The event row written for a status change, by target status.
_EVENT_FOR_STATUS = {
    Status.FIXED: "fixed",
    Status.DISMISSED: "dismissed",
    Status.DISPUTED: "disputed",
    Status.DEFENDED: "defended",
    Status.WITHDRAWN: "withdrawn",
    Status.DEFERRED: "deferred",
    Status.RESOLVED_UNCHANGED: "resolved_unchanged",
    Status.STALE: "stale",
    Status.SUPERSEDED: "superseded",
}

_classifier = LexiconClassifier()


def db_source(source: StatusSource | None) -> str | None:
    if source is None:
        return None
    value = _DB_SOURCE.get(source, source.value)
    return value if value in _DB_SOURCES else "review_run"


def is_own(login: str | None, body: str | None = None) -> bool:
    return normalize_login(login) == BOT_LOGIN or bool(body and REPLY_MARKER.search(body))


def actor_for(
    login: str | None,
    *,
    is_bot: bool = False,
    association: str | None = None,
    is_pr_author: bool = False,
    owns_authoring_agent: bool = False,
) -> Actor:
    """The D12 actor for a GitHub login."""
    norm = normalize_login(login) or "ghost"
    if norm == BOT_LOGIN:
        kind = ActorKind.BOT
    elif norm in AGENT_LOGINS:
        kind = ActorKind.AGENT
    elif is_bot or norm in _AI_REVIEWER_LOGINS or norm in _CI_BOT_LOGINS:
        kind = ActorKind.BOT
    else:
        kind = ActorKind.HUMAN
    return Actor(
        login=norm,
        kind=kind,
        is_pr_author=is_pr_author,
        has_write_access=(association or "").upper() in TRUSTED_ASSOCIATIONS,
        owns_authoring_agent=owns_authoring_agent,
    )


def actor_from_inbox(row: Mapping[str, Any]) -> Actor:
    return actor_for(
        row.get("actor_login"),
        is_bot=bool(row.get("actor_is_bot")),
        association=row.get("actor_association"),
        is_pr_author=bool(row.get("actor_is_pr_author")),
    )


def state_from_row(row: Mapping[str, Any]) -> FindingState:
    status = Status(row.get("status") or "open")
    raw_source = row.get("status_source")
    try:
        source = StatusSource(raw_source) if raw_source and raw_source != "review_run" else None
    except ValueError:
        source = None
    return FindingState(
        fingerprint=str(row["fingerprint"]),
        blocking=bool(row.get("blocking", True)),
        status=status,
        status_source=source,
        status_actor=row.get("status_actor"),
        status_reason=row.get("status_reason"),
        thread_resolved=status is Status.RESOLVED_UNCHANGED,
    )


def stance_of(body: str | None) -> ReplyClass | None:
    result = _classifier.classify(body or "")
    return result.cls if result is not None else None


def event_from_inbox(row: Mapping[str, Any]) -> Event | None:
    """The feedback event an inbox row carries; None for our own comments and unmapped kinds."""
    kind = row.get("kind")
    body = row.get("body")
    if is_own(row.get("actor_login"), body):
        return None
    actor = actor_from_inbox(row)
    at = str(row["created_at"]) if row.get("created_at") is not None else None
    if kind == "thread_resolved":
        return ThreadResolved(actor=actor, at=at)
    if kind == "thread_unresolved":
        return ThreadUnresolved(actor=actor, at=at)
    if kind == "thread_reply":
        stance = stance_of(body) if actor.kind in (ActorKind.HUMAN, ActorKind.AGENT) else None
        return ReplyPosted(
            actor=actor, body=body or "", stance=stance, claimed_sha=claimed_fix_sha(body), at=at
        )
    return None


@dataclass(frozen=True)
class StatusChange:
    """What one applied event means for the stored finding."""

    finding_id: str
    fingerprint: str
    from_status: str
    to_status: str
    accepted: bool
    event_kind: str | None
    """The ``review_finding_events.event`` to append (None: nothing worth recording)."""
    actor: str
    source: str | None = None
    reason: str | None = None
    disputed_by_human: bool = False
    """Set the sticky flag (only ever set, never cleared here)."""
    payload: dict[str, Any] = field(default_factory=dict)
    follow_ups: tuple[str, ...] = ()

    @property
    def changed(self) -> bool:
        return self.from_status != self.to_status


def _event_payload(event: Event, transition: Transition) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "bridge": "status_bridge.v1",
        "machine_event": type(event).__name__,
        "accepted": transition.accepted,
        "from": transition.from_status.value,
        "to": transition.to_status.value,
        "note": transition.note,
        "follow_ups": [f.value for f in transition.follow_ups],
        "actor_kind": event.actor.kind.value,
    }
    if isinstance(event, ReplyPosted):
        payload["stance"] = event.stance.value if event.stance else None
        if event.claimed_sha:
            payload["claimed_sha"] = event.claimed_sha
    if isinstance(event, FixVerified):
        payload.update(
            head_sha=event.head_sha,
            recheck_passed=event.recheck_passed,
            siblings_passed=event.siblings_passed,
            location=event.location.value,
        )
    return payload


def _event_kind(event: Event, transition: Transition) -> str | None:
    if transition.changed:
        if transition.to_status is Status.OPEN:
            return "unresolved" if isinstance(event, ThreadUnresolved) else "reopened"
        return _EVENT_FOR_STATUS.get(transition.to_status)
    if isinstance(event, FixVerified):
        if any(f.value == "sibling_finding" for f in transition.follow_ups):
            return "sibling_recheck"
        return "reseen"
    if isinstance(event, ReplyPosted) and event.actor.kind in (ActorKind.HUMAN, ActorKind.AGENT):
        return "replied"
    if isinstance(event, ThreadResolved | ThreadUnresolved):
        return "resolved" if isinstance(event, ThreadResolved) else "unresolved"
    return None


def bridge(
    row: Mapping[str, Any], event: Event, *, policy: ClearancePolicy = POLICY
) -> StatusChange:
    """Apply one event to a stored finding and say what to write."""
    state = state_from_row(row)
    after = apply(state, event, policy)
    transition = after.history[-1]
    disputed = (
        isinstance(event, ReplyPosted)
        and event.actor.kind is ActorKind.HUMAN
        and event.stance is ReplyClass.DISPUTE
    )
    return StatusChange(
        finding_id=str(row["id"]),
        fingerprint=state.fingerprint,
        from_status=state.status.value,
        to_status=after.status.value,
        accepted=transition.accepted,
        event_kind=_event_kind(event, transition),
        actor=event.actor.login,
        source=db_source(after.status_source) if transition.changed else None,
        reason=(after.status_reason or "")[:2000] or None if transition.changed else None,
        disputed_by_human=disputed,
        payload=_event_payload(event, transition),
        follow_ups=tuple(f.value for f in transition.follow_ups),
    )


def reraise(row: Mapping[str, Any], reason: str) -> StatusChange:
    """A regression at a new head reopens a finding the verifier had marked fixed."""
    return bridge(row, Reraised(actor=SYSTEM, reason=reason))


def human_dispute_active(row: Mapping[str, Any], replies: Sequence[Mapping[str, Any]] = ()) -> bool:
    """F4: is a human disputing this finding right now?

    True when the sticky ``disputed_by_human`` flag is set, the status is ``disputed``, or the
    latest human reply in the thread reads as a dispute. ``replies`` are inbox rows, oldest first.
    """
    if row.get("disputed_by_human") or row.get("status") == Status.DISPUTED.value:
        return True
    for reply in reversed(list(replies)):
        if is_own(reply.get("actor_login"), reply.get("body")):
            continue
        actor = actor_from_inbox(reply)
        if actor.kind is not ActorKind.HUMAN:
            continue
        return stance_of(reply.get("body")) is ReplyClass.DISPUTE
    return False


# ------------------------------------------------------------------------- polled threads


@dataclass(frozen=True)
class ThreadState:
    """One GraphQL ``ReviewThread`` as far as the status machine cares."""

    thread_id: str
    is_resolved: bool
    resolved_by: str | None
    comment_ids: tuple[int, ...] = ()

    @classmethod
    def from_graphql(cls, node: Mapping[str, Any]) -> ThreadState:
        comments = ((node.get("comments") or {}).get("nodes")) or []
        return cls(
            thread_id=str(node.get("id") or ""),
            is_resolved=bool(node.get("isResolved")),
            resolved_by=((node.get("resolvedBy") or {}).get("login")),
            comment_ids=tuple(
                int(c["databaseId"]) for c in comments if c.get("databaseId") is not None
            ),
        )


def match_thread(row: Mapping[str, Any], threads: Iterable[ThreadState]) -> ThreadState | None:
    """The thread of a finding: by stored thread id, else by the stored root comment id."""
    tid, cid = row.get("github_thread_id"), row.get("github_comment_id")
    for t in threads:
        if tid and t.thread_id == tid:
            return t
    for t in threads:
        if cid is not None and int(cid) in t.comment_ids:
            return t
    return None


def event_from_thread(row: Mapping[str, Any], thread: ThreadState) -> Event | None:
    """The resolve or unresolve the poll observed, if the stored state disagrees with GitHub.

    Until ``pull_request_review_thread`` events arrive, this is how a human resolve is seen. A
    resolve by our own bot is the verifier path's own action and is not fed back.
    """
    status = row.get("status")
    if thread.is_resolved and status == Status.OPEN.value and not is_own(thread.resolved_by):
        return ThreadResolved(actor=actor_for(thread.resolved_by))
    if not thread.is_resolved and status == Status.RESOLVED_UNCHANGED.value:
        return ThreadUnresolved(actor=actor_for(None))
    return None
