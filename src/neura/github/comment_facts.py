"""Derive ``github_pr_comment_facts`` rows (Project 033, spec §4).

Two halves:

* :func:`detect_addressed` — pure. Decides whether a review comment was
  addressed and records *which* evidence said so. Evidence tokens:

  ``resolved``          thread ``is_resolved`` (GraphQL)
  ``outdated``          thread ``is_outdated`` (GraphQL) — the anchored
                        lines changed after the comment
  ``commit_touch``      a later PR commit's diff touched ``path`` within
                        ±:data:`LINE_WINDOW` of the anchor line
  ``reply``             a later reply in the thread *affirms* completion:
                        a sentence containing ``done|fixed|updated|addressed``
                        that is not a question and has no negation / future
                        marker in the preceding words (see
                        :func:`reply_says_addressed`)
  ``later_commit_unverified``
                        informational only, NOT counted: later PR commits
                        exist but no diff was available to check the lines
  ``no_thread_state``   informational: GraphQL state never synced
                        (``is_resolved`` / ``is_outdated`` both NULL)

  ``addressed`` is NULL (not applicable) for everything but anchored
  ``review_comment`` roots classified as actionable feedback.

* :class:`CommentFactsDeriver` — I/O. Classifies a persisted comment row,
  gathers its thread context and later commits, and upserts the fact row.
  Wired into :class:`GitHubPRCommentRepository` so every comment upsert
  (REST sync, webhook) derives its fact, and reused by
  ``scripts/backfill_comment_facts.py``.

Commit diffs are not stored locally (``github_pr_commits`` holds SHAs and
timestamps only), so ``commit_touch`` fires only when a caller supplies a
``touched_lines`` lookup. Without one the detector falls back to
``resolved`` / ``outdated`` / ``reply``, and records
``later_commit_unverified`` so the gap is visible per row.
"""

from __future__ import annotations

import re
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

import structlog

from neura.github.comment_classifier import (
    Classification,
    CommentInput,
    classify_comment,
    clean_body,
)

logger = structlog.get_logger(__name__)

LINE_WINDOW = 10

#: Classes for which "addressed" is meaningful (actionable feedback).
ACTIONABLE_CLASSES: frozenset[str] = frozenset(
    {"spec_mismatch", "defect", "missing_tests", "design", "docs", "nit", "question", "other"}
)

_DONE_WORDS = frozenset({"done", "fixed", "updated", "addressed"})
#: Words in the few tokens before a completion word that cancel it: negation
#: ("not fixed", "hasn't been fixed") and future / conditional intent
#: ("will be fixed", "going to be addressed", "once it's updated").
_CANCEL_WORDS = frozenset(
    {
        "not", "no", "never", "nothing", "neither", "nor", "without", "cannot",
        "yet", "dont", "doesnt", "didnt", "isnt", "hasnt", "havent", "wasnt",
        "werent", "arent", "wont", "cant", "couldnt", "shouldnt", "wouldnt", "aint",
        "will", "would", "should", "shall", "going", "gonna", "need", "needs",
        "to", "once", "if", "when", "until", "unless", "after", "later", "todo",
    }
)  # fmt: skip
#: A sentence opening with an auxiliary is a question even without "?".
_QUESTION_OPENERS = frozenset(
    {
        "is", "are", "was", "were", "has", "have", "had", "did", "does", "do",
        "can", "could", "should", "would", "will", "shall", "may", "might",
    }
)  # fmt: skip
_NEGATION_WINDOW = 5
_SENTENCE_RE = re.compile(r"[^.!?\n;]+[.!?\n;]*")
_WORD_RE = re.compile(r"[a-z]+(?:'[a-z]+)*")

#: Async lookup: (commit_sha, path) -> list of (start, end) new-file line
#: ranges the commit touched, or None when the diff is unavailable.
TouchedLines = Callable[[str, str], Awaitable[list[tuple[int, int]] | None]]


@dataclass(frozen=True)
class AddressedResult:
    addressed: bool | None
    evidence: tuple[str, ...]


def _is_cancel(word: str) -> bool:
    return (
        word in _CANCEL_WORDS
        or word.endswith("n't")
        or word.endswith("'ll")
        or word.replace("'", "") in _CANCEL_WORDS
    )


def _sentence_affirms(sentence: str) -> bool:
    if sentence.rstrip().endswith("?"):
        return False
    words = _WORD_RE.findall(sentence)
    if not words or words[0] in _QUESTION_OPENERS:
        return False
    for i, word in enumerate(words):
        if word not in _DONE_WORDS:
            continue
        window = words[max(0, i - _NEGATION_WINDOW) : i]
        if not any(_is_cancel(w) for w in window):
            return True
    return False


def reply_says_addressed(body: str | None) -> bool:
    """Whether a reply affirmatively states the feedback was dealt with.

    Needs one sentence that contains a completion word, is not a question
    (trailing ``?`` or an auxiliary opener: "Is this fixed?", "Has it been
    addressed"), and has no negation or future marker in the
    :data:`_NEGATION_WINDOW` words before the completion word ("This hasn't
    been fixed.", "not fixed yet", "will be addressed in a follow-up").
    """
    text = clean_body(body).lower().replace("\u2019", "'")
    return any(_sentence_affirms(m.group(0)) for m in _SENTENCE_RE.finditer(text))


def ranges_touch(ranges: Sequence[tuple[int, int]], line: int, window: int = LINE_WINDOW) -> bool:
    lo, hi = line - window, line + window
    return any(start <= hi and end >= lo for start, end in ranges)


def parse_patch_ranges(patch: str) -> list[tuple[int, int]]:
    """New-file line ranges from a unified diff's ``@@`` hunk headers."""
    out: list[tuple[int, int]] = []
    for m in re.finditer(r"^@@ -\d+(?:,\d+)? \+(\d+)(?:,(\d+))? @@", patch, re.M):
        start = int(m.group(1))
        length = int(m.group(2)) if m.group(2) is not None else 1
        out.append((start, start + max(length, 1) - 1))
    return out


def detect_addressed(
    *,
    kind: str,
    comment_class: str,
    is_root: bool,
    is_resolved: bool | None,
    is_outdated: bool | None,
    reply_bodies: Sequence[str],
    later_commit_count: int,
    commit_touch: bool | None,
) -> AddressedResult:
    """Pure addressed decision. ``commit_touch`` None = diffs unavailable."""
    if kind != "review_comment" or not is_root or comment_class not in ACTIONABLE_CLASSES:
        return AddressedResult(None, ())
    evidence: list[str] = []
    if is_resolved:
        evidence.append("resolved")
    if is_outdated:
        evidence.append("outdated")
    if commit_touch:
        evidence.append("commit_touch")
    if any(reply_says_addressed(b) for b in reply_bodies):
        evidence.append("reply")
    addressed = bool(evidence)
    if commit_touch is None and later_commit_count > 0:
        evidence.append("later_commit_unverified")
    if is_resolved is None and is_outdated is None:
        evidence.append("no_thread_state")
    return AddressedResult(addressed, tuple(evidence))


def _as_dt(value: Any) -> datetime | None:
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=UTC)
    if isinstance(value, str) and value:
        try:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return None
        return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)
    return None


class CommentFactsDeriver:
    """Classify a persisted comment row and upsert its fact row."""

    def __init__(self, facts_repo: Any, *, touched_lines: TouchedLines | None = None) -> None:
        self._facts = facts_repo
        self._touched_lines = touched_lines

    async def derive(self, comment: dict[str, Any]) -> dict[str, Any] | None:
        """Derive + persist the fact for one ``github_pr_comments`` row."""
        comment_id = comment.get("id")
        pr_id = comment.get("pr_id")
        if not comment_id or not pr_id:
            return None
        ctx = await self._facts.load_context(comment_id)
        if ctx is None:
            return None
        cls = classify_comment(
            CommentInput(
                body=ctx.get("body"),
                kind=ctx.get("kind") or "",
                reviewer_kind=ctx.get("reviewer_kind") or "unknown",
                author_login=ctx.get("author_login"),
                is_bot=bool(ctx.get("is_bot")),
                state=ctx.get("state"),
                path=ctx.get("path"),
                line=ctx.get("line"),
                in_reply_to_id=ctx.get("in_reply_to_id"),
                pr_author_login=ctx.get("pr_author_login"),
            )
        )
        addressed = await self._addressed(ctx, cls)
        return await self._facts.upsert(
            comment_id=comment_id,
            pr_id=pr_id,
            comment_class=cls.comment_class,
            rule_id=cls.rule_id,
            rule_version=cls.rule_version,
            has_suggestion=cls.has_suggestion,
            is_bot=bool(ctx.get("is_bot")),
            reviewer_kind=ctx.get("reviewer_kind") or "unknown",
            addressed=addressed.addressed,
            addressed_evidence=list(addressed.evidence),
        )

    async def _addressed(self, ctx: dict[str, Any], cls: Classification) -> AddressedResult:
        kind = ctx.get("kind") or ""
        is_root = ctx.get("in_reply_to_id") is None
        if kind != "review_comment" or not is_root:
            return AddressedResult(None, ())
        created = _as_dt(ctx.get("created_at_remote"))
        replies = [
            r.get("body") or ""
            for r in ctx.get("replies") or []
            if created is None or (_as_dt(r.get("created_at_remote")) or created) >= created
        ]
        later = [
            c
            for c in ctx.get("commits") or []
            if created is not None
            and (_as_dt(c.get("committed_at")) or _as_dt(c.get("authored_at")) or created) > created
            and c.get("sha") not in {ctx.get("original_commit_id")}
        ]
        commit_touch = await self._commit_touch(ctx, later)
        return detect_addressed(
            kind=kind,
            comment_class=cls.comment_class,
            is_root=is_root,
            is_resolved=ctx.get("is_resolved"),
            is_outdated=ctx.get("is_outdated"),
            reply_bodies=replies,
            later_commit_count=len(later),
            commit_touch=commit_touch,
        )

    async def _commit_touch(self, ctx: dict[str, Any], later: list[dict[str, Any]]) -> bool | None:
        path = ctx.get("path")
        line = ctx.get("original_line") or ctx.get("line")
        if self._touched_lines is None or not path or not line or not later:
            return None
        any_known = False
        for commit in later:
            ranges = await self._touched_lines(commit["sha"], path)
            if ranges is None:
                continue
            any_known = True
            if ranges_touch(ranges, int(line)):
                return True
        return False if any_known else None

    async def safe_derive(self, comment: dict[str, Any]) -> None:
        """Derive, never raise — the comment write must not fail on facts."""
        try:
            await self.derive(comment)
            parent = comment.get("in_reply_to_id")
            if parent and comment.get("kind") == "review_comment":
                # A new reply can flip its thread root to addressed.
                for root in await self._facts.find_roots(comment.get("pr_id"), parent):
                    await self.derive(root)
        except Exception:  # noqa: BLE001 — facts are derived, best-effort
            logger.warning(
                "github.comment_facts_derive_failed",
                comment_id=comment.get("id"),
                exc_info=True,
            )
