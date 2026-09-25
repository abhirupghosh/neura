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
from dataclasses import replace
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
from neura.server.api_telemetry import _is_org_admin, _user_id
from neura.telemetry import insights as ins
from neura.telemetry.prompt_text import (
    MATCH_WINDOW,
    ORIGINATING_TEXT_CAP,
    PROMPT_TEXT_CAP,
    FullText,
    PromptRef,
    latest_before,
    match_full_texts,
)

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
    #: Full prompt text re-extracted from telemetry events (capped at PROMPT_TEXT_CAP), or
    #: the stored 160-char preview when the events are unavailable (``text_source``).
    text: str | None
    text_truncated: bool = False
    text_source: Literal["events", "preview"] = "preview"
    spec_score: float | None
    criteria: dict[str, float | None]
    task_type: str | None = None
    outcome: str | None
    #: Deterministic evidence spans: ``[{start, end, criterion}]`` offsets into ``text``
    #: (:func:`neura.telemetry.insights.highlight_spans`).
    highlights: list[dict[str, Any]] = Field(default_factory=list)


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
    #: Deterministic: resolved / lines changed / affirming reply (None = unknown).
    comment_addressed: bool | None = None
    missing: str | None
    #: Why no session was linked (``insights.UNATTRIBUTED_KEYS``); ``None`` when linked.
    unattributed: str | None = None
    originating_prompt_preview: str | None
    #: Full text (capped at ORIGINATING_TEXT_CAP) of the originating human prompt sent most
    #: recently before the comment; the stored preview when the events are unavailable.
    originating_prompt: str | None = None
    originating_prompt_truncated: bool = False
    originating_prompt_at: datetime | None = None
    #: Set (and the prompt fields left empty) when the originating session belongs to
    #: someone other than the caller and the caller is not an admin.
    originating_prompt_note: str | None = None

    model_config = ConfigDict(populate_by_name=True)


class ThemeExemplar(BaseModel):
    comment_id: str
    pr_url: str
    path: str | None
    body_preview: str


class ThemeDraft(BaseModel):
    target: Literal["claude_rule", "agents_md", "checklist", "prompt_habit"]
    path_glob: str
    #: Repo-relative file the draft belongs in; ``None`` for a prompt habit (see ``note``).
    target_path: str | None = None
    note: str | None = None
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
    return ins.annotate_comment(comment)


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

    # Thirds split by originating session: meaningless for comments that have none.
    if compare == "thirds" and lens not in ("by_clarity", "themes", "unattributed"):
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
        core = ins.with_compare(replace(core, rows=rows), bot_core)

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
            # by_clarity pairs top vs bottom third itself; team goes to team_median only.
            compare_value=(
                row_medians.get(r.key) if team and lens != "by_clarity" else r.compare_value
            ),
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
    full = await _full_texts(
        request,
        [
            PromptRef(
                r["session_id"], r["prompt_index"], r["occurred_at"], r.get("tool") or "",
                r.get("preview"),
            )
            for r in rows
        ],
        PROMPT_TEXT_CAP,
    )  # fmt: skip
    items = []
    for r in rows:
        probs = _json(r.get("spec_criteria_probs")) or {}
        ft = full.get((r["session_id"], r["prompt_index"]))
        text = ft.text if ft else r.get("preview")
        items.append(
            PromptExample(
                session_id=r["session_id"],
                prompt_index=r["prompt_index"],
                ts=r["occurred_at"],
                tool=r.get("tool"),
                repo=r.get("repo_label"),
                text=text,
                text_truncated=ft.truncated if ft else True,
                text_source="events" if ft else "preview",
                spec_score=r.get("spec_score"),
                criteria={c: _float(probs.get(c)) for c in ins.CRITERIA},
                task_type=r.get("task_type"),
                outcome=r.get("outcome"),
                highlights=ins.highlight_spans(text, _json(r.get("matches"))),
            ).model_dump(mode="json")
        )
    nxt = None
    if more and rows:
        last = rows[-1]
        nxt = _encode_cursor([last["spec_score"], last["session_id"], last["prompt_index"]])
    return ExamplesResponse(items=items, next_cursor=nxt)


async def _full_texts(
    request: Request, refs: Sequence[PromptRef], limit: int
) -> dict[tuple[str, int], FullText]:
    """Full text for one page of prompts; ``{}`` on failure (the preview is shown instead).

    Callers pass only refs they already read under the scope rule, so this never widens
    what the caller can see.
    """
    if not refs:
        return {}
    try:
        rows = await _repo(request).prompt_event_rows(
            [(r.session_id, r.occurred_at) for r in refs], MATCH_WINDOW.total_seconds()
        )
        return match_full_texts(refs, rows, limit=limit)
    except Exception:
        log.warning("productivity.insights_full_text_failed", exc_info=True)
        return {}


OTHER_PERSON_NOTE = "Originating prompt belongs to another person."


async def _prompt_owners(request: Request) -> list[str] | None:
    """Whose prompts the caller may read: everyone (admin, ``None``) or only their own."""
    return None if await _is_org_admin(request) else [_user_id(request)]


async def _originating_prompts(
    request: Request, comments: Sequence[Mapping[str, Any]], owners: Sequence[str] | None
) -> tuple[dict[str, tuple[Mapping[str, Any], FullText | None]], set[str]]:
    """``(comment_id -> (stored prompt, full text), withheld comment ids)``.

    Picks the prompt closest before each comment among the originating sessions the
    caller may read (``owners``; ``None`` = all). A comment whose originating sessions
    all belong to someone else is returned in the withheld set instead.
    """
    ids = [s for c in comments for s in (c.get("originating_session_ids") or [])]
    if not ids:
        return {}, set()
    stamps = [c["ts"] for c in comments if isinstance(c.get("ts"), datetime)]
    repo = _repo(request)
    withheld: set[str] = set()
    try:
        if owners is not None:
            allowed = set(owners)
            owner_of = await repo.session_owners(ids)
            readable = {s for s in ids if owner_of.get(s) in allowed}
            for c in comments:
                sids = c.get("originating_session_ids") or []
                if sids and not readable.intersection(sids):
                    withheld.add(c["comment_id"])
            ids = [s for s in ids if s in readable]
        prompts = (
            await repo.session_prompts(ids, max(stamps) if stamps else None, user_ids=owners)
            if ids
            else []
        )
    except Exception:
        log.warning("productivity.insights_originating_prompts_failed", exc_info=True)
        return {}, withheld
    picks: dict[str, Mapping[str, Any]] = {}
    for c in comments:
        pick = latest_before(prompts, c.get("originating_session_ids") or [], c.get("ts"))
        if pick is not None:
            picks[c["comment_id"]] = pick
    refs = list(
        {
            (p["session_id"], p["prompt_index"]): PromptRef(
                p["session_id"], p["prompt_index"], p["occurred_at"], p.get("tool") or "",
                p.get("preview"),
            )
            for p in picks.values()
        }.values()
    )  # fmt: skip
    full = await _full_texts(request, refs, ORIGINATING_TEXT_CAP)
    chosen = {cid: (p, full.get((p["session_id"], p["prompt_index"]))) for cid, p in picks.items()}
    return chosen, withheld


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
    elif lens == "unattributed":
        rows = [
            c for c in comments if not c["linked"] and (key is None or c["unattributed"] == key)
        ]
    else:  # preventable
        rows = [
            c
            for c in comments
            if c["linked"]
            and not c.get("noise")
            and (c.get("preventable_p") or 0.0) >= ins.PREVENTABLE_THRESHOLD
            and (key is None or _missing_bucket(c) == key)
        ]
    page, nxt = _page_slice(rows, limit, cursor)
    chosen, withheld = await _originating_prompts(request, page, await _prompt_owners(request))
    items = []
    for c in page:
        pick, ft = chosen.get(c["comment_id"], (None, None))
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
                comment_addressed=c.get("comment_addressed"),
                missing=c.get("missing"),
                unattributed=c.get("unattributed"),
                originating_prompt_preview=pick.get("preview") if pick else None,
                originating_prompt=(ft.text if ft else pick.get("preview")) if pick else None,
                originating_prompt_truncated=(ft.truncated if ft else True) if pick else False,
                originating_prompt_at=pick.get("occurred_at") if pick else None,
                originating_prompt_note=OTHER_PERSON_NOTE if c["comment_id"] in withheld else None,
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
