"""Derive ``github_pr_comment_facts`` rows (Project 033, spec §4).

Two halves:

* :func:`detect_addressed` — pure. Decides whether a review comment was
  addressed and records *which* evidence said so. Evidence tokens:

  ``resolved``          thread ``is_resolved`` (GraphQL)
  ``outdated``          thread ``is_outdated`` (GraphQL) — the anchored
                        lines changed after the comment
  ``commit_touch``      a later PR commit's diff touched ``path`` within
                        ±:data:`LINE_WINDOW` of the anchor line
  ``reply``             a later reply in the thread matches
                        ``done|fixed|updated|addressed`` (not negated)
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

_REPLY_DONE_RE = re.compile(r"\b(done|fixed|updated|addressed)\b")
_REPLY_NEGATED_RE = re.compile(
    r"\b(not|n't|never|yet to be|will be|to be)\s+(yet\s+)?(been\s+)?"
    r"(done|fixed|updated|addressed)\b"
)

#: Async lookup: (commit_sha, path) -> list of (start, end) new-file line
#: ranges the commit touched, or None when the diff is unavailable.
TouchedLines = Callable[[str, str], Awaitable[list[tuple[int, int]] | None]]


@dataclass(frozen=True)
class AddressedResult:
    addressed: bool | None
    evidence: tuple[str, ...]


def reply_says_addressed(body: str | None) -> bool:
    text = clean_body(body).lower()
    if not _REPLY_DONE_RE.search(text):
        return False
    return bool(_REPLY_DONE_RE.search(_REPLY_NEGATED_RE.sub(" ", text)))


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
