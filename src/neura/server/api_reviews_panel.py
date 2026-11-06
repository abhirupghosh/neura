"""neura-review panel read API for the Neura PR Companion (live contract 3.7).

``GET /api/reviews/panel/{owner}/{repo}/{pr}`` returns one PR's review state in
the shape the panel renders: the latest run, every finding with its status,
event history and the newest explanation, and the review jobs the worker ran.

Read-only by construction: this module only issues ``SELECT`` statements
against ``review_runs``, ``review_findings``, ``review_finding_events`` and
``review_jobs``. It never calls GitHub or the worker.

Auth: any authenticated, active Neura user (a personal bearer or the dashboard
proxy's signed user). The shared service token alone carries no user and is
refused, like the other PR Companion reads.
"""

from __future__ import annotations

import json
from datetime import datetime
from typing import Annotated, Any, Protocol

import structlog
from fastapi import APIRouter, Depends, HTTPException, Path, Request
from pydantic import BaseModel

from neura.db.connection import PoolNotConnectedError, translate_placeholders
from neura.db.repositories.review_repo import ReviewRepository
from neura.db.tenant_context import DEFAULT_TENANT_ID, tenant_scope
from neura.reviews.validation import GITHUB_NAME_PATTERN, MAX_PG_INTEGER
from neura.server.api_auth import read_rate_limit_dependency
from neura.server.authz import user_value

log = structlog.get_logger(__name__)

reviews_panel_router = APIRouter(tags=["reviews"])

# The finding event WP-C writes for each ``explain`` tool output (contract 3.7).
EXPLANATION_EVENT = "explanation"
MAX_JOBS = 50
_RUN_SKIP = frozenset({"superseded"})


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
    disputed_by_human: bool = False
    explanation_md: str
    explanation_is_fallback: bool
    events: list[PanelEvent]


class PanelJob(BaseModel):
    id: str | None = None
    kind: str
    status: str
    reason: str | None = None
    head_sha: str | None = None
    created_at: datetime | None = None
    updated_at: datetime | None = None


class ReviewPanelResponse(BaseModel):
    repo: str
    pr_number: int
    run: PanelRun | None
    findings: list[PanelFinding]
    jobs: list[PanelJob]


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


def build_panel(
    *,
    repo: str,
    pr_number: int,
    runs: list[dict[str, Any]],
    findings: list[dict[str, Any]],
    events: list[dict[str, Any]],
    jobs: list[dict[str, Any]],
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
        repo=repo, pr_number=pr_number, run=run_out, findings=findings_out, jobs=jobs_out
    )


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
    tenant_id = _tenant_id(request)
    full_name = f"{owner}/{repo}".lower()
    store = _review_repo(request)
    runs = await store.list_runs(repo=full_name, pr_number=pr, tenant_id=tenant_id)
    findings = await store.list_findings(repo=full_name, pr_number=pr, tenant_id=tenant_id)
    events = (
        await store.list_finding_events([f["id"] for f in findings], tenant_id=tenant_id)
        if findings
        else []
    )
    jobs = await _jobs_reader(request).list_jobs(repo=full_name, pr_number=pr, tenant_id=tenant_id)
    return build_panel(
        repo=full_name, pr_number=pr, runs=runs, findings=findings, events=events, jobs=jobs
    )
