"""Insights in ``/productivity`` (project 033) — ``/api/productivity/insights``, ``/themes``.

Implements the API contract in ``docs/projects/033-prompt-quality-and-rework/insights-ui.md``.
Same scope rule as the rest of ``/api/productivity`` (:func:`_resolve_user_ids`): omitted
``user_ids`` → the caller; anyone else or ``all`` → admin only. Examples (prompt text,
review comments) therefore only ever reach the person themselves or an admin.

``compare=team`` computes the panel for every user with data in the window and returns
only the median numbers — never who contributed. All math is in
:mod:`neura.telemetry.insights` and :mod:`neura.github.review_themes`; this module loads
rows (telemetry DB and main DB separately, joined in Python — ADR-0023) and shapes the
response.
"""

from __future__ import annotations

import base64
import json
from collections import defaultdict
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from typing import Any, Literal

import structlog
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, ConfigDict, Field

from neura.github import review_themes
from neura.server.api_auth import api_auth_dependency, read_rate_limit_dependency
from neura.server.api_productivity import (
    FromParam,
    _db_errors,
    _encode_cursor,
    _gh_repo,
    _github_logins,
    _repo,
    _resolve_user_ids,
    _window,
    _zone,
)
from neura.telemetry import insights as ins

log = structlog.get_logger(__name__)

insights_router = APIRouter(
    prefix="/api/productivity",
    tags=["productivity"],
    dependencies=[Depends(read_rate_limit_dependency), Depends(api_auth_dependency)],
)

MAX_EXAMPLES = 50
MAX_THEMES = 100
Panel = Literal["clarity", "sessions", "review"]
Compare = Literal["none", "team", "thirds"]


# ---------------------------------------------------------------------------
# Models
# ---------------------------------------------------------------------------


class InsightHeadline(BaseModel):
    value: float | None
    unit: Literal["pct", "score", "count"]
    label: str
    team_median: float | None = None


class InsightRow(BaseModel):
    key: str
    label: str
    value: float | None
    n: int
    compare_value: float | None = None
    team_median: float | None = None
    lift: float | None = None
    estimated: bool


class InsightsResponse(BaseModel):
    panel: Panel
    lens: str
    compare: Compare
    estimated: bool
    n: int
    enough_data: bool
    headline: InsightHeadline
    takeaway: str | None
    rows: list[InsightRow]


class PromptExample(BaseModel):
    session_id: str
    prompt_index: int
    ts: datetime
    tool: str | None
    repo: str | None
    text: str | None
    spec_score: float | None
    criteria: dict[str, float | None]
    task_type: str | None = None
    outcome: str | None
    matches: dict[str, list[str]] | None = None


class SessionExample(BaseModel):
    session_id: str
    ts: datetime | None
    tool: str | None
    repo: str | None
    outcome: str | None
    outcome_confidence: float | None
    first_prompt_preview: str | None
    failure_modes: list[str]
    prompts: int
    clarity: float | None = None


class PrRef(BaseModel):
    repo: str
    number: int
    title: str
    url: str


class ReviewExample(BaseModel):
    comment_id: str
    ts: datetime | None
    pr: PrRef
    body_preview: str
    path: str | None
    reviewer_kind: str
    class_: str | None = Field(None, alias="class")
    cause: str
    preventable_p: float | None
    missing: str | None
    originating_prompt_preview: str | None

    model_config = ConfigDict(populate_by_name=True)


class ThemeExemplar(BaseModel):
    comment_id: str
    pr_url: str
    path: str | None
    body_preview: str


class ThemeDraft(BaseModel):
    target: Literal["claude_rule", "agents_md", "checklist", "prompt_habit"]
    path_glob: str
    markdown: str


class ThemeItem(BaseModel):
    id: str
    title: str
    slip_type: str
    path_area: str
    n_comments: int
    n_prs: int
    n_authors: int
    addressed_rate: float | None
    preventable_share: float
    score: float
    last_seen: datetime | None
    exemplars: list[ThemeExemplar]
    draft: ThemeDraft


class ExamplesResponse(BaseModel):
    items: list[dict[str, Any]]
    next_cursor: str | None


class ThemesResponse(BaseModel):
    items: list[ThemeItem]


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _lens(panel: str, lens: str | None) -> str:
    allowed = ins.PANELS[panel]
    if lens is None:
        return allowed[0]
    if lens not in allowed:
        raise HTTPException(400, f"lens for panel {panel!r} must be one of {', '.join(allowed)}")
    return lens


def _decode(cursor: str | None, n: int) -> list[Any] | None:
    if not cursor:
        return None
    try:
        raw = json.loads(base64.urlsafe_b64decode(cursor + "=" * (-len(cursor) % 4)))
        if not isinstance(raw, list) or len(raw) != n:
            raise ValueError("shape")
        return raw
    except (ValueError, TypeError, json.JSONDecodeError):
        raise HTTPException(400, "Invalid cursor") from None


def _offset(cursor: str | None) -> int:
    raw = _decode(cursor, 1)
    if raw is None:
        return 0
    if not isinstance(raw[0], int) or raw[0] < 0:
        raise HTTPException(400, "Invalid cursor")
    return raw[0]


def _json(value: Any) -> Any:
    if isinstance(value, str | bytes):
        try:
            return json.loads(value)
        except ValueError:
            return None
    return value


def _by_user(sessions: Mapping[str, ins.Session]) -> dict[str, list[ins.Session]]:
    out: dict[str, list[ins.Session]] = defaultdict(list)
    for s in sessions.values():
        out[s.user_id].append(s)
    return out


async def _load_sessions(
    request: Request, scope: Sequence[str] | None, start: datetime, end: datetime
) -> dict[str, ins.Session]:
    repo = _repo(request)
    with _db_errors():
        prompt_rows = await repo.insight_prompt_rows(scope, start, end)
        session_rows = await repo.insight_sessions(scope, start, end)
    return ins.build_sessions(prompt_rows, session_rows)


def _annotate(comment: dict[str, Any]) -> dict[str, Any]:
    linked = bool(comment.get("evaluated")) and bool(comment.get("originating_session_ids"))
    comment["linked"] = linked
    comment["cause"] = ins.map_cause(
        comment.get("preventable_p"), comment.get("missing"), comment.get("class"), linked
    )
    return comment


async def _load_comments(
    request: Request, scope: Sequence[str] | None, start: datetime, end: datetime
) -> tuple[list[dict[str, Any]], dict[str, str]]:
    """Eligible review comments on PRs authored by the scope, plus ``login -> user_id``."""
    gh = _gh_repo(request)
    logins, login_to_user = await _github_logins(request, scope)
    if gh is None or not logins:
        return [], login_to_user
    with _db_errors():
        rows = await gh.review_comments(list(logins.values()), start, end)
    return [_annotate(dict(r)) for r in rows], login_to_user


def _core(
    panel: str,
    lens: str,
    sessions: Sequence[ins.Session],
    comments: Sequence[Mapping[str, Any]],
    themes: Sequence[Mapping[str, Any]],
) -> ins.Core:
    if panel == "clarity":
        return ins.clarity_core(sessions, lens)
    if panel == "sessions":
        return ins.sessions_core(sessions, lens)
    return ins.review_core(comments, lens, themes)


def _themes_for(comments: Sequence[Mapping[str, Any]], end: datetime, limit: int | None = None):
    return review_themes.build_themes(comments, now=end, limit=limit)


# ---------------------------------------------------------------------------
# GET /insights
# ---------------------------------------------------------------------------


@insights_router.get("/insights", response_model=InsightsResponse)
async def get_insights(
    request: Request,
    panel: Panel,
    lens: str | None = None,
    compare: Compare = "none",
    user_ids: str | None = None,
    from_: FromParam = None,
    to: datetime | None = None,
    tz: str = "UTC",
) -> InsightsResponse:
    lens = _lens(panel, lens)
    scope = await _resolve_user_ids(request, user_ids)
    start, end = _window(from_, to)
    _zone(tz)
    team = compare == "team"
    # With compare=team, load org-wide once and slice the scope out of it.
    load_scope = None if team else scope

    sessions_all: dict[str, ins.Session] = {}
    comments_all: list[dict[str, Any]] = []
    login_to_user: dict[str, str] = {}
    need_sessions = panel != "review" or compare == "thirds"
    if need_sessions:
        sessions_all = await _load_sessions(request, load_scope, start, end)
    if panel == "review":
        comments_all, login_to_user = await _load_comments(request, load_scope, start, end)

    wanted = set(scope) if scope is not None else None

    def in_scope(uid: str | None) -> bool:
        return wanted is None or uid in wanted

    sessions = [s for s in sessions_all.values() if in_scope(s.user_id)]
    comments = [c for c in comments_all if in_scope(login_to_user.get(c.get("pr_author") or ""))]
    themes = _themes_for(comments, end, 10) if (panel, lens) == ("review", "themes") else []

    core = _core(panel, lens, sessions, comments, themes)

    if compare == "thirds" and lens not in ("by_clarity", "themes"):
        top, bottom = ins.thirds(sessions)
        if panel == "review":
            top_ids = {s.session_id for s in top}
            bottom_ids = {s.session_id for s in bottom}
            top_c = [c for c in comments if top_ids & set(c["originating_session_ids"])]
            bot_c = [c for c in comments if bottom_ids & set(c["originating_session_ids"])]
            top_core, bot_core = ins.review_core(top_c, lens), ins.review_core(bot_c, lens)
        else:
            top_core = _core(panel, lens, top, [], [])
            bot_core = _core(panel, lens, bottom, [], [])
        top_rows = {r.key: r for r in ins.suppress(top_core).rows}
        rows = []
        for r in core.rows:
            t = top_rows.get(r.key)
            rows.append(
                ins.Row(
                    r.key,
                    r.label,
                    t.value if t else None,
                    t.n if t else 0,
                    t.basis if t else 0,
                    lift=t.lift if t else None,
                )
            )
        core = ins.with_compare(ins.Core(core.headline, core.n, rows), bot_core)

    head_median: float | None = None
    row_medians: dict[str, float | None] = {}
    if team:
        per_user: dict[str, ins.Core] = {}
        if panel == "review":
            by_user: dict[str, list[Mapping[str, Any]]] = defaultdict(list)
            for c in comments_all:
                uid = login_to_user.get(c.get("pr_author") or "")
                if uid:
                    by_user[uid].append(c)
            for uid, cs in by_user.items():
                th = _themes_for(cs, end, 10) if lens == "themes" else []
                per_user[uid] = ins.review_core(cs, lens, th)
        else:
            for uid, ss in _by_user(sessions_all).items():
                per_user[uid] = _core(panel, lens, ss, [], [])
        head_median, row_medians = ins.team_median(per_user)

    shown = ins.suppress(core)
    unit, label, estimated = ins.HEADLINES[(panel, lens)]
    enough = core.n >= ins.MIN_N
    rows_out = [
        InsightRow(
            key=r.key,
            label=r.label,
            value=r.value,
            n=r.n,
            compare_value=row_medians.get(r.key) if team else r.compare_value,
            team_median=row_medians.get(r.key) if team else None,
            lift=r.lift,
            estimated=estimated,
        )
        for r in shown.rows
    ]
    return InsightsResponse(
        panel=panel,
        lens=lens,
        compare=compare,
        estimated=estimated,
        n=core.n,
        enough_data=enough,
        headline=InsightHeadline(
            value=shown.headline,
            unit=unit,  # type: ignore[arg-type]
            label=label,
            team_median=head_median if team else None,
        ),
        takeaway=ins.takeaway(panel, lens, shown) if enough else None,
        rows=rows_out,
    )


# ---------------------------------------------------------------------------
# GET /insights/examples
# ---------------------------------------------------------------------------


@insights_router.get("/insights/examples", response_model=ExamplesResponse)
async def get_insight_examples(
    request: Request,
    panel: Panel,
    lens: str | None = None,
    key: str | None = None,
    user_ids: str | None = None,
    from_: FromParam = None,
    to: datetime | None = None,
    order: Literal["asc", "desc"] = "asc",
    limit: int = Query(20, ge=1, le=MAX_EXAMPLES),
    cursor: str | None = None,
) -> ExamplesResponse:
    lens = _lens(panel, lens)
    scope = await _resolve_user_ids(request, user_ids)
    start, end = _window(from_, to)
    if panel == "clarity":
        return await _prompt_examples(request, scope, start, end, lens, key, order, limit, cursor)
    if panel == "sessions":
        return await _session_examples(request, scope, start, end, lens, key, limit, cursor)
    return await _review_examples(request, scope, start, end, lens, key, limit, cursor)


async def _prompt_examples(
    request: Request,
    scope: Sequence[str] | None,
    start: datetime,
    end: datetime,
    lens: str,
    key: str | None,
    order: str,
    limit: int,
    cursor: str | None,
) -> ExamplesResponse:
    missing = task = None
    if key is not None:
        if lens in ("coverage", "impact"):
            if key not in ins.CRITERIA:
                raise HTTPException(400, f"key must be one of {', '.join(ins.CRITERIA)}")
            missing = key
        else:
            task = key
    raw = _decode(cursor, 3)
    if raw is not None and not (
        isinstance(raw[0], int | float) and isinstance(raw[1], str) and isinstance(raw[2], int)
    ):
        raise HTTPException(400, "Invalid cursor")
    with _db_errors():
        rows = await _repo(request).insight_prompt_examples(
            scope,
            start,
            end,
            missing_criterion=missing,
            task_type=task,
            descending=order == "desc",
            cursor=tuple(raw) if raw else None,
            limit=limit + 1,
        )
    more = len(rows) > limit
    rows = rows[:limit]
    items = []
    for r in rows:
        probs = _json(r.get("spec_criteria_probs")) or {}
        matches = _json(r.get("matches"))
        items.append(
            PromptExample(
                session_id=r["session_id"],
                prompt_index=r["prompt_index"],
                ts=r["occurred_at"],
                tool=r.get("tool"),
                repo=r.get("repo_label"),
                text=r.get("preview"),
                spec_score=r.get("spec_score"),
                criteria={c: _float(probs.get(c)) for c in ins.CRITERIA},
                task_type=r.get("task_type"),
                outcome=r.get("outcome"),
                matches=matches if isinstance(matches, dict) and matches else None,
            ).model_dump(mode="json")
        )
    nxt = None
    if more and rows:
        last = rows[-1]
        nxt = _encode_cursor([last["spec_score"], last["session_id"], last["prompt_index"]])
    return ExamplesResponse(items=items, next_cursor=nxt)


def _float(value: Any) -> float | None:
    try:
        return round(float(value), 3) if value is not None else None
    except (TypeError, ValueError):
        return None


def _page_slice(items: list[Any], limit: int, cursor: str | None) -> tuple[list[Any], str | None]:
    off = _offset(cursor)
    page = items[off : off + limit]
    nxt = _encode_cursor([off + limit]) if off + limit < len(items) else None
    return page, nxt


async def _session_examples(
    request: Request,
    scope: Sequence[str] | None,
    start: datetime,
    end: datetime,
    lens: str,
    key: str | None,
    limit: int,
    cursor: str | None,
) -> ExamplesResponse:
    repo = _repo(request)
    with _db_errors():
        session_rows = await repo.insight_sessions(scope, start, end)
        prompt_rows = await repo.insight_prompt_rows(scope, start, end)
    built = ins.build_sessions(prompt_rows, session_rows)
    rows = list(session_rows)
    if lens == "outcomes":
        rows = [r for r in rows if key is None or r.get("outcome") == key]
    elif lens == "failure_modes":
        rows = [r for r in rows if (r.get("modes") or []) and (key is None or key in r["modes"])]
    else:  # by_clarity: sessions in the top and bottom thirds, clearest first
        top, bottom = ins.thirds([s for s in built.values() if s.outcome is not None])
        ids = [s.session_id for s in [*top, *reversed(bottom)]]
        by_id = {r["session_id"]: r for r in rows}
        rows = [by_id[i] for i in ids if i in by_id]
        rows = [r for r in rows if key is None or r.get("outcome") == key]
    page, nxt = _page_slice(rows, limit, cursor)
    with _db_errors():
        previews = await repo.first_prompt_previews([r["session_id"] for r in page])
    items = []
    for r in page:
        s = built.get(r["session_id"])
        items.append(
            SessionExample(
                session_id=r["session_id"],
                ts=r.get("last_active_at"),
                tool=r.get("tool"),
                repo=r.get("repo_label"),
                outcome=r.get("outcome"),
                outcome_confidence=_float(r.get("outcome_confidence")),
                first_prompt_preview=previews.get(r["session_id"]),
                failure_modes=list(r.get("modes") or []),
                prompts=int(r.get("human_prompts") or 0),
                clarity=round(s.clarity, 1) if s and s.clarity is not None else None,
            ).model_dump(mode="json")
        )
    return ExamplesResponse(items=items, next_cursor=nxt)


def _missing_bucket(c: Mapping[str, Any]) -> str:
    m = c.get("missing")
    return m if m in ins.MISSING_KEYS else "requirement"


async def _review_examples(
    request: Request,
    scope: Sequence[str] | None,
    start: datetime,
    end: datetime,
    lens: str,
    key: str | None,
    limit: int,
    cursor: str | None,
) -> ExamplesResponse:
    comments, _ = await _load_comments(request, scope, start, end)
    if lens == "themes":
        themes = _themes_for(comments, end)
        if key is not None:
            themes = [t for t in themes if t["id"] == key]
        page, nxt = _page_slice(themes, limit, cursor)
        items = [ThemeItem.model_validate(t).model_dump(mode="json") for t in page]
        return ExamplesResponse(items=items, next_cursor=nxt)
    if lens == "causes":
        rows = [c for c in comments if key is None or c["cause"] == key]
    else:  # preventable
        rows = [
            c
            for c in comments
            if c["linked"]
            and (c.get("preventable_p") or 0.0) >= ins.PREVENTABLE_THRESHOLD
            and (key is None or _missing_bucket(c) == key)
        ]
    page, nxt = _page_slice(rows, limit, cursor)
    session_ids = [sid for c in page for sid in (c.get("originating_session_ids") or [])]
    previews: dict[str, str] = {}
    if session_ids:
        # Previews are decoration: a telemetry-DB failure must not hide the comments.
        try:
            previews = await _repo(request).first_prompt_previews(session_ids)
        except Exception:
            log.warning("productivity.insights_prompt_previews_failed", exc_info=True)
    items = []
    for c in page:
        preview = next(
            (previews[s] for s in (c.get("originating_session_ids") or []) if s in previews), None
        )
        items.append(
            ReviewExample(
                comment_id=c["comment_id"],
                ts=c.get("ts"),
                pr=PrRef(
                    repo=c.get("repo_full_name") or "",
                    number=int(c.get("pr_number") or 0),
                    title=c.get("pr_title") or "",
                    url=c.get("pr_url") or "",
                ),
                body_preview=review_themes.preview(c.get("body")),
                path=c.get("path"),
                reviewer_kind=c.get("reviewer_kind") or "unknown",
                class_=c.get("class"),
                cause=c["cause"],
                preventable_p=_float(c.get("preventable_p")),
                missing=c.get("missing"),
                originating_prompt_preview=preview,
            ).model_dump(mode="json", by_alias=True)
        )
    return ExamplesResponse(items=items, next_cursor=nxt)


# ---------------------------------------------------------------------------
# GET /themes
# ---------------------------------------------------------------------------


@insights_router.get("/themes", response_model=ThemesResponse)
async def get_themes(
    request: Request,
    user_ids: str | None = None,
    repo: str | None = None,
    from_: FromParam = None,
    to: datetime | None = None,
    limit: int = Query(20, ge=1, le=MAX_THEMES),
) -> ThemesResponse:
    scope = await _resolve_user_ids(request, user_ids)
    if from_ is None:
        end_hint = to or datetime.now(UTC)
        from_ = end_hint - review_themes.DEFAULT_WINDOW
    start, end = _window(from_, to)
    comments, _ = await _load_comments(request, scope, start, end)
    themes = review_themes.build_themes(comments, now=end, repo=repo, limit=limit)
    return ThemesResponse(items=[ThemeItem.model_validate(t) for t in themes])
