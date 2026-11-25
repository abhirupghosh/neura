"""neura-review panel read API for the Neura PR Companion (live contract 3.7).

``GET /api/reviews/panel/{owner}/{repo}/{pr}`` returns one PR's review state in
the shape the panel renders: the latest run, every finding with its status,
full report (body, code excerpt, evidence, claims, fix prompt), event history,
thread replies and the newest explanation, the review jobs the worker ran, and
the PR's title, description and branches from the GitHub cache.

``GET /api/reviews/inbox`` lists the PRs that have a review run, one row per PR
built on its latest run that is not superseded, for the Neura Reviews inbox.

``GET /api/reviews/pr-sessions?pr=owner/repo/number`` lists the coding
sessions involved in those PRs (telemetry ``telemetry_session_prs``), one
row per family root, so the review page can open the transcript.

Read-only by construction: this module only issues ``SELECT`` statements
against ``review_runs``, ``review_findings``, ``review_finding_events``,
``review_jobs``, ``review_inbox`` and ``github_prs``. It never calls GitHub or
the worker.

Auth: any authenticated, active Neura user (a personal bearer or the dashboard
proxy's signed user). The shared service token alone carries no user and is
refused, like the other PR Companion reads.
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Annotated, Any, Literal, Protocol

import structlog
from fastapi import APIRouter, Depends, HTTPException, Path, Query, Request
from pydantic import BaseModel, Field

from neura.db.connection import PoolNotConnectedError, translate_placeholders
from neura.db.repositories.review_repo import (
    INBOX_SEVERITIES,
    REVIEWED_RUN_STATUSES,
    InboxFilters,
    ReviewRepository,
    attach_replies,
    pr_state,
)
from neura.db.tenant_context import DEFAULT_TENANT_ID, tenant_scope
from neura.reviews.validation import GITHUB_NAME_PATTERN, MAX_PG_INTEGER
from neura.server.api_auth import read_rate_limit_dependency
from neura.server.authz import user_value
from neura.telemetry.session_lineage import OrphanReason

log = structlog.get_logger(__name__)

reviews_panel_router = APIRouter(tags=["reviews"])

# The finding event WP-C writes for each ``explain`` tool output (contract 3.7).
EXPLANATION_EVENT = "explanation"
MAX_JOBS = 50
_RUN_SKIP = frozenset({"superseded"})
_REVIEWED_STATUSES = frozenset(REVIEWED_RUN_STATUSES)


# ---------------------------------------------------------------------- models


class PanelRun(BaseModel):
    id: str
    status: str
    status_reason: str | None = None
    head_sha: str
    base_sha: str | None = None
    score: int | None = None
    runner: str | None = None
    model: str | None = None
    mode: str | None = None
    trigger: str | None = None
    summary_md: str = ""
    findings_count: int = 0
    files_total: int = 0
    files_reviewed: int = 0
    usage: dict[str, Any] | None = None
    created_at: datetime | None = None
    posted_at: datetime | None = None


class PanelEvent(BaseModel):
    seq: int
    event: str
    actor: str | None = None
    payload: dict[str, Any]
    created_at: datetime | None = None


class PanelReply(BaseModel):
    """One reply on a finding's thread (``review_inbox``), oldest first."""

    id: str
    kind: str
    author: str
    author_is_bot: bool = False
    author_is_pr_author: bool = False
    body: str
    # The PR head when the reply arrived; the commit a "fixed in" reply names
    # is in its body.
    head_sha: str | None = None
    github_comment_id: int | None = None
    created_at: datetime | None = None


class PanelFinding(BaseModel):
    id: str
    fingerprint: str
    severity: str
    category: str | None = None
    title: str
    status: str
    status_source: str | None = None
    status_reason: str | None = None
    blocking: bool = False
    path: str
    start_line: int
    end_line: int | None = None
    github_comment_url: str | None = None
    resolved_by_bot_sha: str | None = None
    # The head the anchor (path and lines) belongs to: the last run that saw the
    # finding. A finding carried over from an older head keeps that head's lines.
    anchor_head_sha: str | None = None
    disputed_by_human: bool = False
    explanation_md: str
    explanation_is_fallback: bool
    events: list[PanelEvent]
    # The finding's full report (added for the Reviews view; all optional so
    # older readers and rows keep working).
    side: str | None = None
    body: str = ""
    existing_code: str = ""
    evidence: list[dict[str, Any]] = Field(default_factory=list)
    fix_prompt: str = ""
    suggestion: str | None = None
    confidence: int | None = None
    claims_to_check: list[dict[str, Any]] = Field(default_factory=list)
    taxonomy_class: str | None = None
    verification: str | None = None
    replies: list[PanelReply] = Field(default_factory=list)


class PanelJob(BaseModel):
    id: str | None = None
    kind: str
    status: str
    reason: str | None = None
    head_sha: str | None = None
    created_at: datetime | None = None
    updated_at: datetime | None = None


class PanelPullRequest(BaseModel):
    """PR metadata from the ``github_prs`` cache; absent when the cache never saw the PR."""

    title: str = ""
    body: str | None = None
    author: str | None = None
    head_branch: str | None = None
    base_branch: str | None = None
    state: str | None = None
    draft: bool = False
    additions: int | None = None
    deletions: int | None = None
    url: str | None = None
    updated_at: datetime | None = None
    # The PR's current head per the GitHub cache; a review of another head is stale.
    head_sha: str | None = None


NarrativeStatus = Literal["ready", "pending", "failed", "unavailable"]
_LIVE_JOB = frozenset({"pending", "claimed", "running"})


def narrative_status(
    narrative: Mapping[str, Any] | None, jobs: list[dict[str, Any]], latest_run_id: str | None
) -> NarrativeStatus:
    """``pending`` while the latest run's narrate job is live, ``ready`` when a narrative is stored
    (the latest run's, else an older head's), ``failed`` when the latest run's narrate job failed
    and no narrative exists, else ``unavailable`` (narrate off for the repo, or no launcher)."""
    mine = [
        j for j in jobs if j.get("kind") == "narrate" and str(j.get("run_id")) == str(latest_run_id)
    ]
    if any(j.get("status") in _LIVE_JOB for j in mine):
        return "pending"
    if narrative is not None:
        return "ready"
    if mine and mine[0].get("status") == "failed":
        return "failed"
    return "unavailable"


class ReviewPanelResponse(BaseModel):
    repo: str
    pr_number: int
    run: PanelRun | None
    findings: list[PanelFinding]
    jobs: list[PanelJob]
    pr: PanelPullRequest | None = None
    # Completed or degraded reviews of this PR, for "reviewed N times".
    review_count: int = 0
    # neura-review LIVE-CONTRACT A7.1: the newest stored narrative-1 document of this PR (any
    # head; compare its head_sha with run.head_sha) and why there is or is not one. Every string
    # in it is untrusted model output: render as plain text.
    narrative: dict[str, Any] | None = None
    narrative_status: NarrativeStatus = "unavailable"


class InboxSeverityCounts(BaseModel):
    P0: int = 0
    P1: int = 0
    P2: int = 0
    P3: int = 0


class InboxItem(BaseModel):
    repo: str
    pr_number: int
    title: str | None = None
    author: str | None = None
    head_branch: str | None = None
    base_branch: str | None = None
    state: str | None = None
    draft: bool = False
    additions: int | None = None
    deletions: int | None = None
    url: str | None = None
    run_id: str
    run_status: str
    run_status_reason: str | None = None
    head_sha: str
    score: int | None = None
    review_count: int = 0
    open_counts: InboxSeverityCounts
    open_total: int = 0
    blocking_count: int = 0
    job_active: bool = False
    updated_at: datetime | None = None
    # The PR's current head per the GitHub cache (None when unknown).
    pr_head_sha: str | None = None


class InboxResponse(BaseModel):
    items: list[InboxItem]
    total: int
    limit: int
    offset: int


class ReviewPrSession(BaseModel):
    """One coding thread involved in a pull request. The id is the family root."""

    session_id: str
    user_id: str | None = None
    owner_name: str | None = None
    digest_title: str | None = None
    first_prompt_preview: str | None = None
    tool: str | None = None
    kind: str | None = None
    parent_external_id: str | None = None
    #: Set when this root was launched by an agent or a program, or names a
    #: launcher that was never captured. Absent for a session a person started.
    orphan_reason: OrphanReason | None = None
    started_at: datetime | None = None
    last_event_at: datetime | None = None
    source: str
    confidence: str
    evidence: str = ""
    #: Sessions in this family that touched the PR, including the root.
    linked_session_count: int = 1


class ReviewPrSessionGroup(BaseModel):
    repo: str
    pr_number: int
    #: Family roots involved, including ones omitted by the per-PR cap.
    session_count: int
    sessions: list[ReviewPrSession]


class ReviewPrSessionsResponse(BaseModel):
    #: False when session storage is missing or the read failed. An empty
    #: ``items`` with ``available`` true means none of these PRs has a session.
    available: bool
    items: list[ReviewPrSessionGroup]


# --------------------------------------------------------------------- storage


class JobsReader(Protocol):
    async def list_jobs(
        self, *, repo: str, pr_number: int, tenant_id: str
    ) -> list[dict[str, Any]]: ...


class ReviewJobsReader:
    """``SELECT``s on ``review_jobs`` (migration 089, owned by WP-A).

    Until 089 is applied the table does not exist; the panel then reports no
    jobs rather than failing, so it works on a shadow-only database.
    """

    def __init__(self, db: Any) -> None:
        self._db = db

    async def list_jobs(self, *, repo: str, pr_number: int, tenant_id: str) -> list[dict[str, Any]]:
        import asyncpg

        if self._db.pool is None:
            raise PoolNotConnectedError
        query = (
            "SELECT id, kind, status, status_reason, head_sha, run_id, usage, "
            "created_at, updated_at FROM review_jobs "
            "WHERE tenant_id = %s AND repo = %s AND pr_number = %s "
            "ORDER BY created_at DESC, id DESC LIMIT %s"
        )
        args = (tenant_id, repo.lower(), pr_number, MAX_JOBS)
        try:
            async with (
                self._db.pool.acquire() as conn,
                conn.transaction(),
                tenant_scope(conn, tenant_id),
            ):
                records = await conn.fetch(translate_placeholders(query, len(args)), *args)
        except asyncpg.exceptions.UndefinedTableError:
            return []
        return [dict(r) for r in records]


def _ctx(request: Request) -> Any:
    return getattr(request.app.state, "ctx", None)


def _db_pool(request: Request) -> Any:
    ctx = _ctx(request)
    db_pool = getattr(ctx, "db_pool", None) if ctx else None
    if db_pool is None:
        raise HTTPException(503, "Review storage is unavailable")
    return db_pool


def _review_repo(request: Request) -> Any:
    ctx = _ctx(request)
    repo = getattr(ctx, "review_repo", None) if ctx else None
    return repo if repo is not None else ReviewRepository(_db_pool(request))


def _jobs_reader(request: Request) -> JobsReader:
    ctx = _ctx(request)
    reader = getattr(ctx, "review_jobs_reader", None) if ctx else None
    return reader if reader is not None else ReviewJobsReader(_db_pool(request))


# PRs a single inbox page may queue for a metadata backfill.
MAX_BACKFILL_PER_REQUEST = 10


def _pr_backfill(request: Request) -> Any:
    """The PR metadata backfill (``ctx.review_pr_backfill`` in tests), or None."""
    ctx = _ctx(request)
    if ctx is None:
        return None
    injected = getattr(ctx, "review_pr_backfill", None)
    if injected is not None:
        return injected
    from neura.reviews.pr_meta_backfill import default_pr_meta_backfill

    return default_pr_meta_backfill(getattr(ctx, "github_pr_repo", None))


def _schedule_backfill(request: Request, prs: list[tuple[str, int]]) -> None:
    """Queue background fetches for PRs the GitHub cache lacks; never raises."""
    if not prs:
        return
    try:
        backfill = _pr_backfill(request)
        if backfill is None:
            return
        # Count PRs actually queued: ones cooling down (e.g. unfetchable) must not
        # use up the budget and starve the rows below them.
        queued = 0
        for repo, number in prs:
            if queued >= MAX_BACKFILL_PER_REQUEST:
                break
            if backfill.schedule(repo, number):
                queued += 1
    except Exception:
        log.warning("reviews.pr_backfill_schedule_failed", exc_info=True)


def _require_user(request: Request) -> Any:
    user = getattr(request.state, "user", None)
    if not user:
        raise HTTPException(401, "Not authenticated")
    if user_value(user, "is_active", default=True) is False:
        raise HTTPException(403, "Account is inactive")
    return user


def _tenant_id(request: Request) -> str:
    return str(getattr(request.state, "tenant_id", None) or DEFAULT_TENANT_ID)


# --------------------------------------------------------------------- shaping


def _as_dict(value: Any) -> dict[str, Any]:
    if isinstance(value, dict):
        return value
    if isinstance(value, str) and value:
        try:
            decoded = json.loads(value)
        except json.JSONDecodeError:
            return {}
        return decoded if isinstance(decoded, dict) else {}
    return {}


def _str_or_none(value: Any) -> str | None:
    return None if value is None else str(value)


def comment_url(repo: str, pr_number: int, comment_id: Any) -> str | None:
    """Link to the inline comment; ``None`` until WP-B has posted it."""
    if not comment_id:
        return None
    return f"https://github.com/{repo}/pull/{pr_number}#discussion_r{int(comment_id)}"


def pick_latest_run(runs: list[dict[str, Any]]) -> dict[str, Any] | None:
    """Newest run that still describes the PR (``runs`` is newest first).

    A superseded row is skipped unless it is all there is.
    """
    for run in runs:
        if run.get("status") not in _RUN_SKIP:
            return run
    return runs[0] if runs else None


def explanation_for(finding: dict[str, Any], events: list[dict[str, Any]]) -> tuple[str, bool]:
    """Newest ``explanation`` event's markdown, else the finding body."""
    for event in sorted(events, key=lambda e: e.get("seq", 0), reverse=True):
        if event.get("event") != EXPLANATION_EVENT:
            continue
        payload = _as_dict(event.get("payload"))
        text = payload.get("explanation_md") or payload.get("body_md")
        if isinstance(text, str) and text.strip():
            return text, False
    return str(finding.get("body") or ""), True


def _as_list(value: Any) -> list[dict[str, Any]]:
    if isinstance(value, str) and value:
        try:
            value = json.loads(value)
        except json.JSONDecodeError:
            return []
    return [v for v in value if isinstance(v, dict)] if isinstance(value, list) else []


def _int_or_none(value: Any) -> int | None:
    return None if value is None else int(value)


def panel_reply(row: dict[str, Any]) -> PanelReply:
    return PanelReply(
        id=str(row["id"]),
        kind=str(row.get("kind") or "thread_reply"),
        author=str(row.get("actor_login") or ""),
        author_is_bot=bool(row.get("actor_is_bot")),
        author_is_pr_author=bool(row.get("actor_is_pr_author")),
        body=str(row.get("body") or ""),
        head_sha=row.get("head_sha"),
        github_comment_id=_int_or_none(row.get("github_comment_id")),
        created_at=row.get("created_at"),
    )


def panel_pull_request(meta: dict[str, Any] | None) -> PanelPullRequest | None:
    if not meta:
        return None
    return PanelPullRequest(
        title=str(meta.get("title") or ""),
        body=meta.get("body"),
        author=meta.get("author_login"),
        head_branch=meta.get("head_branch"),
        base_branch=meta.get("base_branch"),
        state=pr_state(meta),
        draft=bool(meta.get("draft")),
        additions=_int_or_none(meta.get("additions")),
        deletions=_int_or_none(meta.get("deletions")),
        url=meta.get("url") or None,
        updated_at=meta.get("updated_at_remote"),
        head_sha=meta.get("head_sha") or None,
    )


# The ``replied`` finding event the reply worker writes for its own posts
# (``neura.reviews.action_apply``); a human's ``replied`` event carries no body.
BOT_REPLY_EVENT = "replied"


def bot_replies(finding_events: list[dict[str, Any]]) -> list[PanelReply]:
    """The bot's own posted replies on one finding, from its ``replied`` events."""
    out: list[PanelReply] = []
    for e in finding_events:
        if e.get("event") != BOT_REPLY_EVENT:
            continue
        payload = _as_dict(e.get("payload"))
        body = payload.get("body_md")
        if payload.get("source") != "bot" or not isinstance(body, str) or not body.strip():
            continue
        comment_id = payload.get("comment_id")
        out.append(
            PanelReply(
                id=f"event:{e.get('finding_id')}:{e.get('seq', 0)}",
                kind="bot_reply",
                author=str(e.get("actor") or "neura-review"),
                author_is_bot=True,
                body=body,
                github_comment_id=comment_id if isinstance(comment_id, int) else None,
                created_at=e.get("created_at"),
            )
        )
    return out


def merge_replies(*groups: list[PanelReply]) -> list[PanelReply]:
    """One thread, oldest first; a comment seen twice (retried job, inbox echo) shows once."""
    seen: set[int] = set()
    merged: list[PanelReply] = []
    for reply in sorted(
        (r for g in groups for r in g),
        key=lambda r: (r.created_at is None, r.created_at or datetime.min, r.id),
    ):
        if reply.github_comment_id is not None:
            if reply.github_comment_id in seen:
                continue
            seen.add(reply.github_comment_id)
        merged.append(reply)
    return merged


def finding_replies(
    rows: list[dict[str, Any]], finding_events: list[dict[str, Any]]
) -> list[PanelReply]:
    """A finding's conversation: stored webhook rows plus the bot's event copies.

    A comment edited or deleted on GitHub is shown as its stored row says (or not
    at all): the event copy of that comment, written when it was posted, is
    dropped. A ``change_only`` row (past the reply cap) is not shown itself: it
    only hides the event copy of a deleted comment or puts the edited text on it.
    """
    changed: dict[int, dict[str, Any]] = {
        int(r["github_comment_id"]): r
        for r in rows
        if r.get("github_comment_id") is not None
        and (r.get("comment_deleted") or r.get("comment_edited"))
    }
    bots: list[PanelReply] = []
    for b in bot_replies(finding_events):
        row = changed.get(b.github_comment_id) if b.github_comment_id is not None else None
        if row is None:
            bots.append(b)
        elif row.get("change_only") and not row.get("comment_deleted"):
            bots.append(b.model_copy(update={"body": str(row.get("body") or "")}))
    return merge_replies(
        [panel_reply(r) for r in rows if not r.get("comment_deleted") and not r.get("change_only")],
        bots,
    )


def count_reviews(runs: list[dict[str, Any]]) -> int:
    """Reviews that finished with a result (the inbox counts the same way)."""
    return sum(1 for r in runs if r.get("status") in _REVIEWED_STATUSES)


def build_panel(
    *,
    repo: str,
    pr_number: int,
    runs: list[dict[str, Any]],
    findings: list[dict[str, Any]],
    events: list[dict[str, Any]],
    jobs: list[dict[str, Any]],
    replies: list[dict[str, Any]] | None = None,
    pr_meta: dict[str, Any] | None = None,
    narrative: dict[str, Any] | None = None,
) -> ReviewPanelResponse:
    latest = pick_latest_run(runs)
    run_out: PanelRun | None = None
    if latest is not None:
        run_id = str(latest["id"])
        usage = next(
            (
                _as_dict(j.get("usage")) or None
                for j in jobs
                if j.get("kind") == "review" and _str_or_none(j.get("run_id")) == run_id
            ),
            None,
        )
        run_out = PanelRun(
            id=run_id,
            status=str(latest["status"]),
            status_reason=latest.get("status_reason"),
            head_sha=str(latest["head_sha"]),
            base_sha=latest.get("base_sha"),
            score=latest.get("confidence_score"),
            runner=latest.get("runner"),
            model=latest.get("model"),
            mode=latest.get("mode"),
            trigger=latest.get("trigger"),
            summary_md=latest.get("summary_md") or "",
            findings_count=latest.get("findings_count") or 0,
            files_total=latest.get("files_total") or 0,
            files_reviewed=latest.get("files_reviewed") or 0,
            usage=usage,
            created_at=latest.get("created_at"),
            posted_at=latest.get("posted_at"),
        )

    by_finding: dict[str, list[dict[str, Any]]] = {}
    for event in events:
        by_finding.setdefault(str(event["finding_id"]), []).append(event)

    replies_by_finding = attach_replies(findings, replies or [])
    findings_out: list[PanelFinding] = []
    for f in findings:
        fid = str(f["id"])
        f_events = sorted(by_finding.get(fid, []), key=lambda e: e.get("seq", 0))
        explanation, fallback = explanation_for(f, f_events)
        findings_out.append(
            PanelFinding(
                id=fid,
                fingerprint=str(f["fingerprint"]),
                severity=str(f["severity"]),
                category=f.get("category"),
                title=str(f.get("title") or ""),
                status=str(f["status"]),
                status_source=f.get("status_source"),
                status_reason=f.get("status_reason"),
                blocking=bool(f.get("blocking")),
                path=str(f["path"]),
                start_line=int(f["start_line"]),
                end_line=f.get("end_line"),
                github_comment_url=comment_url(repo, pr_number, f.get("github_comment_id")),
                resolved_by_bot_sha=f.get("resolved_by_bot_sha"),
                anchor_head_sha=_str_or_none(f.get("last_seen_head_sha")),
                disputed_by_human=bool(f.get("disputed_by_human") or False),
                explanation_md=explanation,
                explanation_is_fallback=fallback,
                events=[
                    PanelEvent(
                        seq=int(e.get("seq", 0)),
                        event=str(e["event"]),
                        actor=e.get("actor"),
                        payload=_as_dict(e.get("payload")),
                        created_at=e.get("created_at"),
                    )
                    for e in f_events
                ],
                side=f.get("side"),
                body=str(f.get("body") or ""),
                existing_code=str(f.get("existing_code") or ""),
                evidence=_as_list(f.get("evidence")),
                fix_prompt=str(f.get("fix_prompt") or ""),
                suggestion=f.get("suggestion"),
                confidence=_int_or_none(f.get("confidence")),
                claims_to_check=_as_list(f.get("claims_to_check")),
                taxonomy_class=f.get("taxonomy_class"),
                verification=f.get("verification"),
                replies=finding_replies(replies_by_finding.get(fid, []), f_events),
            )
        )

    jobs_out = [
        PanelJob(
            id=_str_or_none(j.get("id")),
            kind=str(j["kind"]),
            status=str(j["status"]),
            reason=j.get("status_reason"),
            head_sha=j.get("head_sha"),
            created_at=j.get("created_at"),
            updated_at=j.get("updated_at"),
        )
        for j in jobs
    ]
    return ReviewPanelResponse(
        repo=repo,
        pr_number=pr_number,
        run=run_out,
        findings=findings_out,
        jobs=jobs_out,
        pr=panel_pull_request(pr_meta),
        review_count=count_reviews(runs),
        narrative=narrative,
        narrative_status=narrative_status(
            narrative, jobs, str(latest["id"]) if latest is not None else None
        ),
    )


def inbox_item(row: dict[str, Any]) -> InboxItem:
    return InboxItem(
        repo=str(row["repo"]),
        pr_number=int(row["pr_number"]),
        title=row.get("title"),
        author=row.get("author_login"),
        head_branch=row.get("head_branch"),
        base_branch=row.get("base_branch") or row.get("base_ref"),
        state=row.get("pr_state"),
        draft=bool(row.get("draft")),
        additions=_int_or_none(row.get("additions")),
        deletions=_int_or_none(row.get("deletions")),
        url=row.get("url") or None,
        run_id=str(row["run_id"]),
        run_status=str(row["run_status"]),
        run_status_reason=row.get("run_status_reason"),
        head_sha=str(row["head_sha"]),
        score=_int_or_none(row.get("confidence_score")),
        review_count=int(row.get("review_count") or 0),
        open_counts=InboxSeverityCounts(
            **{s: int(row.get(f"open_{s.lower()}") or 0) for s in INBOX_SEVERITIES}
        ),
        open_total=int(row.get("open_total") or 0),
        blocking_count=int(row.get("blocking_open") or 0),
        job_active=bool(row.get("job_active")),
        updated_at=row.get("activity_at") or row.get("run_updated_at"),
        pr_head_sha=row.get("pr_head_sha") or None,
    )


@dataclass(frozen=True)
class PanelRows:
    """Everything the panel is built from, as stored (one PR)."""

    repo: str
    pr_number: int
    runs: list[dict[str, Any]]
    findings: list[dict[str, Any]]
    events: list[dict[str, Any]]
    jobs: list[dict[str, Any]]
    replies: list[dict[str, Any]]
    pr_meta: dict[str, Any] | None
    narrative: dict[str, Any] | None = None

    def build(self, runs: list[dict[str, Any]] | None = None) -> ReviewPanelResponse:
        """The panel; ``runs`` narrows which run is "latest" (``review_count`` keeps them all)."""
        panel = build_panel(
            repo=self.repo,
            pr_number=self.pr_number,
            runs=self.runs if runs is None else runs,
            findings=self.findings,
            events=self.events,
            jobs=self.jobs,
            replies=self.replies,
            pr_meta=self.pr_meta,
            narrative=self.narrative,
        )
        if runs is not None:
            panel.review_count = count_reviews(self.runs)
        return panel


async def load_panel_rows(
    store: Any, jobs_reader: JobsReader, *, repo: str, pr_number: int, tenant_id: str
) -> PanelRows:
    """Read one PR's runs, findings, events, jobs, replies and cached metadata.

    Shared by the panel route and the review MCP (``neura.reviews_mcp``), so both read the same
    rows the same way. ``repo`` is ``owner/name``; it is lowercased here.
    """
    full_name = repo.lower()
    runs = await store.list_runs(repo=full_name, pr_number=pr_number, tenant_id=tenant_id)
    findings = await store.list_findings(repo=full_name, pr_number=pr_number, tenant_id=tenant_id)
    events = (
        await store.list_finding_events([f["id"] for f in findings], tenant_id=tenant_id)
        if findings
        else []
    )
    jobs = await jobs_reader.list_jobs(repo=full_name, pr_number=pr_number, tenant_id=tenant_id)
    replies = (
        await store.list_finding_replies(repo=full_name, pr_number=pr_number, tenant_id=tenant_id)
        if findings
        else []
    )
    pr_meta = await store.get_pr_meta(repo=full_name, pr_number=pr_number, tenant_id=tenant_id)
    latest = pick_latest_run(runs)
    narrative = await _narrative_for(
        store,
        repo=full_name,
        pr_number=pr_number,
        tenant_id=tenant_id,
        run_id=str(latest["id"]) if latest is not None else None,
    )
    return PanelRows(
        full_name, pr_number, runs, findings, events, jobs, replies, pr_meta, narrative
    )


async def _narrative_for(
    store: Any, *, repo: str, pr_number: int, tenant_id: str, run_id: str | None
) -> dict[str, Any] | None:
    """The latest run's narrative (A7.1), else the PR's newest narrated run's (an older head),
    else None. A store without narratives, or a database before migration 100, reads as none."""
    row = None
    by_run = getattr(store, "get_narrative", None)
    if run_id is not None and callable(by_run):
        row = await by_run(run_id, tenant_id=tenant_id)
    reader = getattr(store, "latest_narrative", None)
    if row is None and callable(reader):
        row = await reader(repo=repo, pr_number=pr_number, tenant_id=tenant_id)
    doc = (row or {}).get("doc")
    return dict(doc) if isinstance(doc, Mapping) else None


# ----------------------------------------------------------------------- route


@reviews_panel_router.get(
    "/api/reviews/panel/{owner}/{repo}/{pr}",
    response_model=ReviewPanelResponse,
    dependencies=[Depends(read_rate_limit_dependency)],
)
async def get_review_panel(
    request: Request,
    owner: Annotated[str, Path(pattern=GITHUB_NAME_PATTERN)],
    repo: Annotated[str, Path(pattern=GITHUB_NAME_PATTERN)],
    pr: Annotated[int, Path(ge=1, le=MAX_PG_INTEGER)],
) -> ReviewPanelResponse:
    """Latest run, findings with events and explanations, and jobs for one PR."""
    _require_user(request)
    full_name = f"{owner}/{repo}".lower()
    rows = await load_panel_rows(
        _review_repo(request),
        _jobs_reader(request),
        repo=full_name,
        pr_number=pr,
        tenant_id=_tenant_id(request),
    )
    if rows.pr_meta is None and (rows.runs or rows.findings):
        _schedule_backfill(request, [(full_name, pr)])
    return rows.build()


_REPO_FILTER_PATTERN = r"^[A-Za-z0-9_.-]{1,100}/[A-Za-z0-9_.-]{1,100}$"
MAX_INBOX_PAGE = 100
# Search limits; the inbox client applies the same (``lib/reviews/filters.ts``).
MAX_INBOX_WORDS = 8
MAX_INBOX_QUERY_CHARS = 300


@reviews_panel_router.get(
    "/api/reviews/inbox",
    response_model=InboxResponse,
    dependencies=[Depends(read_rate_limit_dependency)],
)
async def get_review_inbox(
    request: Request,
    repo: Annotated[str | None, Query(pattern=_REPO_FILTER_PATTERN)] = None,
    author: Annotated[str | None, Query(min_length=1, max_length=100)] = None,
    state: Annotated[str, Query(pattern="^(open|closed|all)$")] = "open",
    min_score: Annotated[int | None, Query(ge=1, le=5)] = None,
    max_score: Annotated[int | None, Query(ge=1, le=5)] = None,
    severity: Annotated[list[str] | None, Query(max_length=4)] = None,
    q: Annotated[str | None, Query(max_length=MAX_INBOX_QUERY_CHARS)] = None,
    limit: Annotated[int, Query(ge=1, le=MAX_INBOX_PAGE)] = 50,
    offset: Annotated[int, Query(ge=0, le=100_000)] = 0,
) -> InboxResponse:
    """PRs with a review run, newest activity first, with merge-relevant counts."""
    _require_user(request)
    # Repeated (?severity=P0&severity=P1) or comma-separated (?severity=P0,P1).
    severities = tuple(
        dict.fromkeys(
            part.strip().upper() for s in severity or () for part in s.split(",") if part.strip()
        )
    )
    unknown = [s for s in severities if s not in INBOX_SEVERITIES]
    if unknown:
        raise HTTPException(422, f"unknown severity: {', '.join(unknown)}")
    filters = InboxFilters(
        repo=repo.lower() if repo else None,
        author=author,
        state=state,
        min_score=min_score,
        max_score=max_score,
        severities=severities,
        # Searched before paging, so a match on another page is found.
        text=tuple(dict.fromkeys(w.lower() for w in (q or "").split()))[:MAX_INBOX_WORDS],
        limit=limit,
        offset=offset,
    )
    rows, total = await _review_repo(request).list_inbox(filters, tenant_id=_tenant_id(request))
    _schedule_backfill(
        request, [(str(r["repo"]), int(r["pr_number"])) for r in rows if r.get("title") is None]
    )
    return InboxResponse(
        items=[inbox_item(r) for r in rows], total=total, limit=limit, offset=offset
    )


# ``owner/repo/number``. Names match GitHub's; the number is a Postgres int.
_PR_REF = re.compile(
    rf"^({GITHUB_NAME_PATTERN[1:-1]})/({GITHUB_NAME_PATTERN[1:-1]})/([1-9]\d{{0,9}})$"
)
MAX_PR_SESSION_REFS = 100
MAX_SESSIONS_PER_PR = 25


def parse_pr_refs(raw: Sequence[str]) -> list[tuple[str, str, int]]:
    """``owner/repo/number`` query values, lower-cased and de-duplicated, in order."""
    if len(raw) > MAX_PR_SESSION_REFS:
        raise HTTPException(422, f"at most {MAX_PR_SESSION_REFS} pr values")
    seen: set[tuple[str, str, int]] = set()
    parsed: list[tuple[str, str, int]] = []
    for item in raw:
        match = _PR_REF.fullmatch(item.strip())
        if match is None:
            raise HTTPException(422, "pr must be owner/repo/number")
        number = int(match.group(3))
        if number > MAX_PG_INTEGER:
            raise HTTPException(422, "pr number is out of range")
        key = (match.group(1).lower(), match.group(2).lower(), number)
        if key in seen:
            continue
        seen.add(key)
        parsed.append(key)
    return parsed


def _orphan_reason(value: Any) -> OrphanReason | None:
    if value in ("parent_not_captured", "automated"):
        return value
    return None


def group_pr_session_rows(rows: Sequence[Mapping[str, Any]]) -> list[ReviewPrSessionGroup]:
    """Shape ``TelemetrySessionRepository.list_pr_sessions`` rows, PR by PR."""
    order: list[tuple[str, int]] = []
    grouped: dict[tuple[str, int], list[ReviewPrSession]] = {}
    counts: dict[tuple[str, int], int] = {}
    for row in rows:
        repo = f"{row['repo_owner']}/{row['repo_name']}"
        number = int(row["pr_number"])
        key = (repo, number)
        if key not in grouped:
            order.append(key)
            grouped[key] = []
            counts[key] = int(row["session_count"])
        grouped[key].append(
            ReviewPrSession(
                session_id=str(row["session_id"]),
                user_id=row.get("user_id"),
                digest_title=row.get("digest_title"),
                first_prompt_preview=row.get("first_prompt_preview"),
                tool=row.get("tool"),
                kind=row.get("kind"),
                parent_external_id=row.get("parent_external_id"),
                orphan_reason=_orphan_reason(row.get("orphan_reason")),
                started_at=row.get("started_at"),
                last_event_at=row.get("last_event_at"),
                source=str(row["source"]),
                confidence=str(row["confidence"]),
                evidence=str(row.get("evidence") or ""),
                linked_session_count=int(row.get("linked_session_count") or 1),
            )
        )
    return [
        ReviewPrSessionGroup(
            repo=repo,
            pr_number=number,
            session_count=counts[(repo, number)],
            sessions=grouped[(repo, number)],
        )
        for repo, number in order
    ]


def _telemetry_sessions(request: Request) -> Any:
    ctx = _ctx(request)
    return getattr(ctx, "telemetry_session_repo", None) if ctx else None


async def _name_session_owners(request: Request, groups: Sequence[ReviewPrSessionGroup]) -> None:
    """Fill ``owner_name`` from the main DB. A miss leaves the row unnamed."""
    from neura.server.api_telemetry import transcript_owner_names

    names = await transcript_owner_names(
        _ctx(request), (s.user_id for group in groups for s in group.sessions)
    )
    for group in groups:
        for session in group.sessions:
            if session.user_id:
                session.owner_name = names.get(session.user_id)


@reviews_panel_router.get(
    "/api/reviews/pr-sessions",
    response_model=ReviewPrSessionsResponse,
    dependencies=[Depends(read_rate_limit_dependency)],
)
async def get_review_pr_sessions(
    request: Request,
    pr: Annotated[list[str] | None, Query()] = None,
    per_pr: Annotated[int, Query(ge=1, le=MAX_SESSIONS_PER_PR)] = 8,
) -> ReviewPrSessionsResponse:
    """Coding sessions involved in the given pull requests.

    Repeat ``pr=owner/repo/number`` (the inbox's current page, or one PR).
    Each session is the family root. Open it as that transcript. A run folded
    under a captured parent is counted on ``linked_session_count`` and is not
    its own row. A root an agent or a program started is still listed;
    ``orphan_reason`` says so. ``available`` is false when session storage
    cannot be read; the review page still renders.
    """
    _require_user(request)
    refs = parse_pr_refs(pr or [])
    if not refs:
        return ReviewPrSessionsResponse(available=True, items=[])
    repo = _telemetry_sessions(request)
    if repo is None:
        return ReviewPrSessionsResponse(available=False, items=[])
    try:
        rows = await repo.list_pr_sessions(refs, per_pr=per_pr)
    except Exception:
        log.warning("reviews.pr_sessions_failed", exc_info=True)
        return ReviewPrSessionsResponse(available=False, items=[])
    groups = group_pr_session_rows(rows)
    await _name_session_owners(request, groups)
    return ReviewPrSessionsResponse(available=True, items=groups)
