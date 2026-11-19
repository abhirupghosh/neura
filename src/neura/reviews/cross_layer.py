"""Findings a stacked child's review raises on its parent's code (owner decision 4 of 2026-11-16).

A child PR's review reads the parent's code as context and sometimes reports on it: the anchor
is a line of the parent's diff, or the finding is anchored off the child's diff with ``code``
evidence pointing into the parent's diff (rooted there). Such a finding cannot be posted inline
on the child (the line is not in its diff), and it belongs to the parent's author.

* **Which findings.** A RIGHT-side finding whose anchor does not touch the child's diff, and
  whose anchor (else the first ``code`` evidence span in this repo) maps unchanged from the
  child's head to the parent's head (:func:`neura.reviews.combine.shift_span` over
  ``git diff child parent``) onto lines inside the parent's diff, with the anchored code still
  there. A finding anchored in the child's diff stays the child's, whatever its evidence.
* **Open parent.** The finding is re-anchored on the parent's head and posted on the parent PR
  with the poster (posting flags, the loop guard of our own comments and fingerprint dedupe
  apply): one new run on the parent carries the parent's latest review document (findings a
  human or the verifier closed are left out, so none is reopened) plus the new findings, and is
  published without a check run. A fingerprint the parent already has is not posted again. The
  child's summary gets one line per finding pointing at the parent PR.
* **Fallback.** When the parent has merged or is closed, has no review at its current head, has
  a job queued or running or a run waiting for review, changed during the child's review, or
  nothing was published (posting off), the finding stays in the child's summary only (never
  inline on the child), with the reason. Posts onto one parent are serialized (a Postgres
  advisory lock), so sibling children never post the same fingerprint twice.
* **Repair.** A finding that was saved on the parent but not posted is taken out of the
  parent's newest run again (a repaired run). While a review of the parent is queued or running
  that repair waits (its ingest would fulfil the queued run): the run is marked
  ``cross_layer_repair_pending`` and :func:`resume_repair` applies it once no review is pending,
  after the parent's review job ends, or before the next post onto the parent.
* **Forks.** A PR from another repository that shares a branch name is never a parent, and a
  closed PR counts as the merged parent only when it was ours and closed after the child's first
  review.

The parent is the open PR below the child in :mod:`neura.github.stack` (cached by
:mod:`neura.reviews.stack_policy`), else, for a merged or closed parent, the newest ``pr_closed``
event whose head branch is the child's base branch. ``REVIEW_CROSS_LAYER=off`` turns this off.
"""

from __future__ import annotations

import asyncio
import copy
import os
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import structlog

from neura.db.models.review import REOPENABLE_STATUSES
from neura.reviews.combine import append_note, git_delta, git_reader, shift_span
from neura.reviews.fingerprint import fingerprint, normalize_code
from neura.reviews.rebase import doc_statuses, has_commit
from neura.reviews.render_bridge import CLEARED_STATUSES

log = structlog.get_logger(__name__)

_OFF = frozenset({"off", "0", "false", "no", "disabled"})
REVIEWED = frozenset({"completed", "degraded"})
OPEN_ON_PARENT = frozenset({"open", "disputed", "defended"})
CLOSED_STATUSES = REOPENABLE_STATUSES | CLEARED_STATUSES
"""Parent findings left out of a cross-layer document: one that would reopen on ingest, and
one the parent's summary no longer shows as open (dismissed, deferred, ...)."""
MAX_LISTED = 30
REPAIR_PENDING = "cross_layer_repair_pending"
"""``post_error.reason`` of a parent run whose repair waits for the parent's pending review."""


def enabled(env: Mapping[str, str] | None = None) -> bool:
    env = os.environ if env is None else env
    return env.get("REVIEW_CROSS_LAYER", "on").strip().lower() not in _OFF


@dataclass
class ParentLayer:
    number: int
    state: str
    """``open``, ``merged`` or ``closed``."""
    head_sha: str
    base_sha: str
    html_url: str = ""
    run_id: str | None = None
    """The parent's latest reviewed run at ``head_sha`` (what a post builds on)."""
    blocked: str | None = None
    """Why nothing can be posted on the parent (None: it can)."""
    latest_run_id: str | None = field(default=None, compare=False)
    """Set right before posting: the parent's newest reviewed run at ``head_sha``."""

    @property
    def refs(self) -> tuple[str, ...]:
        return tuple(r for r in (self.head_sha, self.base_sha) if r)

    def record(self) -> dict[str, Any]:
        return {"parent": self.number, "parent_state": self.state, "blocked": self.blocked}


@dataclass(frozen=True)
class Placement:
    index: int
    """Position of the finding in the child's document."""
    finding: dict[str, Any]
    """The finding re-anchored on the parent's head."""
    how: str
    """``anchored`` (its anchor is in the parent's diff) or ``rooted`` (its evidence is)."""


# ----------------------------------------------------------------- the parent


async def _latest_reviewed(ctx: Any, pr: int) -> Mapping[str, Any] | None:
    repo = getattr(ctx, "review_repo", None)
    if repo is None or not hasattr(repo, "list_runs"):
        return None
    runs = await repo.list_runs(repo=ctx.job["repo"], pr_number=pr, tenant_id=ctx.tenant_id)
    return next((r for r in runs if r.get("status") in REVIEWED), None)


async def plan(ctx: Any) -> ParentLayer | None:
    """The child's parent layer, or None (no parent, stack unknown, or turned off)."""
    if not enabled() or ctx.installation_id is None:
        return None
    resolver = getattr(ctx.runner, "stack_resolver", None)
    if resolver is None:
        return None
    from neura.reviews.review_policy import ensemble_bases
    from neura.reviews.stack_policy import current_entry, long_lived, parent_entry, stack_roots

    repo, pr = ctx.job["repo"], int(ctx.job["pr_number"])
    bases = ensemble_bases()
    own = getattr(ctx.jobs_repo, "pr_base_ref", None)
    try:
        own_base = await own(repo, pr, tenant_id=ctx.tenant_id) if callable(own) else None
    except Exception:  # unknown here: the stack below decides
        own_base = None
    if long_lived(own_base):
        return None  # on a long-lived branch: no parent layer, and no GitHub call
    resolution = await resolver.resolve(ctx.installation_id, repo, pr)
    if resolution is None:
        return None
    current = current_entry(resolution)
    if current is None or current.base_ref in stack_roots(resolution, bases):
        # A PR on a long-lived branch (staging, the default branch) has no parent layer, even
        # while a release PR from that branch is open or merged.
        return None
    parent = parent_entry(resolution, bases, repo)
    if parent is not None:
        if not (parent.head_sha and parent.base_sha):
            return None
        reviewed = await _latest_reviewed(ctx, parent.number)
        blocked = None
        if reviewed is None or reviewed.get("head_sha") != parent.head_sha:
            blocked = "parent_not_reviewed_at_head"
        elif await _parent_busy(ctx, parent.number):
            blocked = "parent_job_running"
        elif not ctx.posting:
            blocked = "posting_disabled"
        return ParentLayer(
            number=parent.number,
            state="open",
            head_sha=parent.head_sha,
            base_sha=parent.base_sha,
            html_url=parent.html_url,
            run_id=str(reviewed["id"]) if reviewed is not None and not blocked else None,
            blocked=blocked,
        )
    lookup = getattr(ctx.jobs_repo, "closed_pr_for_branch", None)
    if not current.base_ref or not callable(lookup):
        return None
    # Same repository only (never a fork), and closed after this PR was first reviewed, so an
    # old PR that reused the branch name is not taken for the merged parent.
    closed = await lookup(
        repo,
        current.base_ref,
        head_repo=repo,
        closed_after=await _first_reviewed_at(ctx, pr),
        tenant_id=ctx.tenant_id,
    )
    if not closed or int(closed.get("pr_number") or 0) in (0, pr):
        return None
    number = int(closed["pr_number"])
    reviewed = await _latest_reviewed(ctx, number)
    if reviewed is None or not reviewed.get("base_sha"):
        return None
    merged = bool((closed.get("payload") or {}).get("merged"))
    state = "merged" if merged else "closed"
    return ParentLayer(
        number=number,
        state=state,
        head_sha=str(closed.get("head_sha") or reviewed["head_sha"]),
        base_sha=str(reviewed["base_sha"]),
        blocked=f"parent_{state}",
    )


async def _first_reviewed_at(ctx: Any, pr: int) -> Any:
    repo = getattr(ctx, "review_repo", None)
    if repo is None or not hasattr(repo, "list_runs"):
        return None
    runs = await repo.list_runs(repo=ctx.job["repo"], pr_number=pr, tenant_id=ctx.tenant_id)
    stamps = [r.get("created_at") for r in runs if r.get("created_at") is not None]
    return min(stamps) if stamps else None


async def _review_pending(ctx: Any, pr: int) -> bool:
    """A review job of the parent queued, claimed or running, or a run waiting for its review.

    Only those ingest a new parent run (a reply or recheck never does): a repair waits for them.
    """
    jobs = ctx.jobs_repo
    busy = getattr(jobs, "parent_busy", None)
    if callable(busy):
        return bool(await busy(ctx.job["repo"], pr, kinds=("review",), tenant_id=ctx.tenant_id))
    live = getattr(jobs, "has_live_job", None)
    return bool(
        callable(live)
        and await live(ctx.job["repo"], pr, kinds=("review",), tenant_id=ctx.tenant_id)
    )


async def _parent_busy(ctx: Any, pr: int) -> bool:
    """A queued, claimed or running job, or a run waiting for its review, on the parent."""
    jobs = ctx.jobs_repo
    busy = getattr(jobs, "parent_busy", None)
    if callable(busy):
        return bool(await busy(ctx.job["repo"], pr, tenant_id=ctx.tenant_id))
    live = getattr(jobs, "has_live_job", None)
    return bool(callable(live) and await live(ctx.job["repo"], pr, tenant_id=ctx.tenant_id))


# ----------------------------------------------------------------- classification (git)


def _overlaps(lines: frozenset[int], start: int, end: int) -> bool:
    return any(n in lines for n in range(start, end + 1))


def _diff_lines(mirror: Path, base: str, head: str) -> dict[str, frozenset[int]]:
    from neura.reviews.conversation import diff_lines

    return diff_lines(mirror, base, head)


def classify(
    mirror: Path,
    findings: Sequence[Mapping[str, Any]],
    *,
    repo: str,
    child_base: str,
    child_head: str,
    parent: ParentLayer,
) -> list[Placement]:
    """The child's findings that belong on the parent's diff (see the module docstring)."""
    if not findings:
        return []
    for sha in (child_base, child_head, parent.base_sha, parent.head_sha):
        if not has_commit(mirror, sha):
            log.info("reviews.cross_layer_commit_missing", sha=sha, parent=parent.number)
            return []
    child_lines = _diff_lines(mirror, child_base, child_head)
    parent_lines = _diff_lines(mirror, parent.base_sha, parent.head_sha)
    if not parent_lines:
        return []
    delta = git_delta(mirror, child_head, parent.head_sha)
    read = git_reader(mirror, parent.head_sha)

    def onto_parent(path: str, start: int, end: int, code: str) -> tuple[int, int] | None:
        fd = delta.get(path)
        if fd is not None and (fd.deleted or fd.renamed):
            return None
        span = shift_span(start, end, fd) if fd is not None else (start, end)
        if span is None:
            return None  # the child changed these lines: they are the child's code
        lines = parent_lines.get(path, frozenset())
        if not all(n in lines for n in range(span[0], span[1] + 1)):
            return None
        text = read(path)
        if text is None:
            return None
        rows = text.splitlines()
        if span[1] > len(rows):
            return None
        want = normalize_code(code)
        window = normalize_code("\n".join(rows[span[0] - 1 : span[1]]))
        if want and want not in window and window not in want:
            return None
        return span

    out: list[Placement] = []
    for i, f in enumerate(findings):
        anchor = f.get("anchor") or {}
        path, start, end = anchor.get("path"), anchor.get("start_line"), anchor.get("end_line")
        if anchor.get("side") == "LEFT" or not isinstance(path, str):
            continue
        if not isinstance(start, int) or not isinstance(end, int):
            continue
        if _overlaps(child_lines.get(path, frozenset()), start, end):
            continue
        span = onto_parent(path, start, end, str(anchor.get("existing_code") or ""))
        if span is not None:
            moved = copy.deepcopy(dict(f))
            moved["anchor"] = {**anchor, "start_line": span[0], "end_line": span[1]}
            out.append(Placement(i, moved, "anchored"))
            continue
        for ev in f.get("evidence") or []:
            if not isinstance(ev, Mapping) or ev.get("kind") != "code":
                continue
            ev_repo = ev.get("repo")
            if ev_repo and str(ev_repo).lower() != repo.lower():
                continue
            ev_path, ev_start = ev.get("path"), ev.get("start_line")
            if not isinstance(ev_path, str) or not isinstance(ev_start, int):
                continue
            ev_end = ev.get("end_line") if isinstance(ev.get("end_line"), int) else ev_start
            if ev_end < ev_start:
                continue
            span = onto_parent(ev_path, ev_start, ev_end, str(ev.get("quote") or ""))
            if span is None:
                continue
            text = read(ev_path) or ""
            code = "\n".join(text.splitlines()[span[0] - 1 : span[1]])
            moved = copy.deepcopy(dict(f))
            moved["anchor"] = {
                "path": ev_path,
                "start_line": span[0],
                "end_line": span[1],
                "side": "RIGHT",
                "existing_code": code,
            }
            out.append(Placement(i, moved, "rooted"))
            break
    return out


# ----------------------------------------------------------------- posting


def anchoring_check(lines: Mapping[str, frozenset[int]]) -> Anchorable:
    """GitHub's rule as the poster meets it: a RIGHT-side comment on lines of the PR diff."""

    def ok(f: Mapping[str, Any]) -> bool:
        a = f.get("anchor") or {}
        start, end = a.get("start_line"), a.get("end_line")
        if a.get("side") == "LEFT" or not isinstance(start, int) or not isinstance(end, int):
            return False
        have = lines.get(str(a.get("path") or ""), frozenset())
        return all(n in have for n in range(start, end + 1))

    return ok


async def _parent_moved(ctx: Any, parent: ParentLayer, ingest: Ingest | None = None) -> str | None:
    """Why the parent can no longer take a post (fresh reads), or None when it still can."""
    repo = ctx.job["repo"]
    resolver = getattr(ctx.runner, "stack_resolver", None)
    pull = getattr(resolver, "pull", None)
    fresh = await pull(ctx.installation_id, repo, parent.number) if callable(pull) else None
    if not isinstance(fresh, Mapping):
        return "parent_unverified"
    if fresh.get("merged") or fresh.get("merged_at"):
        return "parent_merged"
    if fresh.get("state") != "open":
        return "parent_closed"
    head = fresh.get("head") if isinstance(fresh.get("head"), Mapping) else {}
    base = fresh.get("base") if isinstance(fresh.get("base"), Mapping) else {}
    if head.get("sha") != parent.head_sha:
        return "parent_moved"
    if base.get("ref") and base.get("sha") and base.get("sha") != parent.base_sha:
        return "parent_moved"  # retargeted or its base advanced: the cached base is stale
    reviewed = await _latest_reviewed(ctx, parent.number)
    if reviewed is None or reviewed.get("head_sha") != parent.head_sha:
        return "parent_moved"
    if await _parent_busy(ctx, parent.number):
        return "parent_job_running"
    # The newest reviewed run at that head may be a sibling child's cross-layer run, posted
    # after this plan: build on it, so its findings stay in the parent's document. A repair
    # that waited for a parent review is applied first, so nothing unposted is built on.
    parent.latest_run_id = str(reviewed["id"])
    if ingest is not None:
        repaired = await _resume_locked(ctx, parent.number, reviewed, ingest=ingest)
        if repaired is not None:
            parent.latest_run_id = repaired
    return None


Ingest = Callable[[Any, dict[str, Any], str | None], Awaitable[str | None]]


@dataclass
class CrossOutcome:
    posted: list[dict[str, Any]] = field(default_factory=list)
    already: list[dict[str, Any]] = field(default_factory=list)
    kept: list[dict[str, Any]] = field(default_factory=list)
    reason: str | None = None
    parent_run_id: str | None = None
    kept_reasons: dict[str, str] = field(default_factory=dict)

    def hold(self, findings: Sequence[dict[str, Any]], reason: str) -> None:
        """Keep ``findings`` with the child (summary only), each with its reason."""
        for f in findings:
            self.kept.append(f)
            self.kept_reasons[str(f.get("fingerprint"))] = reason
        self.reason = self.reason or reason

    def record(self) -> dict[str, Any]:
        return {
            "posted": [f["fingerprint"] for f in self.posted],
            "already_on_parent": [f["fingerprint"] for f in self.already],
            "summary_only": [f["fingerprint"] for f in self.kept],
            "reason": self.reason,
            "parent_run_id": self.parent_run_id,
        }


def parent_document(
    parent_doc: Mapping[str, Any],
    statuses: Mapping[str, str],
    new: Sequence[Mapping[str, Any]],
    *,
    run_id: str,
    child: int,
) -> dict[str, Any]:
    """The parent's latest document plus ``new`` (closed findings left out so none reopens)."""
    doc = copy.deepcopy(dict(parent_doc))
    doc["run_id"] = run_id
    fresh = {fingerprint(f) for f in new}
    keep = [
        dict(f)
        for f in parent_doc.get("findings") or []
        if statuses.get(str(f.get("fingerprint")), "open") not in CLOSED_STATUSES
        and str(f.get("fingerprint")) not in fresh
    ]
    findings = keep + [dict(f) for f in new]
    for n, f in enumerate(findings, start=1):
        f["id"] = f"f-{run_id}-{n}"
        f["fingerprint"] = fingerprint(f)
    doc["findings"] = findings
    note = (
        f"**From the review of #{child}** (stacked on this PR): {len(new)} finding(s) on this "
        "PR's code, posted inline here."
    )
    doc["summary"] = append_note(parent_doc.get("summary"), note)
    return doc


Anchorable = Callable[[Mapping[str, Any]], bool]


async def post_to_parent(
    ctx: Any,
    parent: ParentLayer,
    findings: Sequence[dict[str, Any]],
    *,
    ingest: Ingest,
    anchorable: Anchorable | None = None,
) -> CrossOutcome:
    """Post ``findings`` (already re-anchored) on the open parent; see the module docstring."""
    lock = getattr(ctx.jobs_repo, "parent_post_lock", None)
    guard = (
        lock(ctx.job["repo"], parent.number, tenant_id=ctx.tenant_id)
        if callable(lock)
        else _local_lock(ctx.job["repo"], parent.number)
    )
    async with guard:
        return await _post_locked(ctx, parent, findings, ingest=ingest, anchorable=anchorable)


_LOCAL_LOCKS: dict[tuple[str, int], asyncio.Lock] = {}


def _local_lock(repo: str, pr: int) -> asyncio.Lock:
    return _LOCAL_LOCKS.setdefault((repo.lower(), int(pr)), asyncio.Lock())


async def _post_locked(
    ctx: Any,
    parent: ParentLayer,
    findings: Sequence[dict[str, Any]],
    *,
    ingest: Ingest,
    anchorable: Anchorable | None = None,
) -> CrossOutcome:
    outcome = CrossOutcome()
    child = int(ctx.job["pr_number"])
    moved = await _parent_moved(ctx, parent, ingest)
    if moved is not None:
        # The plan was made before the child's review ran (and from a cached stack): a parent
        # that merged, closed, pushed or started a job since gets nothing posted.
        outcome.kept = list(findings)
        outcome.reason = moved
        return outcome
    run_id = parent.latest_run_id or parent.run_id
    parent_doc = await ctx.review_repo.get_review_doc(str(run_id), tenant_id=ctx.tenant_id)
    if not parent_doc:
        outcome.kept = list(findings)
        outcome.reason = "parent_document_missing"
        return outcome
    rows = await ctx.review_repo.list_findings(
        repo=ctx.job["repo"], pr_number=parent.number, tenant_id=ctx.tenant_id
    )
    # The parent's document may carry a fingerprint the ingest reconciled onto another row
    # (re-derived wording): look its status up under that row, so a closed one stays closed.
    statuses = doc_statuses(parent_doc, rows)
    # Raised on the parent already: a row with a GitHub comment, or an open row (the parent's
    # own finding, a summary-only one, or a reworded copy the ingest linked to it). A row an
    # earlier post failed to publish was retired by its repair, so that finding is tried again.
    known = await _raised_on_parent(ctx, rows)
    candidates = [{**f, "fingerprint": fingerprint(f)} for f in findings]
    # The ingest folds a reworded finding onto the parent row it continues (another
    # fingerprint): resolve that row first, so dedupe and repair both act on it.
    row_of = _row_fingerprints(candidates, rows)
    new: list[dict[str, Any]] = []
    for f in candidates:
        row = row_of.get(f["fingerprint"], f["fingerprint"])
        if row in known:
            outcome.already.append(f)
        else:
            known.add(row)
            new.append(f)
    if anchorable is not None:
        # The poster's rule: an inline comment needs every anchored line inside the parent's
        # diff. A finding that cannot be anchored there is never saved on the parent.
        held = [f for f in new if not anchorable(f)]
        if held:
            outcome.hold(held, "parent_unanchorable")
            new = [f for f in new if anchorable(f)]
    if not new:
        return outcome
    base_id = str(parent_doc.get("run_id") or "run")
    run_id = f"{base_id}.from-{child}-{str(ctx.job['head_sha'])[:12]}"
    # The document keeps the base the parent's review was made against (a later rescope of the
    # parent compares with it); the run rows get the parent's current base for rechecks.
    doc = parent_document(parent_doc, statuses, new, run_id=run_id, child=child)
    rid = await ingest(ctx, doc, None)
    if rid is None:
        outcome.kept = new
        outcome.reason = "parent_ingest_failed"
        return outcome
    outcome.parent_run_id = rid
    await _current_base_on_rows(ctx, parent, doc)
    publish = getattr(ctx.poster, "publish_stacked", None)
    unposted: dict[str, str] = {}
    republish = True
    failed_late = False
    try:
        result = await (publish(rid) if callable(publish) else ctx.poster.publish_review(rid))
    except Exception:
        log.warning("reviews.cross_layer_post_failed", parent=parent.number, exc_info=True)
        failed_late = True
        # Some inline comments may have landed before the failure (the summary upsert, say):
        # a row that now has a GitHub comment was posted.
        landed = await _commented(ctx, parent.number) | await _landed_by_marker(
            ctx, parent.number, rid
        )
        unposted = {
            f["fingerprint"]: "parent_post_failed"
            for f in new
            if f["fingerprint"] not in landed
            and row_of.get(f["fingerprint"], f["fingerprint"]) not in landed
        }

    else:
        if not getattr(result, "posted", False):
            # Posting off (REVIEW_POSTING, the repo flag) or nothing published.
            why = getattr(result, "reason", None)
            log.info("reviews.cross_layer_not_posted", parent=parent.number, reason=why)
            reason = "posting_disabled" if why == "posting_disabled" else "parent_not_posted"
            unposted = {f["fingerprint"]: reason for f in new}
            republish = False
        else:
            for fp in getattr(result, "inline_unanchored", None) or ():
                if any(f["fingerprint"] == fp for f in new):
                    unposted[fp] = "parent_unanchorable"  # GitHub refused the anchor
    posted = [f for f in new if f["fingerprint"] not in unposted]
    if failed_late and not unposted:
        # Every comment is live, but the publish failed before the sticky summary: refresh it
        # once (the poster skips comments already on GitHub); success clears github_error.
        try:
            await (publish(rid) if callable(publish) else ctx.poster.publish_review(rid))
        except Exception:
            log.warning(
                "reviews.cross_layer_summary_refresh_failed", parent=parent.number, exc_info=True
            )
    if unposted:
        # Repair under the same lock, so a sibling never builds on an unrepaired parent run:
        # the parent's newest run and summary lose what was not posted; the child keeps it.
        await _repair_parent(
            ctx,
            parent,
            parent_doc,
            statuses,
            posted,
            unposted,
            retire={
                row: statuses.get(row)
                for row in (row_of.get(fp, fp) for fp in unposted)
                if statuses.get(row) != "open"
            },
            ingest=ingest,
            child=child,
            republish=republish,
            run_id=f"{run_id}.repair",
            pending_on=rid,
        )
        for f in new:
            if f["fingerprint"] in unposted:
                outcome.hold([f], unposted[f["fingerprint"]])
    outcome.posted = posted
    return outcome


async def _repair_parent(
    ctx: Any,
    parent: ParentLayer,
    parent_doc: Mapping[str, Any],
    statuses: Mapping[str, str],
    posted: Sequence[Mapping[str, Any]],
    unposted: Mapping[str, str],
    *,
    retire: Mapping[str, str | None],
    ingest: Ingest,
    child: int,
    republish: bool,
    run_id: str,
    pending_on: str | None = None,
) -> None:
    """Record a parent run without the unposted findings; retire the rows this post created.

    Best effort: a failure is logged (``reviews.cross_layer_repair_failed``) and the child keeps
    the findings either way. While a review of the parent is pending, ``pending_on`` (the run
    this post recorded) is marked instead, and :func:`resume_repair` repairs it later.
    """
    try:
        rid = None
        if await _review_pending(ctx, parent.number):
            # A review of the parent was queued meanwhile (an '@platform review', say): an
            # ingest at its head would close that queued run as fulfilled. Mark the run, so
            # the repair runs once that review is over (when it records no newer run).
            await _mark_pending(ctx, pending_on, unposted, child=child, republish=republish)
            log.info("reviews.cross_layer_repair_deferred", parent=parent.number)
            republish = False
        else:
            if posted:
                doc = parent_document(parent_doc, statuses, posted, run_id=run_id, child=child)
            else:
                doc = _renumbered(parent_doc, statuses, run_id)
            rid = await ingest(ctx, doc, None)
            if rid is None:
                raise RuntimeError("the repaired parent run could not be recorded")
            await _current_base_on_rows(ctx, parent, doc)
        retire_rows = getattr(ctx.review_repo, "retire_unposted_findings", None)
        if retire and callable(retire_rows):
            # Rows this post created go to superseded; rows it reopened (an earlier failed
            # post retired them, say) go back to the status they had.
            await retire_rows(
                ctx.job["repo"],
                parent.number,
                dict(retire),
                reason="cross_layer_unposted",
                tenant_id=ctx.tenant_id,
            )
        if republish and rid is not None:  # refresh the sticky summary from the repaired run
            publish = getattr(ctx.poster, "publish_stacked", None)
            await (publish(rid) if callable(publish) else ctx.poster.publish_review(rid))
        log.info(
            "reviews.cross_layer_repaired",
            parent=parent.number,
            run_id=rid,
            unposted=sorted(unposted),
        )
    except Exception:
        log.warning(
            "reviews.cross_layer_repair_failed",
            parent=parent.number,
            unposted=sorted(unposted),
            exc_info=True,
        )


async def _mark_pending(
    ctx: Any,
    run_id: str | None,
    unposted: Mapping[str, str],
    *,
    child: int,
    republish: bool,
) -> None:
    mark = getattr(ctx.jobs_repo, "set_run_post_error", None)
    if not run_id or not callable(mark):
        return
    await mark(
        run_id,
        {
            "reason": REPAIR_PENDING,
            "unposted": sorted(unposted),
            "child": child,
            "republish": republish,
        },
        tenant_id=ctx.tenant_id,
    )


async def _pending_marker(ctx: Any, run_id: str) -> Mapping[str, Any] | None:
    get_run = getattr(ctx.jobs_repo, "get_run", None)
    if not callable(get_run):
        return None
    run = await get_run(run_id, tenant_id=ctx.tenant_id)
    error = (run or {}).get("post_error")
    if isinstance(error, Mapping) and error.get("reason") == REPAIR_PENDING:
        return error
    return None


async def resume_repair(ctx: Any, pr: int, *, ingest: Ingest) -> str | None:
    """Apply a repair that waited for a review of PR ``pr`` (see the module docstring).

    Called when a review job of ``pr`` ends. Under the parent's post lock: when the PR's newest
    reviewed run still carries the pending mark and no review is pending any more, a repaired
    run without the unposted findings is recorded and, when posting, its summary republished.
    Returns the repaired run id, or None. Never raises (``reviews.cross_layer_resume_failed``).
    """
    try:
        lock = getattr(ctx.jobs_repo, "parent_post_lock", None)
        repo = ctx.job["repo"]
        guard = lock(repo, pr, tenant_id=ctx.tenant_id) if callable(lock) else _local_lock(repo, pr)
        async with guard:
            reviewed = await _latest_reviewed(ctx, pr)
            if reviewed is None:
                return None
            return await _resume_locked(ctx, pr, reviewed, ingest=ingest)
    except Exception:
        log.warning("reviews.cross_layer_resume_failed", parent=pr, exc_info=True)
        return None


async def _resume_locked(
    ctx: Any, pr: int, reviewed: Mapping[str, Any], *, ingest: Ingest
) -> str | None:
    """The repair of ``reviewed`` when it is marked pending and no review of ``pr`` is."""
    pending_id = str(reviewed["id"])
    try:
        marker = await _pending_marker(ctx, pending_id)
        if marker is None or await _review_pending(ctx, pr):
            return None
        doc = await ctx.review_repo.get_review_doc(pending_id, tenant_id=ctx.tenant_id)
        if not doc:
            return None
        latest = getattr(ctx.jobs_repo, "latest_head", None)
        head = (
            await latest(ctx.job["repo"], pr, tenant_id=ctx.tenant_id) if callable(latest) else None
        )
        if head and head != reviewed.get("head_sha"):
            # The parent moved on: a repair at the old head would rewind its rows. Its next
            # review replaces the run anyway.
            await ctx.jobs_repo.set_run_post_error(
                pending_id, {"reason": "cross_layer_repair_moot"}, tenant_id=ctx.tenant_id
            )
            log.info("reviews.cross_layer_repair_moot", parent=pr, run_id=pending_id)
            return None
        unposted = {str(fp) for fp in marker.get("unposted") or ()}
        # Rows may have closed while the repair waited (a recheck's fix, a withdraw): leave
        # them out as the immediate repair does, so the ingest reopens none.
        rows = await ctx.review_repo.list_findings(
            repo=ctx.job["repo"], pr_number=pr, tenant_id=ctx.tenant_id
        )
        statuses = doc_statuses(doc, rows)
        repaired = copy.deepcopy(dict(doc))
        repaired["run_id"] = f"{doc.get('run_id') or 'run'}.repair"
        findings = [
            dict(f)
            for f in doc.get("findings") or []
            if str(f.get("fingerprint")) not in unposted
            and statuses.get(str(f.get("fingerprint")), "open") not in CLOSED_STATUSES
        ]
        for n, f in enumerate(findings, start=1):
            f["id"] = f"f-{repaired['run_id']}-{n}"
        repaired["findings"] = findings
        child = marker.get("child")
        repaired["summary"] = append_note(
            doc.get("summary"),
            f"{len(unposted)} finding(s) from #{child} could not be posted here; they stay in "
            f"#{child}'s review.",
        )
        rid = await ingest(ctx, repaired, None)
        if rid is None:
            raise RuntimeError("the repaired parent run could not be recorded")
        await ctx.jobs_repo.set_run_post_error(
            pending_id,
            {"reason": "cross_layer_repaired", "repaired_run_id": rid},
            tenant_id=ctx.tenant_id,
        )
        if marker.get("republish") and getattr(ctx, "posting", True):
            publish = getattr(ctx.poster, "publish_stacked", None)
            await (publish(rid) if callable(publish) else ctx.poster.publish_review(rid))
    except Exception:
        log.warning("reviews.cross_layer_resume_failed", parent=pr, exc_info=True)
        return None
    log.info("reviews.cross_layer_repair_resumed", parent=pr, run_id=rid, unposted=sorted(unposted))
    return rid


def _row_fingerprints(
    candidates: Sequence[Mapping[str, Any]], rows: Sequence[Mapping[str, Any]]
) -> dict[str, str]:
    """Candidate fingerprint -> the existing row fingerprint the ingest will reconcile it onto."""
    from neura.reviews.combine import _flat
    from neura.reviews.matching import canonical_fingerprints

    flat_rows = [{**dict(r), "fingerprint": str(r.get("fingerprint"))} for r in rows]
    incoming = [{**_flat(f), "fingerprint": str(f["fingerprint"])} for f in candidates]
    try:
        return canonical_fingerprints(incoming, flat_rows)
    except Exception:  # rows without the matching fields: exact fingerprints only
        log.warning("reviews.cross_layer_reconcile_unknown", exc_info=True)
        return {}


async def _landed_by_marker(ctx: Any, pr: int, run_id: str) -> set[str]:
    """Our finding comments live on the parent (GitHub accepted the review, then the poster
    failed before linking them): their fingerprints, with the rows linked. Empty when the
    lookup fails, which leaves the repair as it was (logged)."""
    link = getattr(ctx.poster, "link_landed_comments", None)
    if not callable(link):
        return set()
    try:
        return set(await link(ctx.job["repo"], pr, run_id=run_id))
    except Exception:
        log.warning("reviews.cross_layer_marker_lookup_failed", parent=pr, exc_info=True)
        return set()


async def _raised_on_parent(ctx: Any, rows: Sequence[Mapping[str, Any]]) -> set[str]:
    """Fingerprints already raised on the parent: a row with a GitHub comment, or an open row
    whose last run was published (a summary-only finding). An open row whose run never posted
    (a crash between the ingest and the publish, a failed repair) is posted again."""
    posted_runs: dict[str, bool] = {}
    get_run = getattr(ctx.jobs_repo, "get_run", None)
    out: set[str] = set()
    for r in rows:
        if r.get("github_comment_id"):
            out.add(str(r.get("fingerprint")))
            continue
        if str(r.get("status") or "open") not in OPEN_ON_PARENT or not callable(get_run):
            continue
        run_id = str(r.get("last_run_id") or "")
        if not run_id:
            continue
        if run_id not in posted_runs:
            try:
                run = await get_run(run_id, tenant_id=ctx.tenant_id)
            except Exception:
                log.warning("reviews.cross_layer_run_unknown", run_id=run_id, exc_info=True)
                run = None
            posted_runs[run_id] = bool((run or {}).get("posted_at"))
        if posted_runs[run_id]:
            out.add(str(r.get("fingerprint")))
    return out


async def _commented(ctx: Any, pr: int) -> set[str]:
    try:
        rows = await ctx.review_repo.list_findings(
            repo=ctx.job["repo"], pr_number=pr, tenant_id=ctx.tenant_id
        )
    except Exception:
        log.warning("reviews.cross_layer_rows_unknown", parent=pr, exc_info=True)
        return set()
    return {str(r.get("fingerprint")) for r in rows if r.get("github_comment_id")}


async def _current_base_on_rows(ctx: Any, parent: ParentLayer, doc: Mapping[str, Any]) -> None:
    """The parent's runs at its head (this one included) point at its current base."""
    if not parent.base_sha or parent.base_sha == doc.get("base_sha"):
        return
    retarget = getattr(ctx.jobs_repo, "retarget_runs", None)
    if not callable(retarget):
        return
    try:
        await retarget(
            ctx.job["repo"],
            parent.number,
            parent.head_sha,
            parent.base_sha,
            tenant_id=ctx.tenant_id,
        )
    except Exception:  # never let the base update skip the publish or its repair
        log.warning("reviews.cross_layer_base_update_failed", parent=parent.number, exc_info=True)


def _renumbered(
    parent_doc: Mapping[str, Any], statuses: Mapping[str, str], run_id: str
) -> dict[str, Any]:
    """The parent's document again, under a new run id (nothing of the child's was posted)."""
    doc = copy.deepcopy(dict(parent_doc))
    doc["run_id"] = run_id
    findings = [
        dict(f)
        for f in parent_doc.get("findings") or []
        if statuses.get(str(f.get("fingerprint")), "open") not in CLOSED_STATUSES
    ]
    for n, f in enumerate(findings, start=1):
        f["id"] = f"f-{run_id}-{n}"
        f["fingerprint"] = fingerprint(f)
    doc["findings"] = findings
    return doc


# ----------------------------------------------------------------- the child's document


def _where(f: Mapping[str, Any]) -> str:
    a = f.get("anchor") or {}
    return f"`{a.get('path')}:{a.get('start_line')}`"


def _title(f: Mapping[str, Any]) -> str:
    return str(f.get("title") or "").replace("\n", " ").replace("<", "&lt;")[:160]


_REASONS = {
    "parent_merged": "the parent is merged",
    "parent_closed": "the parent is closed",
    "parent_not_reviewed_at_head": "the parent has no review at its current head",
    "parent_job_running": "a job is running on the parent",
    "posting_disabled": "posting is off",
    "parent_document_missing": "the parent's review document is missing",
    "parent_ingest_failed": "it could not be recorded on the parent",
    "parent_post_failed": "posting on the parent failed",
    "parent_moved": "the parent changed during this review",
    "parent_unverified": "the parent's current state could not be read",
    "parent_not_posted": "nothing was posted on the parent",
    "parent_unanchorable": "GitHub could not anchor it on the parent's diff",
}


def child_summary(summary: Any, parent: ParentLayer, outcome: CrossOutcome) -> str:
    """The child's summary with one line per finding moved to (or kept for) the parent."""
    link = f"[#{parent.number}]({parent.html_url})" if parent.html_url else f"#{parent.number}"
    lines = [f"**Findings on the code of {link}** (this PR is stacked on it):"]
    for f in outcome.posted:
        lines.append(f"- Posted on {link}: [{f.get('severity')}] {_title(f)} at {_where(f)}")
    for f in outcome.already:
        lines.append(f"- Already raised on {link}: [{f.get('severity')}] {_title(f)}")
    for f in outcome.kept:
        reason = outcome.kept_reasons.get(str(f.get("fingerprint"))) or outcome.reason or ""
        why = _REASONS.get(reason, reason)
        body = str(f.get("body") or "").strip().splitlines()
        first = body[0][:300].replace("<", "&lt;") if body else ""
        lines.append(
            f"- [{f.get('severity')}] {_title(f)} at {_where(f)} (kept here: {why}). {first}"
        )
    if len(lines) > MAX_LISTED + 1:
        extra = len(lines) - MAX_LISTED - 1
        lines = lines[: MAX_LISTED + 1] + [f"- and {extra} more"]
    return append_note(summary, "\n".join(lines))


async def apply(
    ctx: Any,
    mirror: Path | None,
    document: dict[str, Any],
    parent: ParentLayer | None,
    *,
    base_sha: str,
    ingest: Ingest,
) -> tuple[dict[str, Any], dict[str, Any] | None]:
    """The child's document after moving its parent-layer findings; and what happened."""
    if parent is None or mirror is None or not document.get("findings"):
        return document, None
    try:
        placements = await asyncio.to_thread(
            classify,
            mirror,
            document["findings"],
            repo=ctx.job["repo"],
            child_base=base_sha,
            child_head=ctx.job["head_sha"],
            parent=parent,
        )
    except Exception:
        log.warning("reviews.cross_layer_classify_failed", job_id=ctx.job["id"], exc_info=True)
        return document, None
    if not placements:
        return document, None
    moved = [p.finding for p in placements]
    if parent.blocked is None:
        try:
            lines = await asyncio.to_thread(_diff_lines, mirror, parent.base_sha, parent.head_sha)
            outcome = await post_to_parent(
                ctx, parent, moved, ingest=ingest, anchorable=anchoring_check(lines)
            )
        except Exception:
            # The child's review is already paid for: never fail it over the parent's post.
            log.warning("reviews.cross_layer_post_failed", parent=parent.number, exc_info=True)
            outcome = CrossOutcome(kept=moved, reason="parent_post_failed")
    else:
        outcome = CrossOutcome(kept=moved, reason=parent.blocked)
    taken = {p.index for p in placements}
    doc = dict(document)
    doc["findings"] = [f for i, f in enumerate(document["findings"]) if i not in taken]
    doc["summary"] = child_summary(document.get("summary"), parent, outcome)
    record = {**parent.record(), **outcome.record(), "how": [p.how for p in placements]}
    log.info("reviews.cross_layer", job_id=ctx.job["id"], **record)
    return doc, record
