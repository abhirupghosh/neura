"""Productivity dashboard API (project 032) — ``/api/productivity``.

Implements "API contract v1" in
``docs/projects/032-productivity-dashboard/spec.md``. Every number here is
read from the fact tables that :mod:`neura.telemetry.productivity_derivation`
writes (telemetry DB) plus the synced GitHub cache (main DB); nothing reads
raw event payloads per request.

Scope rule (enforced here, not in the UI):

* ``user_ids`` omitted → the caller only.
* A list naming anyone other than the caller → admin only, 403 otherwise.
* ``user_ids=all`` → admin only; every user with derived telemetry.

Identity and admin come from :func:`neura.server.api_telemetry._user_id` and
:func:`neura.server.api_telemetry._is_org_admin`, i.e. the stored
``users.role`` via :func:`neura.server.authz.is_admin` — never a header.

from neura.telemetry import insights as ins
Time handling: ``from`` / ``to`` are ISO-8601 (naive values are UTC) and
default to the last 30 days. ``tz`` (IANA, default ``UTC``) sets the
day / week bucket boundaries, the weekday / hour-of-day breakdowns and the
summary's "active day"; the validated zone key is what reaches Postgres
(``AT TIME ZONE``), and a zone Postgres does not know is a 400.

Hourly facts are stored per UTC hour. For day / week buckets and for the
summary's engaged / agent hours, each UTC hour is attributed to wherever its
*midpoint* falls: the hour belongs to ``[from, to)`` when ``hour + 30 min``
does, and to the local day / week containing ``hour + 30 min``. In a
whole-hour zone that is exact. In a half-hour zone (``Asia/Kolkata``,
UTC+05:30) each local day holds the 24 UTC hours centred on it, so a day
total can be off by up to 30 minutes of activity at each edge — but every
hourly row lands in exactly one bucket, so the buckets of a window always
sum to the summary's totals. Buckets are keyed by their UTC start instant,
so the repeated local hour of a DST fall-back stays two buckets.
"""

from __future__ import annotations

import base64
import json
import re
import uuid
from collections import defaultdict
from collections.abc import Callable, Iterable, Iterator, Sequence
from contextlib import contextmanager
from dataclasses import asdict
from datetime import UTC, datetime, timedelta
from typing import Annotated, Any, Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import asyncpg
import structlog
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, ConfigDict, Field

from neura.server.api_auth import api_auth_dependency, read_rate_limit_dependency
from neura.server.api_telemetry import _is_org_admin, _user_id
from neura.server.authz import require_admin
from neura.telemetry import insights as ins
from neura.telemetry.agent_pricing import cost_by_root
from neura.telemetry.efficiency import (
    MIN_USEFUL_SESSIONS,
    PersonInputs,
    calibration_gate,
    calibration_stats,
    mostly_unpriced,
    score_person,
    team_medians,
)
from neura.telemetry.insights import INSIGHT_METRICS, PREVENTABLE_THRESHOLD, insight_derived
from neura.telemetry.productivity import (
    EMPTY_PROMPT_STATS,
    EMPTY_QUESTION_STATS,
    HOURLY_METRICS,
    MAX_METRICS,
    SUMMARY_KEYS,
    finite,
    is_agent_marked,
    summarize_stats,
)

log = structlog.get_logger(__name__)

productivity_router = APIRouter(
    prefix="/api/productivity",
    tags=["productivity"],
    dependencies=[Depends(read_rate_limit_dependency), Depends(api_auth_dependency)],
)

DEFAULT_WINDOW = timedelta(days=30)
MAX_WINDOW = timedelta(days=400)
MAX_HOURLY_WINDOW = timedelta(days=45)
# Free-text search scans previews row by row; keep its window short.
MAX_SEARCH_WINDOW = timedelta(days=120)
# users x buckets x metrics a single timeseries response may carry.
MAX_TIMESERIES_POINTS = 200_000
HALF_HOUR = timedelta(minutes=30)
MAX_USER_IDS = 200
MAX_LIMIT = 500
GITHUB_LOGIN_RE = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9-]{0,38})$")

FromParam = Annotated[datetime | None, Query(alias="from")]
Grain = Literal["hour", "day", "week"]
Dim = Literal[
    "repo", "tool", "length_bucket", "session_class", "question_tool", "weekday_hour", "hour_of_day"
]

# ---------------------------------------------------------------------------
# Metric catalogue
# ---------------------------------------------------------------------------

GITHUB_METRICS = (
    "prs_opened",
    "prs_merged",
    "merged_lines_changed",
    "merged_pr_comments_received",
    "issues_opened",
)

_CATALOGUE: list[tuple[str, str, str, str, str]] = [
    # key, label, unit, aggregation, description
    (
        "human_prompts",
        "Human prompts",
        "count",
        "sum",
        "Messages a person typed, incl. slash commands.",
    ),
    ("slash_commands", "Slash commands", "count", "sum", "Human prompts that were slash commands."),
    ("prompt_chars", "Prompt characters", "chars", "sum", "Characters typed across human prompts."),
    ("prompt_words", "Prompt words", "count", "sum", "Words typed across human prompts."),
    (
        "distinct_sessions_steered",
        "Steered session-hours",
        "count",
        "sum",
        "Distinct sessions prompted in each hour, summed over the bucket's hours.",
    ),
    (
        "sessions_started_steered",
        "Steered sessions started",
        "count",
        "sum",
        "Sessions whose first human prompt falls in the bucket.",
    ),
    (
        "engaged_minutes",
        "Engaged minutes",
        "min",
        "sum",
        "Prompts merged into blocks while gaps <= 15 min, +5 min per block.",
    ),
    (
        "agent_minutes_steered",
        "Agent minutes (steered)",
        "min",
        "sum",
        "Distinct active minutes of steered sessions, summed per session.",
    ),
    (
        "agent_minutes_background",
        "Agent minutes (background)",
        "min",
        "sum",
        "Distinct active minutes of subagent, headless and unprompted sessions.",
    ),
    (
        "agent_run_minutes_after_prompts",
        "Agent run after prompts",
        "min",
        "sum",
        "Prompt to the session's last activity before the next prompt, summed.",
    ),
    (
        "human_wait_minutes",
        "Human wait",
        "min",
        "sum",
        "End of an agent run to the next prompt in the same session, summed.",
    ),
    (
        "peak_concurrent_steered",
        "Peak concurrent steered sessions",
        "count",
        "max",
        "Most steered sessions active in the same minute.",
    ),
    (
        "parallel_minutes_2plus",
        "Parallel minutes (2+)",
        "min",
        "sum",
        "Minutes with two or more steered sessions active.",
    ),
    ("subagent_runs", "Subagent runs", "count", "sum", "Subagent sessions started."),
    (
        "headless_runs",
        "Headless runs",
        "count",
        "sum",
        "Headless / Grok background / guardian-review sessions started.",
    ),
    (
        "agent_questions_asked",
        "Agent questions asked",
        "count",
        "sum",
        "AskUserQuestion, request_user_input, ask_user_question and plan approvals.",
    ),
    (
        "agent_questions_answered",
        "Agent questions answered",
        "count",
        "sum",
        "Agent questions paired with an answer by tool_call_id.",
    ),
    (
        "question_answer_minutes",
        "Question answer time",
        "min",
        "sum",
        "Question to answer latency, summed.",
    ),
    ("prs_opened", "PRs opened", "count", "sum", "PRs authored by the mapped GitHub login."),
    ("prs_merged", "PRs merged", "count", "sum", "Authored PRs merged in the bucket."),
    (
        "merged_lines_changed",
        "Merged lines changed",
        "count",
        "sum",
        "Additions + deletions of PRs merged in the bucket.",
    ),
    (
        "merged_pr_comments_received",
        "Merged-PR comments",
        "count",
        "sum",
        "Conversation comments + review threads on PRs merged in the bucket.",
    ),
    ("issues_opened", "Issues opened", "count", "sum", "GitHub issues authored."),
    ("engaged_hours", "Engaged hours", "hours", "sum", "engaged_minutes / 60."),
    (
        "agent_hours_total",
        "Agent hours",
        "hours",
        "sum",
        "All agent minutes (steered + background) / 60.",
    ),
    ("avg_prompt_chars", "Avg prompt length", "chars", "ratio", "prompt_chars / human_prompts."),
    (
        "prompts_per_engaged_hour",
        "Prompts per engaged hour",
        "ratio",
        "ratio",
        "human_prompts / engaged_hours.",
    ),
    (
        "agent_hours_per_engaged_hour",
        "Agent hours per engaged hour",
        "ratio",
        "ratio",
        "agent_hours_total / engaged_hours.",
    ),
    (
        "avg_wait_between_turns_min",
        "Avg wait between turns",
        "min",
        "ratio",
        "human_wait_minutes / human_prompts.",
    ),
    # Project 033 insights: computed at query time from the prompt-quality / outcome /
    # review-objective facts (no hourly rollup), bucketed like the metrics above.
    (
        "clarity_score",
        "Clarity score",
        "score",
        "mean",
        "Estimated. Mean jev spec_score x 100 over scored human prompts.",
    ),
    (
        "verification_rate",
        "Says how to verify",
        "pct",
        "ratio",
        "Estimated. Share of scored human prompts that say how to verify the result.",
    ),
    (
        "satisfied_rate",
        "Satisfied sessions",
        "pct",
        "ratio",
        "Estimated. Satisfied / interactive sessions with an outcome other than unclear, "
        "by the session's last activity.",
    ),
    (
        "confirmed_failure_modes",
        "Confirmed failure modes",
        "count",
        "sum",
        "Confirmed failure modes on interactive sessions, by the session's last activity.",
    ),
    (
        "preventable_comment_share",
        "Preventable review comments",
        "pct",
        "ratio",
        "Estimated. Linked eligible review comments with preventable_p >= 0.5 / linked "
        "eligible comments, by comment time.",
    ),
    (
        "review_comments_per_pr",
        "Review comments per PR",
        "ratio",
        "ratio",
        "Eligible review comments on authored PRs / PRs opened, by PR creation time.",
    ),
]
METRIC_KEYS = frozenset(k for k, *_ in _CATALOGUE)


def _derived(b: dict[str, float]) -> dict[str, float | None]:
    eng_h = b.get("engaged_minutes", 0) / 60
    agent_h = (b.get("agent_minutes_steered", 0) + b.get("agent_minutes_background", 0)) / 60
    prompts = b.get("human_prompts", 0)
    return {
        "engaged_hours": round(eng_h, 2),
        "agent_hours_total": round(agent_h, 2),
        "avg_prompt_chars": round(b.get("prompt_chars", 0) / prompts, 1) if prompts else None,
        "prompts_per_engaged_hour": round(prompts / eng_h, 1) if eng_h else None,
        "agent_hours_per_engaged_hour": round(agent_h / eng_h, 2) if eng_h else None,
        "avg_wait_between_turns_min": (
            round(b.get("human_wait_minutes", 0) / prompts, 2) if prompts else None
        ),
    }


# ---------------------------------------------------------------------------
# Models
# ---------------------------------------------------------------------------


class Capabilities(BaseModel):
    user_id: str
    is_admin: bool
    can_view_others: bool


class Person(BaseModel):
    user_id: str
    email: str | None = None
    display_name: str | None = None
    github_login: str | None = None
    first_seen: datetime | None = None
    last_seen: datetime | None = None


class PeopleResponse(BaseModel):
    people: list[Person]


class Freshness(BaseModel):
    computed_through: datetime | None = None


class SummaryPerson(BaseModel):
    user_id: str
    email: str | None = None
    metrics: dict[str, float | None]


class AgentCostPerson(BaseModel):
    """Coding-agent spend for one person, in compute units (USD at list price)."""

    user_id: str
    email: str | None = None
    compute_units: float
    root_sessions: int
    sessions: int
    cu_per_root: float | None
    unpriced_tokens: int
    #: ``provider:model`` -> compute units.
    model_mix: dict[str, float]


class AgentCostResponse(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    from_: datetime = Field(alias="from", serialization_alias="from")
    to: datetime
    people: list[AgentCostPerson]


class SummaryResponse(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    from_: datetime = Field(alias="from", serialization_alias="from")
    to: datetime
    freshness: Freshness
    people: list[SummaryPerson]


class MetricDef(BaseModel):
    key: str
    label: str
    unit: str
    description: str
    aggregation: Literal["sum", "max", "ratio", "mean"]


class MetricsResponse(BaseModel):
    metrics: list[MetricDef]


class Point(BaseModel):
    t: str
    v: float | None


class Series(BaseModel):
    user_id: str
    metric: str
    points: list[Point]


class TimeseriesResponse(BaseModel):
    grain: Grain
    series: list[Series]


class BreakdownRow(BaseModel):
    user_id: str
    key: str
    metrics: dict[str, float | None]


class BreakdownResponse(BaseModel):
    dim: Dim
    rows: list[BreakdownRow]


class PromptItem(BaseModel):
    id: str
    user_id: str
    session_id: str
    prompt_index: int
    ts: datetime
    tool: str | None
    repo: str | None
    kind: str
    chars: int
    words: int
    length_bucket: str
    agent_run_sec: float | None
    human_wait_sec: float | None
    preview: str | None


class QuestionItem(BaseModel):
    id: str
    user_id: str
    session_id: str
    ts: datetime
    tool: str
    agent_tool: str
    repo: str | None
    session_class: str
    is_plan_approval: bool
    in_subagent: bool
    questions: int
    options: int
    question_preview: str | None
    answered: bool
    answered_at: datetime | None
    answer_latency_sec: float | None
    rejected: bool
    answer_chars: int
    answer_preview: str | None
    picked_first_option: bool | None
    custom_answer: bool


class PrItem(BaseModel):
    repo: str
    number: int
    title: str
    url: str
    state: Literal["open", "merged", "closed"]
    draft: bool
    user_id: str | None
    author_login: str | None
    created_at: datetime | None
    merged_at: datetime | None
    hours_to_merge: float | None
    additions: int
    deletions: int
    lines_changed: int | None
    changed_files: int
    comments: int | None
    review_threads: int | None
    reviews: int | None
    agent_marked: bool | None


class SessionItem(BaseModel):
    session_id: str
    user_id: str
    tool: str | None
    repo: str | None
    session_class: str
    originator: str | None
    started_at: datetime | None
    ended_at: datetime | None
    human_prompts: int
    prompt_chars: int
    agent_minutes: int


class PromptPage(BaseModel):
    items: list[PromptItem]
    next_cursor: str | None


class QuestionPage(BaseModel):
    items: list[QuestionItem]
    next_cursor: str | None


class PrPage(BaseModel):
    items: list[PrItem]
    next_cursor: str | None


class SessionPage(BaseModel):
    items: list[SessionItem]
    next_cursor: str | None


class GithubIdentity(BaseModel):
    user_id: str
    email: str | None = None
    github_login: str | None = None
    source: Literal["override", "linked"] | None = None


class GithubIdentitiesResponse(BaseModel):
    identities: list[GithubIdentity]


class GithubIdentityUpdate(BaseModel):
    user_id: str = Field(..., min_length=1, max_length=64)
    github_login: str | None = Field(
        None, description="GitHub login; null clears the admin override."
    )


class RefreshResponse(BaseModel):
    status: Literal["queued", "already_queued"]
    job_id: str
    full: bool


# ---------------------------------------------------------------------------
# Dependencies / helpers
# ---------------------------------------------------------------------------


def _ctx(request: Request) -> Any:
    return getattr(request.app.state, "ctx", None)


def _repo(request: Request) -> Any:
    repo = getattr(_ctx(request), "productivity_repo", None)
    if repo is None:
        raise HTTPException(503, "Productivity data is not available (telemetry DB not wired)")
    return repo


def _gh_repo(request: Request) -> Any | None:
    """Main-DB GitHub / users repo, or ``None`` (GitHub metrics then read as null)."""
    return getattr(_ctx(request), "productivity_github_repo", None)


async def _resolve_user_ids(request: Request, user_ids: str | None) -> list[str] | None:
    """Apply the scope rule. Returns explicit ids, or ``None`` for ``all``."""
    me = _user_id(request)
    raw = (user_ids or "").strip()
    if not raw:
        return [me]
    if raw.lower() == "all":
        if not await _is_org_admin(request):
            raise HTTPException(403, "user_ids=all requires an admin role")
        return None
    ids = list(dict.fromkeys(p.strip() for p in raw.split(",") if p.strip()))
    if not ids:
        return [me]
    if len(ids) > MAX_USER_IDS:
        raise HTTPException(400, f"At most {MAX_USER_IDS} user_ids per request")
    if any(i != me for i in ids) and not await _is_org_admin(request):
        raise HTTPException(403, "Reading another user's productivity data requires an admin role")
    return ids


def _aware(value: datetime) -> datetime:
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


def _window(
    from_: datetime | None, to: datetime | None, *, max_span: timedelta = MAX_WINDOW
) -> tuple[datetime, datetime]:
    end = _aware(to) if to else datetime.now(UTC)
    start = _aware(from_) if from_ else end - DEFAULT_WINDOW
    if start >= end:
        raise HTTPException(400, "`from` must be before `to`")
    if end - start > max_span:
        raise HTTPException(400, f"Window too large (max {max_span.days} days for this query)")
    return start, end


def _zone(tz: str) -> ZoneInfo:
    try:
        return ZoneInfo(tz)
    except (ZoneInfoNotFoundError, ValueError):
        raise HTTPException(400, f"Unknown time zone {tz!r}") from None


@contextmanager
def _db_errors(tz: str | None = None) -> Iterator[None]:
    """Map the database errors a caller can cause to 4xx / 503.

    Python's tz database and Postgres's can disagree on a name, so a zone
    that passed :func:`_zone` can still be rejected by ``AT TIME ZONE``.
    """
    try:
        yield
    except asyncpg.exceptions.InvalidParameterValueError as exc:
        if tz is not None and "time zone" in str(exc):
            raise HTTPException(400, f"Unknown time zone {tz!r}") from None
        raise
    except asyncpg.exceptions.QueryCanceledError:
        raise HTTPException(
            503, "Productivity query timed out; narrow the window or the people selected"
        ) from None


def _floor_hour(dt: datetime) -> datetime:
    return dt.astimezone(UTC).replace(minute=0, second=0, microsecond=0)


def _encode_cursor(values: Sequence[Any]) -> str:
    payload = [v.isoformat() if isinstance(v, datetime) else v for v in values]
    return base64.urlsafe_b64encode(json.dumps(payload).encode()).decode().rstrip("=")


def _decode_cursor(cursor: str | None, n: int) -> tuple[Any, ...] | None:
    """Decode a cursor whose first element is a datetime and that has ``n`` parts."""
    if not cursor:
        return None
    try:
        raw = json.loads(base64.urlsafe_b64decode(cursor + "=" * (-len(cursor) % 4)))
        if not isinstance(raw, list) or len(raw) != n or not isinstance(raw[0], str):
            raise ValueError("shape")
        return (datetime.fromisoformat(raw[0]), *raw[1:])
    except (ValueError, TypeError, json.JSONDecodeError):
        raise HTTPException(400, "Invalid cursor") from None


def _page(rows: list[dict[str, Any]], limit: int, key: Callable[[dict], Sequence[Any]]):
    has_more = len(rows) > limit
    rows = rows[:limit]
    return rows, (_encode_cursor(key(rows[-1])) if has_more and rows else None)


async def _all_user_ids(repo: Any) -> list[str]:
    return [r["user_id"] for r in await repo.list_people(None)]


async def _identity_sources(request: Request) -> tuple[dict[str, str], dict[str, str]]:
    """Every ``(verified link, admin override)`` login, org-wide."""
    gh = _gh_repo(request)
    linked: dict[str, str] = {}
    if gh is not None:
        try:
            linked = dict(await gh.linked_github_logins(None))
        except Exception:
            log.warning("productivity.github_links_unavailable", exc_info=True)
    return linked, dict(await _repo(request).github_overrides(None))


def resolve_github_logins(linked: dict[str, str], overrides: dict[str, str]) -> dict[str, str]:
    """``user_id -> login`` with each login owned by exactly one user.

    A login claimed by several users goes to the owner of a verified link
    first, then an admin override; ties break on the smallest user id, so
    the answer never depends on row order. A user's own override beats
    their own link. A user whose candidate logins are all owned by someone
    else gets none.
    """
    owner: dict[str, str] = {}
    for source in (linked, overrides):
        for uid, login in sorted(source.items()):
            owner.setdefault(login.lower(), uid)
    logins: dict[str, str] = {}
    for uid in sorted(set(linked) | set(overrides)):
        for login in (overrides.get(uid), linked.get(uid)):
            if login and owner[login.lower()] == uid:
                logins[uid] = login
                break
    return logins


async def _github_logins(
    request: Request, user_ids: Sequence[str] | None
) -> tuple[dict[str, str], dict[str, str]]:
    """``(user_id -> login, lower(login) -> user_id)`` for ``user_ids`` (``None`` = all).

    Ownership is resolved org-wide (:func:`resolve_github_logins`) before
    scoping, so a scoped read can never pick up a login that belongs to a
    user outside the scope.
    """
    logins = resolve_github_logins(*await _identity_sources(request))
    if user_ids is not None:
        wanted = set(user_ids)
        logins = {uid: login for uid, login in logins.items() if uid in wanted}
    return logins, {login.lower(): uid for uid, login in logins.items()}


async def _users_by_id(request: Request, user_ids: Sequence[str] | None) -> dict[str, dict]:
    gh = _gh_repo(request)
    if gh is None:
        return {}
    try:
        return {u["id"]: u for u in await gh.users(user_ids)}
    except Exception:
        log.warning("productivity.users_unavailable", exc_info=True)
        return {}


def _pr_state(row: dict[str, Any]) -> str:
    if row.get("merged_at_remote"):
        return "merged"
    return "open" if row.get("state") == "open" else "closed"


# ---------------------------------------------------------------------------
# Routes: capabilities, people, metrics
# ---------------------------------------------------------------------------


@productivity_router.get("/capabilities", response_model=Capabilities)
async def get_capabilities(request: Request) -> Capabilities:
    me = _user_id(request)
    admin = await _is_org_admin(request)
    return Capabilities(user_id=me, is_admin=admin, can_view_others=admin)


@productivity_router.get("/people", response_model=PeopleResponse)
async def get_people(request: Request) -> PeopleResponse:
    me = _user_id(request)
    admin = await _is_org_admin(request)
    repo = _repo(request)
    scope = None if admin else [me]
    seen = {r["user_id"]: r for r in await repo.list_people(scope)}
    ids = sorted(set(seen) | ({me} if not admin else set()))
    users = await _users_by_id(request, ids)
    logins, _ = await _github_logins(request, ids)
    people = [
        Person(
            user_id=uid,
            email=users.get(uid, {}).get("email"),
            display_name=users.get(uid, {}).get("name"),
            github_login=logins.get(uid),
            first_seen=seen.get(uid, {}).get("first_seen"),
            last_seen=seen.get(uid, {}).get("last_seen"),
        )
        for uid in ids
    ]
    people.sort(key=lambda p: (p.email or p.user_id).lower())
    return PeopleResponse(people=people)


@productivity_router.get("/metrics", response_model=MetricsResponse)
async def get_metrics() -> MetricsResponse:
    return MetricsResponse(
        metrics=[
            MetricDef(key=k, label=label, unit=unit, description=desc, aggregation=agg)
            for k, label, unit, agg, desc in _CATALOGUE
        ]
    )


# ---------------------------------------------------------------------------
# Summary
# ---------------------------------------------------------------------------


@productivity_router.get("/summary", response_model=SummaryResponse, response_model_by_alias=True)
async def get_summary(
    request: Request,
    user_ids: str | None = None,
    from_: FromParam = None,
    to: datetime | None = None,
    tz: str = "UTC",
) -> SummaryResponse:
    scope = await _resolve_user_ids(request, user_ids)
    start, end = _window(from_, to)
    zone = _zone(tz)
    repo = _repo(request)
    people_ids = scope if scope is not None else await _all_user_ids(repo)

    # Aggregated in SQL: one row per person, never one per prompt.
    with _db_errors(zone.key):
        prompt_stats = {
            r["user_id"]: r for r in await repo.summary_prompt_stats(scope, start, end, zone.key)
        }
        question_stats = {
            r["user_id"]: r for r in await repo.summary_question_stats(scope, start, end)
        }
        classes: dict[str, dict[str, int]] = defaultdict(dict)
        for r in await repo.summary_session_classes(scope, start, end):
            classes[r["user_id"]][r["session_class"]] = int(r["n"])
        lo, hi = hour_range(start, end, "day")
        hourly = await repo.hourly(scope, lo, hi)
        # Project 033 headlines, loaded exactly as ``/insights`` loads them.
        insight_sessions: dict[str, list[ins.Session]] = defaultdict(list)
        built = ins.build_sessions(
            await repo.insight_prompt_rows(scope, start, end),
            await repo.insight_sessions(scope, start, end),
        )
        for s in built.values():
            insight_sessions[s.user_id].append(s)

    engaged: dict[str, float] = defaultdict(float)
    agent: dict[str, float] = defaultdict(float)
    for r in hourly:
        engaged[r["user_id"]] += float(r["engaged_minutes"] or 0)
        agent[r["user_id"]] += float(r["agent_minutes_steered"] or 0) + float(
            r["agent_minutes_background"] or 0
        )

    logins, login_to_user = await _github_logins(request, people_ids)
    gh = _gh_repo(request)
    prs_by_user: dict[str, list[dict]] = defaultdict(list)
    issues_by_user: dict[str, int] = defaultdict(int)
    reviewed: dict[str, int] = {}
    gh_ok = gh is not None
    if gh is not None and logins:
        try:
            for pr in await gh.prs(list(logins.values()), start, end, created_only=True):
                uid = login_to_user.get((pr["author_login"] or "").lower())
                if uid:
                    prs_by_user[uid].append(
                        {
                            "created_at": pr["created_at_remote"],
                            "merged_at": pr["merged_at_remote"],
                            "additions": pr["additions"],
                            "deletions": pr["deletions"],
                            "comments": pr["comment_count"],
                            "review_threads": pr["review_threads"],
                            "reviews": pr["review_count"],
                            "body": pr["body"],
                        }
                    )
            for issue in await gh.issues_opened(list(logins.values()), start, end):
                uid = login_to_user.get(issue["login"])
                if uid:
                    issues_by_user[uid] += 1
            reviewed = await gh.prs_reviewed_for_others(list(logins.values()), start, end)
        except Exception:
            gh_ok = False
            log.warning("productivity.summary_github_failed", exc_info=True)
    comments_by_user: dict[str, list[dict[str, Any]]] = defaultdict(list)
    if gh is not None and logins:
        try:
            for c in await gh.review_comments(list(logins.values()), start, end):
                uid = login_to_user.get((c.get("pr_author") or "").lower())
                if uid:
                    comments_by_user[uid].append(ins.annotate_comment(dict(c)))
        except Exception:
            comments_by_user.clear()
            log.warning("productivity.summary_review_comments_failed", exc_info=True)

    users = await _users_by_id(request, people_ids)

    people: list[SummaryPerson] = []
    for uid in people_ids:
        has_gh = gh_ok and uid in logins
        metrics = summarize_stats(
            prompts=prompt_stats.get(uid, EMPTY_PROMPT_STATS),
            questions=question_stats.get(uid, EMPTY_QUESTION_STATS),
            session_classes=classes.get(uid, {}),
            engaged_minutes=engaged.get(uid, 0.0),
            agent_minutes=agent.get(uid, 0.0),
            prs=prs_by_user.get(uid, []),
            issues_opened=issues_by_user.get(uid, 0) if has_gh else None,
            prs_reviewed_for_others=(reviewed.get(logins[uid].lower(), 0) if has_gh else None),
        )
        metrics.update(
            ins.summary_headlines(insight_sessions.get(uid, []), comments_by_user.get(uid, []))
        )
        people.append(
            SummaryPerson(
                user_id=uid,
                email=users.get(uid, {}).get("email"),
                metrics={k: finite(metrics.get(k)) for k in SUMMARY_KEYS},
            )
        )
    return SummaryResponse(
        from_=start,
        to=end,
        freshness=Freshness(computed_through=await repo.computed_through()),
        people=people,
    )


@productivity_router.get("/agent-cost", response_model=AgentCostResponse)
async def get_agent_cost(
    request: Request,
    user_ids: str | None = None,
    from_: FromParam = None,
    to: datetime | None = None,
) -> AgentCostResponse:
    """Coding-agent cost per person, priced per lineage root (project 035, phase 1)."""
    scope = await _resolve_user_ids(request, user_ids)
    start, end = _window(from_, to)
    with _db_errors():
        rows = await _repo(request).agent_cost_rows(scope, start, end)
    per_user: dict[str, list] = defaultdict(list)
    for root in cost_by_root(rows).values():
        per_user[root.user_id].append(root)
    users = await _users_by_id(request, list(per_user))
    people: list[AgentCostPerson] = []
    for uid in sorted(per_user):
        roots = per_user[uid]
        cu = sum(r.compute_units for r in roots)
        mix: dict[str, float] = defaultdict(float)
        for r in roots:
            for k, v in r.by_model.items():
                mix[k] += v
        priced = sum(1 for r in roots if r.by_model)
        people.append(
            AgentCostPerson(
                user_id=uid,
                email=users.get(uid, {}).get("email"),
                compute_units=round(cu, 4),
                root_sessions=len(roots),
                sessions=sum(r.sessions for r in roots),
                cu_per_root=round(cu / priced, 4) if priced else None,
                unpriced_tokens=sum(r.unpriced_tokens for r in roots),
                model_mix={k: round(v, 4) for k, v in sorted(mix.items())},
            )
        )
    return AgentCostResponse(from_=start, to=end, people=people)


# ---------------------------------------------------------------------------
# Timeseries
# ---------------------------------------------------------------------------


def bucket_start(when: datetime, grain: str, zone: ZoneInfo) -> datetime:
    """UTC instant at which the local bucket containing ``when`` starts.

    Keys are UTC instants, not local wall times: on a DST fall-back the
    repeated local hour is two different instants, and aware datetimes that
    share a ``tzinfo`` compare by wall time (``fold`` ignored), which would
    merge them.
    """
    if grain == "hour":
        return _floor_hour(when)
    local = when.astimezone(zone)
    day = local.date()
    if grain == "week":
        day -= timedelta(days=local.weekday())
    return datetime(day.year, day.month, day.day, tzinfo=zone).astimezone(UTC)


def hour_bucket(hour: datetime, grain: str, zone: ZoneInfo) -> datetime:
    """Bucket of the stored UTC ``hour``: day / week go by the hour's midpoint."""
    return bucket_start(hour if grain == "hour" else hour + HALF_HOUR, grain, zone)


def hour_range(start: datetime, end: datetime, grain: str) -> tuple[datetime, datetime]:
    """``[lo, hi)`` bounds on the stored ``hour`` column for a window.

    Hour grain keeps every hour overlapping the window. Day / week grain and
    the summary keep the hours whose midpoint is in the window, so the two
    select the same rows and bucket totals equal summary totals.
    """
    if grain == "hour":
        return _floor_hour(start), end
    return start - HALF_HOUR, end - HALF_HOUR


def bucket_keys(start: datetime, end: datetime, grain: str, zone: ZoneInfo) -> list[datetime]:
    """Every bucket (UTC start instant) the window's hours fall into, in order."""
    lo, hi = hour_range(start, end, grain)
    h = _floor_hour(lo)
    if h < lo:
        h += timedelta(hours=1)
    keys: list[datetime] = []
    while h < hi:
        k = hour_bucket(h, grain, zone)
        if not keys or keys[-1] != k:
            keys.append(k)
        h += timedelta(hours=1)
    return keys


def aggregate_series(
    hourly: Iterable[dict[str, Any]],
    github_events: Iterable[tuple[str, datetime, str, float]],
    *,
    metrics: Sequence[str],
    keys: Sequence[datetime],
    grain: str,
    zone: ZoneInfo,
    group_all: bool,
    user_order: Sequence[str],
) -> list[Series]:
    """Roll hourly rows (+ GitHub events) into zero-filled series.

    ``github_events`` are ``(user_id, when, metric, value)``. Base metrics
    sum; ``MAX_METRICS`` take the max (the org series: the max of the
    per-user values); derived ratio metrics are recomputed per bucket and
    are ``None`` when their denominator is zero.
    """
    per: dict[tuple[str, datetime], dict[str, float]] = defaultdict(lambda: defaultdict(float))
    for r in hourly:
        k = (r["user_id"], hour_bucket(r["hour"], grain, zone))
        b = per[k]
        for m in HOURLY_METRICS:
            v = float(r.get(m) or 0)
            b[m] = max(b[m], v) if m in MAX_METRICS else b[m] + v
    for uid, when, metric, value in github_events:
        per[(uid, bucket_start(when, grain, zone))][metric] += value
    # Never drop data: a bucket with rows but outside the zero-fill axis
    # (a window edge) is added rather than silently discarded.
    keys = sorted(set(keys) | {k for _uid, k in per})

    if group_all:
        merged: dict[tuple[str, datetime], dict[str, float]] = defaultdict(
            lambda: defaultdict(float)
        )
        for (_uid, k), b in per.items():
            t = merged[("ALL", k)]
            for m, v in b.items():
                t[m] = max(t[m], v) if m in MAX_METRICS else t[m] + v
        per = merged
        owners = ["ALL"]
    else:
        present = {uid for uid, _ in per}
        owners = [u for u in user_order if u in present] + sorted(present - set(user_order))
        owners = owners or list(user_order)

    series: list[Series] = []
    for owner in owners:
        for metric in metrics:
            points = []
            for k in keys:
                b = per.get((owner, k), {})
                if metric in HOURLY_METRICS or metric in GITHUB_METRICS:
                    v: float | None = round(float(b.get(metric, 0.0)), 2)
                elif metric in INSIGHT_METRICS:
                    v = insight_derived(b)[metric]
                else:
                    v = _derived(b)[metric] if b else None
                    if v is None and metric in ("engaged_hours", "agent_hours_total"):
                        v = 0.0
                points.append(Point(t=k.astimezone(zone).isoformat(), v=v))
            series.append(Series(user_id=owner, metric=metric, points=points))
    return series


@productivity_router.get("/timeseries", response_model=TimeseriesResponse)
async def get_timeseries(
    request: Request,
    metrics: str = Query(..., description="Comma-separated metric keys from /metrics"),
    user_ids: str | None = None,
    grain: Grain = "day",
    from_: FromParam = None,
    to: datetime | None = None,
    tz: str = "UTC",
    group: Literal["user", "all"] = "user",
) -> TimeseriesResponse:
    wanted = list(dict.fromkeys(m.strip() for m in metrics.split(",") if m.strip()))
    unknown = [m for m in wanted if m not in METRIC_KEYS]
    if not wanted or unknown:
        raise HTTPException(400, f"Unknown or missing metrics: {', '.join(unknown) or '(none)'}")
    scope = await _resolve_user_ids(request, user_ids)
    start, end = _window(from_, to, max_span=MAX_HOURLY_WINDOW if grain == "hour" else MAX_WINDOW)
    zone = _zone(tz)
    repo = _repo(request)
    keys = bucket_keys(start, end, grain, zone)
    if group == "all":
        owners = 1
    elif scope is not None:
        owners = len(scope)
    else:
        owners = len(await _all_user_ids(repo))
    points = owners * len(keys) * len(wanted)
    if points > MAX_TIMESERIES_POINTS:
        raise HTTPException(
            400,
            f"Timeseries too large ({points:,} points; max {MAX_TIMESERIES_POINTS:,}). "
            "Use a coarser grain, a shorter window, fewer metrics or people, or group=all.",
        )
    with _db_errors():
        hourly = await repo.hourly(scope, *hour_range(start, end, grain))
    user_order = scope if scope is not None else sorted({r["user_id"] for r in hourly})

    events: list[tuple[str, datetime, str, float]] = []
    if any(m in GITHUB_METRICS for m in wanted) and _gh_repo(request) is not None:
        events = await _github_events(request, scope, start, end)
    if any(m in INSIGHT_METRICS for m in wanted):
        events += await _insight_events(request, scope, start, end, wanted)
    return TimeseriesResponse(
        grain=grain,
        series=aggregate_series(
            hourly,
            events,
            metrics=wanted,
            keys=keys,
            grain=grain,
            zone=zone,
            group_all=group == "all",
            user_order=user_order,
        ),
    )


_TELEMETRY_INSIGHTS = frozenset(
    {"clarity_score", "verification_rate", "satisfied_rate", "confirmed_failure_modes"}
)
_REVIEW_INSIGHTS = frozenset({"preventable_comment_share", "review_comments_per_pr"})
_HOURLY_INSIGHT_BASES = {
    "prompts": (
        ("jev_prompts", "_jev_prompts"),
        ("spec_sum", "_spec_sum"),
        ("verify_prompts", "_verify_prompts"),
    ),
    "sessions": (
        ("rated_sessions", "_rated_sessions"),
        ("satisfied_sessions", "_satisfied_sessions"),
        ("confirmed_modes", "_confirmed_modes"),
    ),
}


def insight_hourly_events(
    rows: Iterable[dict[str, Any]],
) -> list[tuple[str, datetime, str, float]]:
    """Per-hour insight base sums as ``(user_id, when, base, value)`` events.

    ``when`` is the hour's midpoint, so day / week buckets follow the same
    midpoint rule as the hourly facts and hour buckets floor back to the hour.
    """
    events: list[tuple[str, datetime, str, float]] = []
    for r in rows:
        when = r["hour"] + HALF_HOUR
        for col, base in _HOURLY_INSIGHT_BASES.get(r.get("kind", ""), ()):
            value = float(r.get(col) or 0)
            if value:
                events.append((r["user_id"], when, base, value))
    return events


async def _insight_events(
    request: Request,
    scope: Sequence[str] | None,
    start: datetime,
    end: datetime,
    wanted: Sequence[str],
) -> list[tuple[str, datetime, str, float]]:
    """Query-time base sums for the project-033 catalogue metrics."""
    events: list[tuple[str, datetime, str, float]] = []
    if _TELEMETRY_INSIGHTS.intersection(wanted):
        with _db_errors():
            rows = await _repo(request).insight_hourly(scope, start, end)
        events += insight_hourly_events(rows)
    gh = _gh_repo(request)
    if not _REVIEW_INSIGHTS.intersection(wanted) or gh is None:
        return events
    logins, login_to_user = await _github_logins(request, scope)
    if not logins:
        return events
    try:
        if "preventable_comment_share" in wanted:
            for c in await gh.review_comments(list(logins.values()), start, end):
                uid = login_to_user.get(c.get("pr_author") or "")
                # Same population as the review panel: linked, valid, acted-on comments.
                cause = ins.annotate_comment(dict(c))["cause"]
                if not uid or cause in ("not_linked", "noise") or not c.get("ts"):
                    continue
                events.append((uid, c["ts"], "_linked_comments", 1))
                if float(c["preventable_p"]) >= PREVENTABLE_THRESHOLD:
                    events.append((uid, c["ts"], "_preventable_comments", 1))
        if "review_comments_per_pr" in wanted:
            for pr in await gh.eligible_comment_counts(list(logins.values()), start, end):
                uid = login_to_user.get(pr.get("pr_author") or "")
                if not uid or not pr.get("created_at"):
                    continue
                events.append((uid, pr["created_at"], "_prs_opened", 1))
                n = float(pr.get("eligible_comments") or 0)
                events.append((uid, pr["created_at"], "_eligible_comments_on_opened", n))
    except Exception:
        log.warning("productivity.timeseries_review_insights_failed", exc_info=True)
    return events


async def _github_events(
    request: Request, scope: Sequence[str] | None, start: datetime, end: datetime
) -> list[tuple[str, datetime, str, float]]:
    gh = _gh_repo(request)
    logins, login_to_user = await _github_logins(request, scope)
    if gh is None or not logins:
        return []
    events: list[tuple[str, datetime, str, float]] = []
    try:
        for pr in await gh.prs(list(logins.values()), start, end):
            uid = login_to_user.get((pr["author_login"] or "").lower())
            if not uid:
                continue
            created, merged = pr["created_at_remote"], pr["merged_at_remote"]
            if created and start <= created < end:
                events.append((uid, created, "prs_opened", 1))
            if merged and start <= merged < end:
                events.append((uid, merged, "prs_merged", 1))
                lines = int(pr["additions"] or 0) + int(pr["deletions"] or 0)
                events.append((uid, merged, "merged_lines_changed", lines))
                comments = int(pr["comment_count"] or 0) + int(pr["review_threads"] or 0)
                events.append((uid, merged, "merged_pr_comments_received", comments))
        for issue in await gh.issues_opened(list(logins.values()), start, end):
            uid = login_to_user.get(issue["login"])
            if uid:
                events.append((uid, issue["created_at_remote"], "issues_opened", 1))
    except Exception:
        log.warning("productivity.timeseries_github_failed", exc_info=True)
        return []
    return events


# ---------------------------------------------------------------------------
# Breakdown
# ---------------------------------------------------------------------------

# Fixed SQL expressions per prompt dimension (never user input). ``_tz`` is a
# bound parameter projected by the repository's inner select.
_PROMPT_KEYS = {
    "repo": "repo_label",
    "tool": "tool",
    "length_bucket": "length_bucket",
    "weekday_hour": (
        # "<dow>:<HH>", dow 0-6 with 0 = Sunday (Postgres extract(dow)).
        "extract(dow FROM occurred_at AT TIME ZONE _tz)::int::text || ':' "
        "|| to_char(occurred_at AT TIME ZONE _tz, 'HH24')"
    ),
    "hour_of_day": "to_char(occurred_at AT TIME ZONE _tz, 'HH24')",
}


def _num(row: dict[str, Any], *keys: str) -> dict[str, float | None]:
    return {k: finite(row.get(k)) for k in keys}


@productivity_router.get("/breakdown", response_model=BreakdownResponse)
async def get_breakdown(
    request: Request,
    dim: Dim,
    user_ids: str | None = None,
    from_: FromParam = None,
    to: datetime | None = None,
    tz: str = "UTC",
) -> BreakdownResponse:
    scope = await _resolve_user_ids(request, user_ids)
    start, end = _window(from_, to)
    tz_key = _zone(tz).key
    repo = _repo(request)
    rows: dict[tuple[str, str], dict[str, float | None]] = {}

    if dim in _PROMPT_KEYS:
        with _db_errors(tz_key):
            prompt_rows = await repo.prompt_breakdown(scope, start, end, _PROMPT_KEYS[dim], tz_key)
        for r in prompt_rows:
            rows[(r["user_id"], r["key"])] = _num(
                r,
                "prompts",
                "chars",
                "sessions",
                "agent_run_hours",
                "median_chars",
                "median_agent_run_min",
                "median_human_wait_min",
            )
            # Time-of-day / length rows have no session attribution: their
            # agent_hours is the agent run time after those prompts.
            rows[(r["user_id"], r["key"])]["agent_hours"] = finite(r.get("agent_run_hours"))
    if dim in ("repo", "tool", "session_class"):
        col = {"repo": "repo_label", "tool": "tool", "session_class": "session_class"}[dim]
        with _db_errors():
            session_rows = await repo.session_breakdown(scope, start, end, col)
        for r in session_rows:
            m = rows.setdefault((r["user_id"], r["key"]), {})
            if dim == "session_class":
                m.update(_num(r, "sessions", "prompts", "chars"))
            else:
                m["all_sessions"] = finite(r["sessions"])
            m["agent_hours"] = finite(r["agent_hours"])
    if dim == "question_tool":
        for r in await repo.question_breakdown(scope, start, end):
            rows[(r["user_id"], r["key"])] = _num(
                r,
                "asked",
                "answered",
                "rejected",
                "median_latency_min",
                "picked_first_option",
                "custom_answer",
                "in_non_interactive_sessions",
            )
    if dim == "repo" and _gh_repo(request) is not None:
        # PRs merged in the window, keyed by the repo's short name so they
        # line up with the telemetry repo label (as the report does).
        merged = await _merged_by_repo(request, scope, start, end)
        for metrics in rows.values():
            metrics.setdefault("prs_merged", 0.0)
        for (uid, repo_name), n in merged.items():
            rows.setdefault((uid, repo_name), {})["prs_merged"] = float(n)

    out = [
        BreakdownRow(user_id=uid, key=key, metrics=metrics) for (uid, key), metrics in rows.items()
    ]
    out.sort(key=lambda r: (r.user_id, -(r.metrics.get("prompts") or 0), r.key))
    return BreakdownResponse(dim=dim, rows=out)


async def _merged_by_repo(
    request: Request, scope: Sequence[str] | None, start: datetime, end: datetime
) -> dict[tuple[str, str], int]:
    gh = _gh_repo(request)
    logins, login_to_user = await _github_logins(request, scope)
    counts: dict[tuple[str, str], int] = defaultdict(int)
    if gh is None or not logins:
        return counts
    try:
        for pr in await gh.prs(list(logins.values()), start, end, state="merged"):
            merged = pr["merged_at_remote"]
            uid = login_to_user.get((pr["author_login"] or "").lower())
            if uid and merged and start <= merged < end:
                counts[(uid, pr["repo_full_name"].split("/")[-1])] += 1
    except Exception:
        log.warning("productivity.breakdown_github_failed", exc_info=True)
    return counts


# ---------------------------------------------------------------------------
# Drill-downs
# ---------------------------------------------------------------------------


@productivity_router.get("/prompts", response_model=PromptPage)
async def list_prompts(
    request: Request,
    user_ids: str | None = None,
    from_: FromParam = None,
    to: datetime | None = None,
    repo: str | None = None,
    tool: str | None = None,
    min_chars: int | None = Query(None, ge=0),
    q: str | None = Query(None, max_length=200),
    limit: int = Query(100, ge=1, le=MAX_LIMIT),
    cursor: str | None = None,
) -> PromptPage:
    scope = await _resolve_user_ids(request, user_ids)
    start, end = _window(from_, to, max_span=MAX_SEARCH_WINDOW if q else MAX_WINDOW)
    with _db_errors():
        rows = await _repo(request).list_prompts(
            scope,
            start,
            end,
            repo=repo,
            tool=tool,
            min_chars=min_chars,
            q=q,
            cursor=_decode_cursor(cursor, 3),
            limit=limit + 1,
        )
    rows, nxt = _page(rows, limit, lambda r: (r["occurred_at"], r["session_id"], r["prompt_index"]))
    return PromptPage(
        items=[
            PromptItem(
                id=f"{r['session_id']}:{r['prompt_index']}",
                user_id=r["user_id"],
                session_id=r["session_id"],
                prompt_index=r["prompt_index"],
                ts=r["occurred_at"],
                tool=r["tool"],
                repo=r["repo_label"],
                kind=r["kind"],
                chars=r["chars"],
                words=r["words"],
                length_bucket=r["length_bucket"],
                agent_run_sec=r["agent_run_sec"],
                human_wait_sec=r["human_wait_sec"],
                preview=r["preview"],
            )
            for r in rows
        ],
        next_cursor=nxt,
    )


@productivity_router.get("/questions", response_model=QuestionPage)
async def list_questions(
    request: Request,
    user_ids: str | None = None,
    from_: FromParam = None,
    to: datetime | None = None,
    tool: str | None = None,
    answered: bool | None = None,
    limit: int = Query(100, ge=1, le=MAX_LIMIT),
    cursor: str | None = None,
) -> QuestionPage:
    scope = await _resolve_user_ids(request, user_ids)
    start, end = _window(from_, to)
    rows = await _repo(request).list_questions(
        scope,
        start,
        end,
        tool=tool,
        answered=answered,
        cursor=_decode_cursor(cursor, 2),
        limit=limit + 1,
    )
    rows, nxt = _page(rows, limit, lambda r: (r["occurred_at"], r["source_event_id"]))
    return QuestionPage(
        items=[
            QuestionItem(
                id=r["source_event_id"],
                user_id=r["user_id"],
                session_id=r["session_id"],
                ts=r["occurred_at"],
                tool=r["tool_name"],
                agent_tool=r["tool"],
                repo=r["repo_label"],
                session_class=r["session_class"],
                is_plan_approval=r["is_plan_approval"],
                in_subagent=r["in_subagent"],
                questions=r["questions"],
                options=r["options"],
                question_preview=r["question_preview"],
                answered=r["answered"],
                answered_at=r["answered_at"],
                answer_latency_sec=r["answer_latency_sec"],
                rejected=r["rejected"],
                answer_chars=r["answer_chars"],
                answer_preview=r["answer_preview"],
                picked_first_option=r["picked_first_option"] if r["answered"] else None,
                custom_answer=r["custom_answer"],
            )
            for r in rows
        ],
        next_cursor=nxt,
    )


@productivity_router.get("/sessions", response_model=SessionPage)
async def list_sessions(
    request: Request,
    user_ids: str | None = None,
    from_: FromParam = None,
    to: datetime | None = None,
    session_class: str | None = None,
    repo: str | None = None,
    tool: str | None = None,
    limit: int = Query(100, ge=1, le=MAX_LIMIT),
    cursor: str | None = None,
) -> SessionPage:
    scope = await _resolve_user_ids(request, user_ids)
    start, end = _window(from_, to)
    rows = await _repo(request).list_sessions(
        scope,
        start,
        end,
        session_class=session_class,
        repo=repo,
        tool=tool,
        cursor=_decode_cursor(cursor, 2),
        limit=limit + 1,
    )
    rows, nxt = _page(rows, limit, lambda r: (r["last_active_at"], r["session_id"]))
    return SessionPage(
        items=[
            SessionItem(
                session_id=r["session_id"],
                user_id=r["user_id"],
                tool=r["tool"],
                repo=r["repo_label"],
                session_class=r["session_class"],
                originator=r["originator"],
                started_at=r["first_active_at"],
                ended_at=r["last_active_at"],
                human_prompts=r["human_prompts"],
                prompt_chars=r["prompt_chars"],
                agent_minutes=r["active_minutes"],
            )
            for r in rows
        ],
        next_cursor=nxt,
    )


@productivity_router.get("/prs", response_model=PrPage)
async def list_prs(
    request: Request,
    user_ids: str | None = None,
    from_: FromParam = None,
    to: datetime | None = None,
    repo: str | None = None,
    state: Literal["open", "merged", "closed"] | None = None,
    limit: int = Query(100, ge=1, le=MAX_LIMIT),
    cursor: str | None = None,
) -> PrPage:
    scope = await _resolve_user_ids(request, user_ids)
    start, end = _window(from_, to)
    gh = _gh_repo(request)
    logins, login_to_user = await _github_logins(request, scope)
    if gh is None or not logins:
        return PrPage(items=[], next_cursor=None)
    rows = await gh.prs(
        list(logins.values()),
        start,
        end,
        created_only=True,
        repo=repo,
        state=state,
        cursor=_decode_cursor(cursor, 3),
        limit=limit + 1,
    )
    rows, nxt = _page(
        rows, limit, lambda r: (r["created_at_remote"], r["repo_full_name"], r["pr_number"])
    )
    items = []
    for r in rows:
        created, merged = r["created_at_remote"], r["merged_at_remote"]
        additions, deletions = int(r["additions"] or 0), int(r["deletions"] or 0)
        items.append(
            PrItem(
                repo=r["repo_full_name"],
                number=r["pr_number"],
                title=r["title"] or "",
                url=r["url"] or "",
                state=_pr_state(r),  # type: ignore[arg-type]
                draft=bool(r["draft"]),
                user_id=login_to_user.get((r["author_login"] or "").lower()),
                author_login=r["author_login"],
                created_at=created,
                merged_at=merged,
                hours_to_merge=(
                    round((merged - created).total_seconds() / 3600, 1)
                    if merged and created
                    else None
                ),
                additions=additions,
                deletions=deletions,
                lines_changed=additions + deletions,
                changed_files=int(r["changed_files"] or 0),
                comments=r["comment_count"],
                review_threads=r["review_threads"],
                reviews=r["review_count"],
                agent_marked=is_agent_marked(r["body"]),
            )
        )
    return PrPage(items=items, next_cursor=nxt)


# ---------------------------------------------------------------------------
# Admin: GitHub identities + refresh
# ---------------------------------------------------------------------------


@productivity_router.get("/github-identities", response_model=GithubIdentitiesResponse)
async def get_github_identities(request: Request) -> GithubIdentitiesResponse:
    require_admin(request)
    repo = _repo(request)
    ids = await _all_user_ids(repo)
    linked, overrides = await _identity_sources(request)
    effective = resolve_github_logins(linked, overrides)
    users = await _users_by_id(request, None)
    all_ids = sorted(set(ids) | set(overrides) | set(linked))
    identities = []
    for uid in all_ids:
        login = effective.get(uid)
        source = (
            "override"
            if login is not None and login == overrides.get(uid)
            else "linked"
            if login is not None
            else None
        )
        identities.append(
            GithubIdentity(
                user_id=uid,
                email=users.get(uid, {}).get("email"),
                github_login=login,
                source=source,
            )
        )
    return GithubIdentitiesResponse(identities=identities)


@productivity_router.put("/github-identities", response_model=GithubIdentity)
async def put_github_identity(request: Request, body: GithubIdentityUpdate) -> GithubIdentity:
    admin = require_admin(request)
    login = (body.github_login or "").strip() or None
    if login is not None and not GITHUB_LOGIN_RE.match(login):
        raise HTTPException(422, "github_login is not a valid GitHub login")
    repo = _repo(request)
    if login is not None:
        linked, overrides = await _identity_sources(request)
        for source, mapping in (("verified link", linked), ("override", overrides)):
            for uid, existing in sorted(mapping.items()):
                if uid != body.user_id and existing.lower() == login.lower():
                    raise HTTPException(
                        409,
                        f"GitHub login {login!r} is already mapped to user {uid} ({source}); "
                        "clear that mapping first",
                    )
    admin_id = admin.get("id") if isinstance(admin, dict) else getattr(admin, "id", None)
    await repo.set_github_override(body.user_id, login, str(admin_id or ""))
    logins, _ = await _github_logins(request, [body.user_id])
    users = await _users_by_id(request, [body.user_id])
    return GithubIdentity(
        user_id=body.user_id,
        email=users.get(body.user_id, {}).get("email"),
        github_login=logins.get(body.user_id),
        source="override" if login else ("linked" if body.user_id in logins else None),
    )


# ---------------------------------------------------------------------------
# Effort calibration (project 035, phase 2)
# ---------------------------------------------------------------------------

#: Above this, a self-report is a typo, not an estimate (matches the DB CHECK).
MAX_SELF_REPORTED_HOURS = 400.0


class CalibrationReport(BaseModel):
    root_session_id: uuid.UUID
    hours: float = Field(ge=0, le=MAX_SELF_REPORTED_HOURS, allow_inf_nan=False)
    note: str | None = Field(None, max_length=500)


class CalibrationEntry(BaseModel):
    root_session_id: str
    user_id: str
    self_reported_hours: float
    note: str | None = None
    reported_at: datetime


class CalibrationCandidate(BaseModel):
    """A family to self-report on.

    The digest's estimate is left out so it can't anchor the answer.
    """

    root_session_id: str
    title: str
    tool: str
    repo_name: str | None = None
    family_started_at: datetime | None = None
    family_last_activity_at: datetime | None = None


class CalibrationBucketOut(BaseModel):
    complexity: str
    n: int
    mae_hours: float | None
    bias_hours: float | None
    median_ratio: float | None


class CalibrationPair(BaseModel):
    root_session_id: str
    user_id: str
    title: str | None = None
    complexity: str | None = None
    self_reported_hours: float
    estimated_hours: float | None = None
    prompt_version: str | None = None
    reported_at: datetime


class CalibrationResponse(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    from_: datetime = Field(alias="from", serialization_alias="from")
    to: datetime
    buckets: list[CalibrationBucketOut]
    pairs: list[CalibrationPair]


@productivity_router.post("/calibration", response_model=CalibrationEntry)
async def post_calibration(request: Request, body: CalibrationReport) -> CalibrationEntry:
    """Record how long the caller says a family's work would take without an agent.

    Only the family's owner can report on it, admins included: a self-report
    from anyone else isn't calibration. Write-once (409 on a repeat).
    """
    me = _user_id(request)
    repo = _repo(request)
    root = str(body.root_session_id)
    with _db_errors():
        owner = await repo.family_owner(root)
        if owner is None:
            raise HTTPException(404, "Not a session family root")
        if owner != me:
            raise HTTPException(403, "Only the family's owner can report its effort")
        row = await repo.insert_calibration(root, me, float(body.hours), body.note)
    if row is None:
        raise HTTPException(409, "This family already has a self-report; reports are write-once")
    return CalibrationEntry(**row)


@productivity_router.get("/calibration/candidates", response_model=list[CalibrationCandidate])
async def get_calibration_candidates(
    request: Request, limit: int = Query(10, ge=1, le=50)
) -> list[CalibrationCandidate]:
    with _db_errors():
        rows = await _repo(request).calibration_candidates(_user_id(request), limit)
    return [CalibrationCandidate(**r) for r in rows]


@productivity_router.get("/calibration", response_model=CalibrationResponse)
async def get_calibration(
    request: Request,
    user_ids: str | None = None,
    from_: FromParam = None,
    to: datetime | None = None,
) -> CalibrationResponse:
    """Digest estimate vs self-report error, per complexity bucket, for the scope."""
    scope = await _resolve_user_ids(request, user_ids)
    start, end = _window(from_, to, max_span=MAX_WINDOW)
    with _db_errors():
        rows = await _repo(request).calibration_pairs(scope, start, end)
    return CalibrationResponse(
        from_=start,
        to=end,
        buckets=[CalibrationBucketOut(**asdict(b)) for b in calibration_stats(rows)],
        pairs=[
            CalibrationPair(
                root_session_id=r["root_session_id"],
                user_id=r["user_id"],
                title=r.get("title"),
                complexity=r.get("complexity"),
                self_reported_hours=float(r["self_reported_hours"]),
                estimated_hours=r.get("human_equiv_hours"),
                prompt_version=r.get("prompt_version"),
                reported_at=r["reported_at"],
            )
            for r in rows
        ],
    )


# ---------------------------------------------------------------------------
# Efficiency score (project 035, phase 3)
# ---------------------------------------------------------------------------

SCORE_WINDOW = timedelta(days=30)
CALIBRATION_WINDOW = timedelta(days=90)
#: Digest prompt version that first carries effort fields.
EFFORT_PROMPT_VERSION = 3
#: A team distribution is only shown over at least this many scored people.
MIN_DISTRIBUTION_PEOPLE = 5
SCORE_BANDS = ((0, 20), (20, 40), (40, 60), (60, 80), (80, 101))


class GateOut(BaseModel):
    passed: bool
    pairs: int
    people: int
    bias_share: float | None
    median_ratio: float | None
    median_abs_error: float | None = None
    reasons: list[str]


class EfficiencyPerson(BaseModel):
    user_id: str
    email: str | None = None
    #: ``scored`` | ``unknown`` (under the useful-session minimum) | ``calibrating``
    #: (the gate is closed, so no score is shown yet).
    grade: str
    score: float | None
    efficiency: float | None
    volume: float | None
    useful_hours_per_cu: float | None
    useful_hours_per_day: float | None
    root_sessions: int
    useful_sessions: int
    #: Estimated hours; null while scores are hidden (calibrating).
    useful_hours: float | None
    compute_units: float
    active_days: int
    merged_prs: int
    merged_prs_per_day: float | None
    cu_per_merged_pr: float | None
    stuck_loop_rate: float | None
    unpriced_tokens: int
    model_mix: dict[str, float]


class EfficiencyTeam(BaseModel):
    people_scored: int
    median_hours_per_cu: float | None
    median_hours_per_day: float | None
    #: Count of scored people per band, ``"0-20"`` ... ``"80-100"``. Withheld (null)
    #: under :data:`MIN_DISTRIBUTION_PEOPLE` so no individual is identifiable.
    distribution: dict[str, int] | None


class EfficiencyResponse(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    from_: datetime = Field(alias="from", serialization_alias="from")
    to: datetime
    min_useful_sessions: int
    gate: GateOut
    preview: bool
    github_available: bool
    team: EfficiencyTeam
    people: list[EfficiencyPerson]


def _version(value: Any) -> int:
    try:
        return int(str(value))
    except (TypeError, ValueError):
        return 0


def _priced_share(root: Any) -> float:
    """Share of a root's tokens that have a list price; 0 when it has no usage at all."""
    if root is None:
        return 0.0
    total = root.priced_tokens + root.unpriced_tokens
    return root.priced_tokens / total if total > 0 else 0.0


def _per(numerator: float, denominator: float, digits: int = 4) -> float | None:
    return round(numerator / denominator, digits) if denominator > 0 else None


@productivity_router.get("/efficiency", response_model=EfficiencyResponse)
async def get_efficiency(
    request: Request,
    user_ids: str | None = None,
    to: datetime | None = None,
    preview: bool = False,
) -> EfficiencyResponse:
    """The efficiency score over the 30 days ending at ``to``.

    Team medians are computed org-wide, whatever the scope, so a person's score
    means the same thing whoever asks. Only the scoped people are returned.
    Until the calibration gate passes, scores are withheld (``grade =
    calibrating``) and supporting metrics are still shown. Admins can pass
    ``preview=true`` to see scores before then.
    """
    scope = await _resolve_user_ids(request, user_ids)
    if preview:
        if not await _is_org_admin(request):
            raise HTTPException(403, "preview requires an admin role")
        # Uncalibrated scores are a privileged read: keep an audit trail of every one.
        log.info(
            "productivity.efficiency_preview",
            admin_user_id=_user_id(request),
            scope="all" if scope is None else sorted(scope),
            to=to.isoformat() if to else None,
        )
    end = _aware(to) if to else datetime.now(UTC)
    start = end - SCORE_WINDOW
    repo = _repo(request)
    with _db_errors():
        cost_rows = await repo.agent_cost_rows(None, start, end)
        signals = await repo.root_signals(None, start, end)
        days = await repo.active_days(None, start, end)
        gate = calibration_gate(await repo.calibration_pairs(None, end - CALIBRATION_WINDOW, end))

    merged: set[str] = set()
    gh = _gh_repo(request)
    gh_ok = gh is not None
    keys = sorted({k.lower() for r in signals for k in (r.get("prs") or [])})
    if gh is not None and keys:
        try:
            merged = await gh.merged_pr_keys(keys)
        except Exception:
            gh_ok = False
            log.warning("productivity.efficiency_github_failed", exc_info=True)

    costs = cost_by_root(cost_rows)
    people: dict[str, PersonInputs] = {}
    mix: dict[str, dict[str, float]] = defaultdict(lambda: defaultdict(float))
    merged_by_user: dict[str, set[str]] = defaultdict(set)

    def person(uid: str) -> PersonInputs:
        if uid not in people:
            people[uid] = PersonInputs(user_id=uid, active_days=days.get(uid, 0))
        return people[uid]

    for root in costs.values():
        p = person(root.user_id)
        p.compute_units += root.compute_units
        p.unpriced_tokens += root.unpriced_tokens
        p.priced_tokens += root.priced_tokens
        for k, v in root.by_model.items():
            mix[root.user_id][k] += v
    for row in signals:
        p = person(row["user_id"])
        p.root_sessions += 1
        root_merged = {k.lower() for k in (row.get("prs") or [])} & merged
        merged_by_user[p.user_id] |= root_merged
        useful = bool(root_merged) or row.get("useful_work") is True
        if useful:
            p.useful_sessions += 1
            hours = row.get("human_equiv_hours")
            if _version(row.get("prompt_version")) >= EFFORT_PROMPT_VERSION and isinstance(
                hours, int | float
            ):
                # Hours count only in proportion to the root's priced tokens: hours on
                # unpriced (or unmeasured) usage against zero CU would read as free work.
                p.useful_hours += float(hours) * _priced_share(costs.get(row["root_id"]))
        if row.get("stuck") or row.get("dead_ends"):
            p.stuck_roots += 1
    for uid, prs in merged_by_user.items():
        person(uid).merged_prs = len(prs)

    medians = team_medians(people.values())
    # Below MIN_DISTRIBUTION_PEOPLE gradeable people a median is close to one
    # colleague's own figure (with 2 people it IS the mean of theirs), so the team
    # aggregates are withheld entirely.
    team_visible = medians.people >= MIN_DISTRIBUTION_PEOPLE
    scores = {uid: score_person(p, medians) for uid, p in people.items()}
    show_scores = gate.passed or preview
    scored = [s.score for s in scores.values() if s.score is not None]
    distribution = None
    if show_scores and team_visible and len(scored) >= MIN_DISTRIBUTION_PEOPLE:
        distribution = {
            f"{lo}-{min(hi, 100)}": sum(1 for x in scored if lo <= x < hi) for lo, hi in SCORE_BANDS
        }

    wanted = sorted(people) if scope is None else [u for u in scope if u in people]
    users = await _users_by_id(request, wanted)
    out: list[EfficiencyPerson] = []
    for uid in wanted:
        sc, p = scores[uid], people[uid]
        grade = sc.grade if show_scores or sc.grade == "unknown" else "calibrating"
        if mostly_unpriced(p):
            grade = "unknown"
        visible = show_scores and sc.grade == "scored"
        out.append(
            EfficiencyPerson(
                user_id=uid,
                email=users.get(uid, {}).get("email"),
                grade=grade,
                score=sc.score if visible else None,
                efficiency=sc.efficiency if visible else None,
                volume=sc.volume if visible else None,
                # The hour figures are digest estimates. While scores are hidden they
                # stay hidden too, so they can't anchor the self-reports that calibrate them.
                useful_hours_per_cu=sc.hours_per_cu if show_scores else None,
                useful_hours_per_day=sc.hours_per_day if show_scores else None,
                root_sessions=p.root_sessions,
                useful_sessions=p.useful_sessions,
                useful_hours=round(p.useful_hours, 2) if show_scores else None,
                compute_units=round(p.compute_units, 4),
                active_days=p.active_days,
                merged_prs=p.merged_prs,
                merged_prs_per_day=_per(p.merged_prs, p.active_days, 3),
                cu_per_merged_pr=_per(p.compute_units, p.merged_prs),
                stuck_loop_rate=_per(p.stuck_roots, p.root_sessions, 3),
                unpriced_tokens=p.unpriced_tokens,
                model_mix={k: round(v, 4) for k, v in sorted(mix[uid].items())},
            )
        )
    return EfficiencyResponse(
        from_=start,
        to=end,
        min_useful_sessions=MIN_USEFUL_SESSIONS,
        gate=GateOut(**{**asdict(gate), "reasons": list(gate.reasons)}),
        preview=preview,
        github_available=gh_ok,
        team=EfficiencyTeam(
            people_scored=len(scored) if show_scores and team_visible else 0,
            median_hours_per_cu=None
            if not (team_visible and show_scores) or medians.hours_per_cu is None
            else round(medians.hours_per_cu, 4),
            median_hours_per_day=None
            if not (team_visible and show_scores) or medians.hours_per_day is None
            else round(medians.hours_per_day, 4),
            distribution=distribution,
        ),
        people=out,
    )


@productivity_router.post("/refresh", response_model=RefreshResponse, status_code=202)
async def post_refresh(
    request: Request,
    full: bool = False,
    lookback_hours: int = Query(24, ge=1, le=24 * 30),
) -> RefreshResponse:
    require_admin(request)
    queue = getattr(_ctx(request), "queue_manager", None)
    if queue is None:
        raise HTTPException(503, "Job queue not available")
    # A fresh id per request: a fixed id would be rejected by arq for the
    # whole keep_result window after a run, blocking the next refresh. The
    # derivation's advisory lock already makes overlapping runs harmless
    # (the loser returns ``locked``).
    job_id = f"productivity-refresh-{'full-' if full else ''}{uuid.uuid4().hex}"
    queued = await queue.enqueue_job(
        "process_productivity_rollup",
        job_id=job_id,
        full=full,
        force=True,
        lookback_hours=lookback_hours,
    )
    return RefreshResponse(
        status="queued" if queued else "already_queued", job_id=job_id, full=full
    )
