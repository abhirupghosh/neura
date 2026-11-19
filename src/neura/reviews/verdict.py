"""Merge verdict for a reviewed PR: the backend twin of ``frontend/src/lib/reviews/verdict.ts``.

One place on the server derives the verdict (the review MCP reads it from here). The rule is the
Reviews UI's, case for case, and both sides run the same fixtures
(``frontend/src/lib/reviews/__fixtures__/verdict-cases.json``) so they cannot drift apart:

* ``reviewing``: a review job is live, or the latest run is queued or running;
* ``stale``: the PR head moved past the commit the latest run reviewed;
* ``unreviewed``: nothing ever finished, or the latest run did not finish (failed, cancelled);
* ``blocked``: an unresolved blocking finding, a confidence score below 4, or a finished run
  without a score;
* ``ready``: the latest run finished on the current head with a score of at least 4 and no open
  blocking finding.

Pure: no I/O, no clock.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any, Literal

VerdictKind = Literal["blocked", "ready", "reviewing", "stale", "unreviewed"]
VERDICT_KINDS: tuple[str, ...] = ("blocked", "ready", "reviewing", "stale", "unreviewed")

SEVERITIES: tuple[str, ...] = ("P0", "P1", "P2", "P3")
READY_MIN_SCORE = 4
"""A score below this blocks the merge even with no open blocking finding."""

ACTIVE_RUN_STATUSES = frozenset({"queued", "running"})
FINISHED_RUN_STATUSES = frozenset({"completed", "degraded"})
ACTIVE_JOB_STATUSES = frozenset({"pending", "claimed", "running"})
UNRESOLVED_STATUSES = frozenset({"open", "disputed"})
"""The backend's ``UNRESOLVED_FINDING_STATUSES`` (``review_repo``)."""


def empty_counts() -> dict[str, int]:
    return dict.fromkeys(SEVERITIES, 0)


@dataclass(frozen=True)
class VerdictInput:
    run_status: str | None
    job_active: bool
    score: int | None
    open_counts: Mapping[str, int] = field(default_factory=empty_counts)
    open_total: int = 0
    blocking_count: int = 0
    review_count: int = 0
    run_status_reason: str | None = None
    run_head_sha: str | None = None
    """Head the latest run reviewed."""
    pr_head_sha: str | None = None
    """The PR's current head (GitHub cache); unknown means "assume current"."""


@dataclass(frozen=True)
class Verdict:
    kind: VerdictKind
    label: str
    """Header label: "Blocked", "Ready to merge", "Reviewing", "Not reviewed", "Stale"."""
    short: str
    """Short status for a list row: "Issues to fix", "Low confidence", ..."""
    reason: str
    """One line: "confidence 3/5 · 7 open issues (P1 ×6, P2 ×1) · reviewed 5 times"."""

    def to_dict(self) -> dict[str, str]:
        return {"state": self.kind, "label": self.label, "short": self.short, "reason": self.reason}


def is_unresolved(status: str | None) -> bool:
    return status in UNRESOLVED_STATUSES


def head_moved(run_head_sha: str | None, pr_head_sha: str | None) -> bool:
    """True when the PR's head has moved past the commit its latest run reviewed."""
    return bool(run_head_sha and pr_head_sha and run_head_sha.lower() != pr_head_sha.lower())


def severity_breakdown(counts: Mapping[str, int]) -> str:
    """ "P1 ×6, P2 ×1" for the non-zero severities, most severe first."""
    return ", ".join(f"{s} ×{counts.get(s, 0)}" for s in SEVERITIES if counts.get(s, 0) > 0)


def _plural(n: int, one: str, many: str | None = None) -> str:
    return f"{n} {one if n == 1 else (many or one + 's')}"


def verdict_reason(v: VerdictInput) -> str:
    parts: list[str] = []
    if v.score is not None:
        parts.append(f"confidence {v.score}/5")
    if v.open_total > 0:
        breakdown = severity_breakdown(v.open_counts)
        suffix = f" ({breakdown})" if breakdown else ""
        parts.append(f"{_plural(v.open_total, 'open issue')}{suffix}")
    elif v.review_count > 0:
        parts.append("0 open issues")
    if v.review_count > 0:
        parts.append(f"reviewed {_plural(v.review_count, 'time')}")
    if v.run_status == "degraded":
        parts.append("partial review")
    return " · ".join(parts)


def derive_verdict(v: VerdictInput) -> Verdict:
    """The same decision, in the same order, as ``deriveVerdict`` in ``verdict.ts``."""
    reason = verdict_reason(v)
    if v.job_active or (v.run_status is not None and v.run_status in ACTIVE_RUN_STATUSES):
        return Verdict("reviewing", "Reviewing", "Reviewing", reason)
    if head_moved(v.run_head_sha, v.pr_head_sha):
        assert v.run_head_sha is not None and v.pr_head_sha is not None
        moved = f"head moved past the reviewed {v.run_head_sha[:7]} to {v.pr_head_sha[:7]}"
        return Verdict("stale", "Stale", "Stale review", f"{moved} · {reason}" if reason else moved)
    finished = v.run_status is not None and v.run_status in FINISHED_RUN_STATUSES
    if not finished and v.review_count == 0 and v.open_total == 0:
        why = v.run_status_reason or v.run_status or "no review yet"
        return Verdict("unreviewed", "Not reviewed", "Not reviewed", why)
    if v.blocking_count > 0:
        return Verdict("blocked", "Blocked", "Issues to fix", reason)
    if v.score is not None and v.score < READY_MIN_SCORE:
        return Verdict("blocked", "Blocked", "Low confidence", reason)
    if v.score is None and finished:
        return Verdict("blocked", "Blocked", "No confidence score", reason)
    if not finished:
        why = v.run_status_reason or v.run_status or "no review yet"
        short = "Review failed" if v.run_status == "failed" else "Not reviewed"
        return Verdict("unreviewed", short, short, f"{why} · {reason}" if reason else why)
    return Verdict("ready", "Ready to merge", "Ready to merge", reason)


def _int(value: Any) -> int:
    return int(value or 0)


def input_from_inbox_row(row: Mapping[str, Any]) -> VerdictInput:
    """From one ``review_repo.inbox_query`` row (``verdictInputFromInbox`` in the UI)."""
    counts = {s: _int(row.get(f"open_{s.lower()}")) for s in SEVERITIES}
    score = row.get("confidence_score")
    return VerdictInput(
        run_status=row.get("run_status"),
        run_status_reason=row.get("run_status_reason"),
        job_active=bool(row.get("job_active")),
        score=None if score is None else int(score),
        open_counts=counts,
        open_total=_int(row.get("open_total")),
        blocking_count=_int(row.get("blocking_open")),
        review_count=_int(row.get("review_count")),
        run_head_sha=row.get("head_sha"),
        pr_head_sha=row.get("pr_head_sha") or None,
    )


def input_from_panel(panel: Any) -> VerdictInput:
    """From an ``api_reviews_panel.ReviewPanelResponse`` (``verdictInputFromPanel``)."""
    counts = empty_counts()
    total = blocking = 0
    for f in panel.findings:
        if not is_unresolved(f.status):
            continue
        total += 1
        if f.blocking:
            blocking += 1
        if f.severity in counts:
            counts[f.severity] += 1
    run = panel.run
    return VerdictInput(
        run_status=run.status if run else None,
        run_status_reason=run.status_reason if run else None,
        job_active=any(j.kind == "review" and j.status in ACTIVE_JOB_STATUSES for j in panel.jobs),
        score=run.score if run else None,
        open_counts=counts,
        open_total=total,
        blocking_count=blocking,
        review_count=panel.review_count or 0,
        run_head_sha=run.head_sha if run else None,
        pr_head_sha=panel.pr.head_sha if panel.pr else None,
    )


__all__ = [
    "READY_MIN_SCORE",
    "VERDICT_KINDS",
    "Verdict",
    "VerdictInput",
    "derive_verdict",
    "head_moved",
    "input_from_inbox_row",
    "input_from_panel",
    "severity_breakdown",
]
