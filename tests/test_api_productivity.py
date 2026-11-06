"""Route tests for ``/api/productivity`` (project 032).

Same harness as ``tests/test_api_telemetry_agg.py``: auth / rate-limit
dependencies overridden, ``request.state.user`` stamped by a middleware, and
fake repositories hung off ``app.state.ctx``. The SQL is covered by
``tests/test_productivity_derivation_integration.py`` (opt-in, live DB); here
we check scope enforcement, parameter handling, bucketing and pagination.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock
from zoneinfo import ZoneInfo

import asyncpg
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from starlette.middleware.base import BaseHTTPMiddleware

from neura.config import get_settings
from neura.server.api_auth import api_auth_dependency, read_rate_limit_dependency
from neura.server.api_productivity import (
    _decode_cursor,
    _encode_cursor,
    aggregate_series,
    bucket_keys,
    productivity_router,
    resolve_github_logins,
)
from neura.telemetry.productivity import HOURLY_METRICS, prompt_stats

ME = "user-me"
OTHER = "user-other"
UTC_ZONE = ZoneInfo("UTC")


@dataclass
class _U:
    id: str = ME
    role: str = "viewer"
    is_active: bool = True
    email: str = "me@x.ai"


class FakeRepo:
    """Records the scope each read was called with; returns canned rows."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, Any]] = []
        self.hourly_rows: list[dict[str, Any]] = []
        self.prompt_rows: list[dict[str, Any]] = []
        self.people = [
            {"user_id": ME, "first_seen": None, "last_seen": None},
            {"user_id": OTHER, "first_seen": None, "last_seen": None},
        ]
        self.overrides: dict[str, str] = {}
        self.list_prompts_kwargs: dict[str, Any] = {}
        self.insight_prompt_data: list[dict[str, Any]] = []
        self.insight_session_data: list[dict[str, Any]] = []

    async def insight_prompt_rows(self, user_ids, start, end):
        self.calls.append(("insight_prompt_rows", user_ids))
        return [r for r in self.insight_prompt_data if user_ids is None or r["user_id"] in user_ids]

    async def insight_sessions(self, user_ids, start, end):
        return [
            r for r in self.insight_session_data if user_ids is None or r["user_id"] in user_ids
        ]

    async def list_people(self, user_ids):
        self.calls.append(("list_people", user_ids))
        return [p for p in self.people if user_ids is None or p["user_id"] in user_ids]

    async def computed_through(self):
        return datetime(2026, 9, 24, 12, tzinfo=UTC)

    async def hourly(self, user_ids, start, end):
        self.calls.append(("hourly", user_ids))
        return [
            r
            for r in self.hourly_rows
            if (user_ids is None or r["user_id"] in user_ids) and start <= r["hour"] < end
        ]

    async def summary_prompt_stats(self, user_ids, start, end, tz):
        """The Python reference over ``prompt_rows`` (the SQL is checked against it)."""
        self.calls.append(("summary_prompt_stats", (user_ids, tz)))
        by_user: dict[str, list] = {}
        for r in self.prompt_rows:
            if (user_ids is None or r["user_id"] in user_ids) and start <= r["occurred_at"] < end:
                by_user.setdefault(r["user_id"], []).append(r)
        zone = ZoneInfo(tz)
        return [
            {"user_id": uid, **prompt_stats(rows, lambda d: d.astimezone(zone).date())}
            for uid, rows in by_user.items()
        ]

    async def summary_session_classes(self, user_ids, start, end):
        return []

    async def summary_question_stats(self, user_ids, start, end):
        return []

    async def prompt_breakdown(self, user_ids, start, end, key_sql, tz):
        self.calls.append(("prompt_breakdown", (user_ids, key_sql, tz)))
        return [{"user_id": ME, "key": "1:09", "prompts": 3, "chars": 30, "sessions": 1}]

    async def session_breakdown(self, user_ids, start, end, key_col):
        return [{"user_id": ME, "key": "interactive", "sessions": 2, "prompts": 3, "chars": 30,
                 "agent_hours": 1.5}]  # fmt: skip

    async def question_breakdown(self, user_ids, start, end):
        return []

    async def list_prompts(self, user_ids, start, end, **kw):
        self.calls.append(("list_prompts", user_ids))
        self.list_prompts_kwargs = kw
        return self.prompt_rows[: kw["limit"]]

    async def list_questions(self, user_ids, start, end, **kw):
        return []

    async def list_sessions(self, user_ids, start, end, **kw):
        return []

    async def github_overrides(self, user_ids):
        return {k: v for k, v in self.overrides.items() if user_ids is None or k in user_ids}

    async def set_github_override(self, user_id, login, updated_by):
        if login is None:
            self.overrides.pop(user_id, None)
        else:
            self.overrides[user_id] = login


def _client(
    repo: FakeRepo | None = None,
    *,
    user: _U | None = None,
    gh: Any = None,
    queue: Any = None,
) -> TestClient:
    app = FastAPI()
    app.include_router(productivity_router)
    app.dependency_overrides[api_auth_dependency] = lambda: "test"
    app.dependency_overrides[read_rate_limit_dependency] = lambda: None
    stamped = user if user is not None else _U()

    class UserMiddleware(BaseHTTPMiddleware):
        async def dispatch(self, request, call_next):
            request.state.user = stamped
            return await call_next(request)

    app.add_middleware(UserMiddleware)
    app.state.ctx = SimpleNamespace(
        productivity_repo=repo if repo is not None else FakeRepo(),
        productivity_github_repo=gh,
        queue_manager=queue,
    )
    return TestClient(app)


ADMIN = _U(role="admin")


@pytest.fixture(autouse=True)
def _settings_env(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("GITHUB_WEBHOOK_SECRET", "ci-test-secret")
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


def _prompt_row(i: int, user: str = ME) -> dict[str, Any]:
    return {
        "user_id": user,
        "session_id": f"00000000-0000-0000-0000-00000000000{i % 10}",
        "prompt_index": i,
        "occurred_at": datetime(2026, 9, 20, 10, tzinfo=UTC) - timedelta(minutes=i),
        "tool": "claude",
        "repo_label": "neura",
        "kind": "human",
        "chars": 10 * i,
        "words": i,
        "length_bucket": "b. 20-79",
        "agent_run_sec": 60.0,
        "human_wait_sec": None,
        "preview": f"prompt {i}",
    }


# ---------------------------------------------------------------- scope


class TestScope:
    def test_capabilities_reflect_stored_role(self):
        assert _client().get("/api/productivity/capabilities").json() == {
            "user_id": ME,
            "is_admin": False,
            "can_view_others": False,
        }
        body = _client(user=ADMIN).get("/api/productivity/capabilities").json()
        assert body["is_admin"] is True and body["can_view_others"] is True

    def test_omitted_user_ids_scopes_to_self(self):
        repo = FakeRepo()
        r = _client(repo).get("/api/productivity/summary")
        assert r.status_code == 200
        assert ("summary_prompt_stats", ([ME], "UTC")) in repo.calls
        assert [p["user_id"] for p in r.json()["people"]] == [ME]

    def test_own_id_is_allowed_for_non_admin(self):
        repo = FakeRepo()
        r = _client(repo).get(f"/api/productivity/summary?user_ids={ME}")
        assert r.status_code == 200

    @pytest.mark.parametrize(
        "path",
        [
            "summary",
            "timeseries?metrics=human_prompts",
            "breakdown?dim=repo",
            "prompts",
            "questions",
            "sessions",
            "prs",
        ],
    )
    def test_non_admin_cannot_read_others(self, path):
        sep = "&" if "?" in path else "?"
        client = _client()
        assert client.get(f"/api/productivity/{path}{sep}user_ids={OTHER}").status_code == 403
        assert client.get(f"/api/productivity/{path}{sep}user_ids={ME},{OTHER}").status_code == 403
        assert client.get(f"/api/productivity/{path}{sep}user_ids=all").status_code == 403

    def test_header_role_is_not_authority(self):
        # A viewer sending an X-User-Role header stays a viewer.
        r = _client().get(
            f"/api/productivity/summary?user_ids={OTHER}", headers={"X-User-Role": "admin"}
        )
        assert r.status_code == 403

    def test_inactive_admin_is_not_admin(self):
        user = _U(role="admin", is_active=False)
        assert _client(user=user).get("/api/productivity/summary?user_ids=all").status_code == 403

    def test_admin_can_read_others_and_all(self):
        repo = FakeRepo()
        client = _client(repo, user=ADMIN)
        assert client.get(f"/api/productivity/summary?user_ids={OTHER}").status_code == 200
        assert ("summary_prompt_stats", ([OTHER], "UTC")) in repo.calls
        r = client.get("/api/productivity/summary?user_ids=all")
        assert r.status_code == 200
        assert ("summary_prompt_stats", (None, "UTC")) in repo.calls
        assert {p["user_id"] for p in r.json()["people"]} == {ME, OTHER}

    def test_people_lists_everyone_only_for_admin(self):
        own = _client().get("/api/productivity/people").json()["people"]
        assert [p["user_id"] for p in own] == [ME]
        people = _client(user=ADMIN).get("/api/productivity/people").json()["people"]
        assert {p["user_id"] for p in people} == {ME, OTHER}

    def test_missing_identity_is_401(self):
        app = FastAPI()
        app.include_router(productivity_router)
        app.dependency_overrides[api_auth_dependency] = lambda: "test"
        app.dependency_overrides[read_rate_limit_dependency] = lambda: None
        app.state.ctx = SimpleNamespace(productivity_repo=FakeRepo())
        assert TestClient(app).get("/api/productivity/summary").status_code == 401

    def test_repo_unwired_is_503(self):
        app = FastAPI()
        app.include_router(productivity_router)
        app.dependency_overrides[api_auth_dependency] = lambda: "test"
        app.dependency_overrides[read_rate_limit_dependency] = lambda: None

        class M(BaseHTTPMiddleware):
            async def dispatch(self, request, call_next):
                request.state.user = _U()
                return await call_next(request)

        app.add_middleware(M)
        app.state.ctx = SimpleNamespace(productivity_repo=None)
        assert TestClient(app).get("/api/productivity/summary").status_code == 503


# ---------------------------------------------------------------- summary


class TestSummary:
    def test_shape_freshness_and_null_github_without_mapping(self):
        repo = FakeRepo()
        repo.prompt_rows = [
            {**_prompt_row(1), "session_id": "s1"},
            {**_prompt_row(2), "session_id": "s1"},
        ]
        repo.hourly_rows = [
            {"user_id": ME, "hour": datetime(2026, 9, 20, 10, tzinfo=UTC),
             **dict.fromkeys(HOURLY_METRICS, 0), "engaged_minutes": 30,
             "agent_minutes_steered": 60, "agent_minutes_background": 30}
        ]  # fmt: skip
        body = (
            _client(repo)
            .get("/api/productivity/summary?from=2026-09-01T00:00:00Z&to=2026-09-25T00:00:00Z")
            .json()
        )
        assert body["from"].startswith("2026-09-01") and body["to"].startswith("2026-09-25")
        assert body["freshness"]["computed_through"].startswith("2026-09-24T12")
        m = body["people"][0]["metrics"]
        assert m["human_prompts"] == 2 and m["engaged_hours"] == 0.5
        assert m["agent_hours_all_sessions"] == 1.5 and m["agent_hours_per_engaged_hour"] == 3.0
        assert m["prs_opened"] is None and m["issues_opened"] is None

    def test_github_metrics_from_mapped_login(self):
        repo = FakeRepo()
        repo.overrides = {ME: "Me-GH"}
        gh = AsyncMock()
        gh.linked_github_logins.return_value = {}
        gh.users.return_value = [{"id": ME, "email": "me@x.ai", "name": "Me"}]
        created = datetime(2026, 9, 20, 8, tzinfo=UTC)
        gh.prs.return_value = [
            {"author_login": "me-gh", "created_at_remote": created,
             "merged_at_remote": created + timedelta(hours=2), "additions": 5, "deletions": 5,
             "comment_count": 1, "review_threads": 2, "review_count": 1, "body": "Codex"}
        ]  # fmt: skip
        gh.issues_opened.return_value = [{"login": "me-gh", "created_at_remote": created}]
        gh.prs_reviewed_for_others.return_value = {"me-gh": 3}
        body = (
            _client(repo, gh=gh)
            .get("/api/productivity/summary?from=2026-09-01T00:00:00Z&to=2026-09-25T00:00:00Z")
            .json()
        )
        person = body["people"][0]
        assert person["email"] == "me@x.ai"
        m = person["metrics"]
        assert m["prs_opened"] == 1 and m["prs_merged"] == 1
        assert m["merged_lines_changed"] == 10 and m["median_hours_to_merge"] == 2.0
        assert m["issues_opened"] == 1 and m["prs_reviewed_for_others"] == 3
        assert m["agent_marked_prs_pct"] == 100

    def test_insight_headlines_match_the_insights_math(self):
        repo = FakeRepo()
        repo.overrides = {ME: "me-gh"}
        # Six sessions: spec 0.6 each; four satisfied, one partial, one unclear (excluded).
        outcomes = ["satisfied"] * 4 + ["partial", "unclear"]
        repo.insight_prompt_data = [
            {"user_id": ME, "session_id": f"s{i}", "task_type": "feature", "n": 1,
             "spec_sum": 0.6}
            for i in range(6)
        ]  # fmt: skip
        repo.insight_session_data = [
            {"user_id": ME, "session_id": f"s{i}", "outcome": o, "modes": []}
            for i, o in enumerate(outcomes)
        ]
        # Six linked comments (three preventable) plus one never evaluated.
        comments = [
            {"pr_author": "ME-GH", "evaluated": True, "originating_session_ids": ["s0"],
             "preventable_p": p, "missing": "requirement", "class": "defect"}
            for p in (0.9, 0.7, 0.5, 0.2, 0.1, 0.0)
        ] + [{"pr_author": "me-gh", "evaluated": False, "originating_session_ids": []}]  # fmt: skip
        gh = AsyncMock()
        gh.linked_github_logins.return_value = {}
        gh.users.return_value = []
        gh.prs.return_value = []
        gh.issues_opened.return_value = []
        gh.prs_reviewed_for_others.return_value = {}
        gh.review_comments.return_value = comments
        m = _client(repo, gh=gh).get("/api/productivity/summary").json()["people"][0]["metrics"]
        assert m["clarity_score"] == 60.0
        assert m["satisfied_rate"] == 80.0
        assert m["preventable_comment_share"] == 50.0

    def test_insight_headlines_are_null_below_five(self):
        repo = FakeRepo()
        repo.insight_prompt_data = [
            {"user_id": ME, "session_id": "s0", "task_type": "fix", "n": 4, "spec_sum": 2.0}
        ]
        repo.insight_session_data = [
            {"user_id": ME, "session_id": "s0", "outcome": "satisfied", "modes": []}
        ]
        m = _client(repo).get("/api/productivity/summary").json()["people"][0]["metrics"]
        assert m["clarity_score"] is None
        assert m["satisfied_rate"] is None
        assert m["preventable_comment_share"] is None

    def test_summary_aggregates_in_the_database_with_the_zone_key(self):
        """The route must not pull every prompt row into Python (unbounded memory)."""
        repo = FakeRepo()
        repo.prompt_rows = [_prompt_row(i) for i in range(1, 6)]
        body = _client(repo).get(
            "/api/productivity/summary?tz=Asia/Kolkata"
            "&from=2026-09-01T00:00:00Z&to=2026-09-25T00:00:00Z"
        )
        assert body.status_code == 200
        assert body.json()["people"][0]["metrics"]["human_prompts"] == 5
        assert ("summary_prompt_stats", ([ME], "Asia/Kolkata")) in repo.calls

    def test_zone_postgres_rejects_is_400_not_500(self):
        class PgRejects(FakeRepo):
            async def summary_prompt_stats(self, *a):
                raise asyncpg.exceptions.InvalidParameterValueError(
                    'time zone "Asia/Kolkata" not recognized'
                )

            async def prompt_breakdown(self, *a):
                raise asyncpg.exceptions.InvalidParameterValueError(
                    'time zone "Asia/Kolkata" not recognized'
                )

        client = _client(PgRejects())
        r = client.get("/api/productivity/summary?tz=Asia/Kolkata")
        assert r.status_code == 400 and "time zone" in r.json()["detail"]
        r = client.get("/api/productivity/breakdown?dim=hour_of_day&tz=Asia/Kolkata")
        assert r.status_code == 400

    def test_query_timeout_is_503(self):
        class Slow(FakeRepo):
            async def summary_prompt_stats(self, *a):
                raise asyncpg.exceptions.QueryCanceledError("canceling statement due to timeout")

        assert _client(Slow()).get("/api/productivity/summary").status_code == 503

    def test_bad_window_and_tz(self):
        client = _client()
        assert (
            client.get(
                "/api/productivity/summary?from=2026-09-10T00:00:00Z&to=2026-09-01T00:00:00Z"
            ).status_code
            == 400
        )
        assert client.get("/api/productivity/summary?tz=Mars/Base").status_code == 400
        assert (
            client.get(
                "/api/productivity/summary?from=2020-01-01T00:00:00Z&to=2026-01-01T00:00:00Z"
            ).status_code
            == 400
        )


# ---------------------------------------------------------------- timeseries


def _hour(dt: datetime, user: str = ME, **metrics: float) -> dict[str, Any]:
    return {"user_id": user, "hour": dt, **dict.fromkeys(HOURLY_METRICS, 0), **metrics}


class TestTimeseries:
    def test_hour_grain_is_zero_filled(self):
        repo = FakeRepo()
        repo.hourly_rows = [_hour(datetime(2026, 9, 20, 2, tzinfo=UTC), human_prompts=4)]
        r = _client(repo).get(
            "/api/productivity/timeseries?metrics=human_prompts&grain=hour"
            "&from=2026-09-20T00:00:00Z&to=2026-09-20T06:00:00Z"
        )
        assert r.status_code == 200
        (series,) = r.json()["series"]
        assert series["user_id"] == ME and series["metric"] == "human_prompts"
        assert [p["v"] for p in series["points"]] == [0, 0, 4, 0, 0, 0]
        assert series["points"][0]["t"] == "2026-09-20T00:00:00+00:00"

    def test_unknown_metric_is_400(self):
        r = _client().get("/api/productivity/timeseries?metrics=human_prompts,bogus")
        assert r.status_code == 400

    def test_hour_grain_window_is_capped(self):
        r = _client().get(
            "/api/productivity/timeseries?metrics=human_prompts&grain=hour"
            "&from=2026-01-01T00:00:00Z&to=2026-09-01T00:00:00Z"
        )
        assert r.status_code == 400

    def test_day_grain_respects_tz(self):
        repo = FakeRepo()
        # 20:00 UTC on the 19th is 01:30 on the 20th in Kolkata.
        repo.hourly_rows = [_hour(datetime(2026, 9, 19, 20, tzinfo=UTC), human_prompts=2)]
        url = (
            "/api/productivity/timeseries?metrics=human_prompts&grain=day&tz=Asia/Kolkata"
            "&from=2026-09-18T18:30:00Z&to=2026-09-21T18:30:00Z"
        )
        (series,) = _client(repo).get(url).json()["series"]
        assert [p["t"][:10] for p in series["points"]] == ["2026-09-19", "2026-09-20", "2026-09-21"]
        assert [p["v"] for p in series["points"]] == [0, 2, 0]
        assert series["points"][1]["t"] == "2026-09-20T00:00:00+05:30"

    def test_half_hour_zone_day_totals_equal_the_summary(self):
        """Asia/Kolkata (+05:30): every hourly row lands in a bucket; totals match."""
        repo = FakeRepo()
        first = datetime(2026, 8, 31, 17, tzinfo=UTC)
        repo.hourly_rows = [
            _hour(first + timedelta(hours=i), engaged_minutes=60) for i in range(0, 52)
        ]
        window = "&from=2026-09-01T00:00:00%2B05:30&to=2026-09-03T00:00:00%2B05:30&tz=Asia/Kolkata"
        client = _client(repo)
        (series,) = client.get(
            f"/api/productivity/timeseries?metrics=engaged_minutes&grain=day{window}"
        ).json()["series"]
        summary = client.get(f"/api/productivity/summary?{window[1:]}").json()
        total = sum(p["v"] for p in series["points"])
        assert total == summary["people"][0]["metrics"]["engaged_hours"] * 60 == 48 * 60
        assert [p["t"] for p in series["points"]] == [
            "2026-09-01T00:00:00+05:30",
            "2026-09-02T00:00:00+05:30",
        ]
        # The first partial UTC hour (18:00Z = 23:30 local) is not dropped.
        assert series["points"][0]["v"] == 24 * 60

    def test_dst_fall_back_keeps_the_repeated_hour_apart(self):
        repo = FakeRepo()
        repo.hourly_rows = [
            _hour(datetime(2026, 11, 1, 4 + i, tzinfo=UTC), human_prompts=i + 1) for i in range(4)
        ]
        (series,) = (
            _client(repo)
            .get(
                "/api/productivity/timeseries?metrics=human_prompts&grain=hour"
                "&tz=America/New_York&from=2026-11-01T04:00:00Z&to=2026-11-01T08:00:00Z"
            )
            .json()["series"]
        )
        assert [p["v"] for p in series["points"]] == [1, 2, 3, 4]
        assert [p["t"] for p in series["points"]] == [
            "2026-11-01T00:00:00-04:00",
            "2026-11-01T01:00:00-04:00",
            "2026-11-01T01:00:00-05:00",
            "2026-11-01T02:00:00-05:00",
        ]

    def test_point_budget_is_enforced_before_loading(self):
        repo = FakeRepo()
        ids = ",".join(f"u{i}" for i in range(200))
        r = _client(repo, user=ADMIN).get(
            "/api/productivity/timeseries?grain=hour&user_ids="
            + ids
            + "&metrics=human_prompts,prompt_chars,engaged_minutes"
            "&from=2026-08-01T00:00:00Z&to=2026-09-10T00:00:00Z"
        )
        assert r.status_code == 400 and "points" in r.json()["detail"]
        assert not any(name == "hourly" for name, _ in repo.calls)

    def test_group_all_sums_counts_and_maxes_peaks(self):
        repo = FakeRepo()
        h = datetime(2026, 9, 20, 3, tzinfo=UTC)
        repo.hourly_rows = [
            _hour(h, ME, human_prompts=1, peak_concurrent_steered=3),
            _hour(h, OTHER, human_prompts=2, peak_concurrent_steered=2),
        ]
        body = (
            _client(repo, user=ADMIN)
            .get(
                "/api/productivity/timeseries?user_ids=all&group=all&grain=day"
                "&metrics=human_prompts,peak_concurrent_steered"
                "&from=2026-09-20T00:00:00Z&to=2026-09-21T00:00:00Z"
            )
            .json()
        )
        values = {s["metric"]: s["points"][0]["v"] for s in body["series"]}
        assert {s["user_id"] for s in body["series"]} == {"ALL"}
        assert values == {"human_prompts": 3, "peak_concurrent_steered": 3}


def test_aggregate_series_week_grain_and_ratio_nulls():
    rows = [
        _hour(datetime(2026, 9, 21, 9, tzinfo=UTC), human_prompts=2, prompt_chars=100,
              engaged_minutes=30),
        _hour(datetime(2026, 9, 27, 9, tzinfo=UTC), human_prompts=1, prompt_chars=50),
    ]  # fmt: skip
    start, end = datetime(2026, 9, 21, tzinfo=UTC), datetime(2026, 10, 5, tzinfo=UTC)
    keys = bucket_keys(start, end, "week", UTC_ZONE)
    assert [k.date().isoformat() for k in keys] == ["2026-09-21", "2026-09-28"]
    series = aggregate_series(
        rows,
        [(ME, datetime(2026, 9, 29, 12, tzinfo=UTC), "prs_merged", 1)],
        metrics=["avg_prompt_chars", "engaged_hours", "prompts_per_engaged_hour", "prs_merged"],
        keys=keys,
        grain="week",
        zone=UTC_ZONE,
        group_all=False,
        user_order=[ME],
    )
    by = {s.metric: [p.v for p in s.points] for s in series}
    assert by["avg_prompt_chars"] == [50.0, None]
    assert by["engaged_hours"] == [0.5, 0.0]
    assert by["prompts_per_engaged_hour"] == [6.0, None]
    assert by["prs_merged"] == [0.0, 1.0]


def test_bucket_keys_handles_dst():
    zone = ZoneInfo("America/New_York")
    # DST ends 2026-11-01: the day is 25 hours long but is still one bucket.
    keys = bucket_keys(
        datetime(2026, 10, 31, 4, tzinfo=UTC), datetime(2026, 11, 3, 5, tzinfo=UTC), "day", zone
    )
    assert [k.date().isoformat() for k in keys] == [
        "2026-10-31",
        "2026-11-01",
        "2026-11-02",
    ]


# ---------------------------------------------------------------- breakdown


class TestBreakdown:
    def test_weekday_hour_passes_tz_and_fixed_sql(self):
        repo = FakeRepo()
        body = (
            _client(repo).get("/api/productivity/breakdown?dim=weekday_hour&tz=Asia/Kolkata").json()
        )
        assert body["rows"][0]["key"] == "1:09"
        call = next(c for c in repo.calls if c[0] == "prompt_breakdown")
        assert call[1][0] == [ME] and call[1][2] == "Asia/Kolkata"
        assert "to_char" in call[1][1]

    def test_session_class_rows(self):
        body = _client().get("/api/productivity/breakdown?dim=session_class").json()
        assert body["rows"] == [
            {"user_id": ME, "key": "interactive",
             "metrics": {"sessions": 2.0, "prompts": 3.0, "chars": 30.0, "agent_hours": 1.5}}
        ]  # fmt: skip

    def test_unknown_dim_is_422(self):
        assert _client().get("/api/productivity/breakdown?dim=nope").status_code == 422


# ---------------------------------------------------------------- pagination


class TestPagination:
    def test_next_cursor_round_trips(self):
        repo = FakeRepo()
        repo.prompt_rows = [_prompt_row(i) for i in range(1, 6)]
        client = _client(repo)
        body = client.get("/api/productivity/prompts?limit=2").json()
        assert [i["prompt_index"] for i in body["items"]] == [1, 2]
        assert repo.list_prompts_kwargs["limit"] == 3  # one extra row probes for more
        assert body["next_cursor"]
        client.get(f"/api/productivity/prompts?limit=2&cursor={body['next_cursor']}")
        ts, sid, idx = repo.list_prompts_kwargs["cursor"]
        assert ts == _prompt_row(2)["occurred_at"] and idx == 2
        assert sid == _prompt_row(2)["session_id"]

    def test_last_page_has_no_cursor(self):
        repo = FakeRepo()
        repo.prompt_rows = [_prompt_row(1)]
        assert _client(repo).get("/api/productivity/prompts?limit=5").json()["next_cursor"] is None

    def test_limits_and_bad_cursor(self):
        client = _client()
        assert client.get("/api/productivity/prompts?limit=501").status_code == 422
        assert client.get("/api/productivity/prompts?cursor=not-a-cursor").status_code == 400

    def test_text_search_window_is_capped(self):
        r = _client().get(
            "/api/productivity/prompts?q=deploy&from=2026-01-01T00:00:00Z&to=2026-09-01T00:00:00Z"
        )
        assert r.status_code == 400
        ok = _client().get(
            "/api/productivity/prompts?from=2026-01-01T00:00:00Z&to=2026-09-01T00:00:00Z"
        )
        assert ok.status_code == 200

    def test_filters_reach_the_repo(self):
        repo = FakeRepo()
        _client(repo).get("/api/productivity/prompts?repo=neura&tool=codex&min_chars=20&q=fix")
        kw = repo.list_prompts_kwargs
        assert (kw["repo"], kw["tool"], kw["min_chars"], kw["q"]) == ("neura", "codex", 20, "fix")

    def test_cursor_codec(self):
        dt = datetime(2026, 9, 20, 10, tzinfo=UTC)
        assert _decode_cursor(_encode_cursor([dt, "x", 3]), 3) == (dt, "x", 3)

    def test_prs_empty_without_github_mapping(self):
        assert _client().get("/api/productivity/prs").json() == {"items": [], "next_cursor": None}


# ---------------------------------------------------------------- admin


class TestAdmin:
    def test_identities_require_admin(self):
        client = _client()
        assert client.get("/api/productivity/github-identities").status_code == 403
        r = client.put(
            "/api/productivity/github-identities", json={"user_id": ME, "github_login": "me"}
        )
        assert r.status_code == 403
        assert client.post("/api/productivity/refresh").status_code == 403

    def test_put_and_clear_override(self):
        repo = FakeRepo()
        client = _client(repo, user=ADMIN)
        r = client.put(
            "/api/productivity/github-identities", json={"user_id": OTHER, "github_login": "octo"}
        )
        assert r.status_code == 200
        assert r.json()["github_login"] == "octo" and r.json()["source"] == "override"
        listed = client.get("/api/productivity/github-identities").json()["identities"]
        assert {"user_id": OTHER, "email": None, "github_login": "octo", "source": "override"} in (
            listed
        )
        cleared = client.put(
            "/api/productivity/github-identities", json={"user_id": OTHER, "github_login": None}
        )
        assert cleared.json()["github_login"] is None and OTHER not in repo.overrides

    def test_login_owned_by_another_user_is_409(self):
        repo = FakeRepo()
        repo.overrides = {OTHER: "octo"}
        gh = AsyncMock()
        gh.linked_github_logins.return_value = {"user-linked": "Linked-Login"}
        gh.users.return_value = []
        client = _client(repo, user=ADMIN, gh=gh)
        r = client.put(
            "/api/productivity/github-identities", json={"user_id": ME, "github_login": "OCTO"}
        )
        assert r.status_code == 409 and ME not in repo.overrides
        r = client.put(
            "/api/productivity/github-identities",
            json={"user_id": ME, "github_login": "linked-login"},
        )
        assert r.status_code == 409
        # Re-saving a user's own login is fine.
        r = client.put(
            "/api/productivity/github-identities", json={"user_id": OTHER, "github_login": "octo"}
        )
        assert r.status_code == 200

    def test_invalid_login_is_422(self):
        r = _client(user=ADMIN).put(
            "/api/productivity/github-identities",
            json={"user_id": ME, "github_login": "bad login!"},
        )
        assert r.status_code == 422

    def test_refresh_enqueues_forced_job(self):
        queue = AsyncMock()
        queue.enqueue_job.side_effect = lambda name, job_id, **kw: job_id
        r = _client(user=ADMIN, queue=queue).post("/api/productivity/refresh?full=true")
        assert r.status_code == 202
        body = r.json()
        assert body["status"] == "queued" and body["full"] is True
        assert body["job_id"].startswith("productivity-refresh-full-")
        _, kwargs = queue.enqueue_job.call_args
        assert kwargs["force"] is True and kwargs["full"] is True

    def test_each_refresh_gets_a_unique_job_id(self):
        """A fixed id is rejected by arq for keep_result after a run; ids must differ."""
        queue = AsyncMock()
        queue.enqueue_job.side_effect = lambda name, job_id, **kw: job_id
        client = _client(user=ADMIN, queue=queue)
        ids = {client.post("/api/productivity/refresh").json()["job_id"] for _ in range(3)}
        assert len(ids) == 3
        passed = [c.kwargs["job_id"] for c in queue.enqueue_job.call_args_list]
        assert len(set(passed)) == 3

    def test_worker_runs_the_enqueued_job_once_with_a_long_timeout(self):
        from neura.queue.worker import WorkerSettings

        fn = next(
            f
            for f in WorkerSettings.functions
            if getattr(f, "name", getattr(f, "__name__", None)) == "process_productivity_rollup"
        )
        # A bare coroutine would inherit job_timeout=900 and the default
        # retries: a full backfill would be cancelled and restarted forever.
        assert getattr(fn, "max_tries", None) == 1
        assert (getattr(fn, "timeout_s", None) or 0) >= 3 * 3600

    def test_refresh_without_queue_is_503(self):
        assert _client(user=ADMIN).post("/api/productivity/refresh").status_code == 503


def test_metrics_catalogue_covers_hourly_set():
    body = _client().get("/api/productivity/metrics").json()
    keys = {m["key"] for m in body["metrics"]}
    assert set(HOURLY_METRICS) <= keys
    assert {"engaged_hours", "agent_hours_total", "avg_wait_between_turns_min"} <= keys
    peak = next(m for m in body["metrics"] if m["key"] == "peak_concurrent_steered")
    assert peak["aggregation"] == "max"


def test_resolve_github_logins_verified_link_wins_and_is_order_independent():
    linked = {"b": "Octo", "c": "cee"}
    overrides = {"a": "octo", "z": "cee", "c": "cee-typo"}
    expected = {"b": "Octo", "c": "cee-typo"}
    assert resolve_github_logins(linked, overrides) == expected
    # Same answer whatever order the rows arrive in.
    rev = resolve_github_logins(
        dict(reversed(list(linked.items()))), dict(reversed(list(overrides.items())))
    )
    assert rev == expected
    # Two overrides on one login: the smallest user id keeps it.
    assert resolve_github_logins({}, {"y": "x1", "m": "X1"}) == {"m": "X1"}


def test_scoped_lookup_never_takes_a_login_owned_outside_the_scope():
    repo = FakeRepo()
    repo.overrides = {ME: "shared"}
    gh = AsyncMock()
    gh.linked_github_logins.side_effect = lambda ids: (
        {OTHER: "shared"} if ids is None or OTHER in ids else {}
    )
    gh.users.return_value = []
    gh.prs.return_value = []
    gh.issues_opened.return_value = []
    gh.prs_reviewed_for_others.return_value = {}
    body = _client(repo, gh=gh).get("/api/productivity/summary").json()
    # OTHER's verified link owns "shared"; ME's override does not map.
    assert body["people"][0]["metrics"]["prs_opened"] is None


# ---------------------------------------------------------------- agent cost (035)


class _CostRepo(FakeRepo):
    def __init__(self) -> None:
        super().__init__()
        self.cost_rows: list[dict[str, Any]] = []

    async def agent_cost_rows(self, user_ids, start, end):
        self.calls.append(("agent_cost_rows", user_ids))
        return [r for r in self.cost_rows if user_ids is None or r["user_id"] in user_ids]


def _cost_row(root: str, user: str, model: str | None, tokens: int) -> dict[str, Any]:
    return {
        "root_id": root,
        "user_id": user,
        "provider": "claude",
        "model": model,
        "sessions": 2,
        "input_tokens": tokens,
        "output_tokens": 0,
        "cache_read_tokens": 0,
        "cache_create_tokens": 0,
    }


class TestAgentCost:
    def test_viewer_sees_only_self_priced_per_root(self):
        repo = _CostRepo()
        repo.cost_rows = [
            _cost_row("r1", ME, "claude-opus-4-8", 1_000_000),
            _cost_row("r2", ME, "claude-sonnet-4-6", 1_000_000),
            _cost_row("r3", ME, "mystery-model", 50),
            _cost_row("r4", OTHER, "claude-opus-4-8", 1_000_000),
        ]
        resp = _client(repo).get("/api/productivity/agent-cost")
        assert resp.status_code == 200
        assert ("agent_cost_rows", [ME]) in repo.calls
        (person,) = resp.json()["people"]
        assert person["user_id"] == ME
        assert person["compute_units"] == pytest.approx(8.0)
        assert person["root_sessions"] == 3
        assert person["sessions"] == 6
        assert person["cu_per_root"] == pytest.approx(4.0)
        assert person["unpriced_tokens"] == 50
        assert person["model_mix"] == {
            "claude:claude-opus-4-8": 5.0,
            "claude:claude-sonnet-4-6": 3.0,
        }

    def test_admin_org_wide_and_empty_is_ok(self):
        repo = _CostRepo()
        resp = _client(repo, user=ADMIN).get("/api/productivity/agent-cost?user_ids=all")
        assert resp.status_code == 200
        assert resp.json()["people"] == []
        assert ("agent_cost_rows", None) in repo.calls


# ---------------------------------------------------------------- calibration (035)

ROOT = "11111111-1111-1111-1111-111111111111"


class _CalRepo(FakeRepo):
    def __init__(self) -> None:
        super().__init__()
        self.owners: dict[str, str] = {ROOT: ME}
        self.saved: list[tuple[str, str, float, str | None]] = []
        self.pair_rows: list[dict[str, Any]] = []
        self.candidate_rows: list[dict[str, Any]] = []

    async def family_owner(self, root_id):
        return self.owners.get(root_id)

    async def insert_calibration(self, root_id, user_id, hours, note):
        if any(s[0] == root_id for s in self.saved):
            return None
        self.saved.append((root_id, user_id, hours, note))
        return {
            "root_session_id": root_id,
            "user_id": user_id,
            "self_reported_hours": hours,
            "note": note,
            "reported_at": datetime(2026, 10, 19, tzinfo=UTC),
        }

    async def calibration_pairs(self, user_ids, start, end):
        self.calls.append(("calibration_pairs", user_ids))
        return [r for r in self.pair_rows if user_ids is None or r["user_id"] in user_ids]

    async def calibration_candidates(self, user_id, limit):
        self.calls.append(("calibration_candidates", user_id))
        return self.candidate_rows[:limit]


class TestCalibration:
    def test_owner_reports_hours(self):
        repo = _CalRepo()
        resp = _client(repo).post(
            "/api/productivity/calibration",
            json={"root_session_id": ROOT, "hours": 3.5, "note": "two files"},
        )
        assert resp.status_code == 200
        assert repo.saved == [(ROOT, ME, 3.5, "two files")]
        again = _client(repo).post(
            "/api/productivity/calibration", json={"root_session_id": ROOT, "hours": 9}
        )
        assert again.status_code == 409  # write-once
        assert repo.saved == [(ROOT, ME, 3.5, "two files")]

    def test_admin_cannot_report_for_someone_else(self):
        repo = _CalRepo()
        repo.owners[ROOT] = OTHER
        resp = _client(repo, user=ADMIN).post(
            "/api/productivity/calibration", json={"root_session_id": ROOT, "hours": 1}
        )
        assert resp.status_code == 403
        assert repo.saved == []

    @pytest.mark.parametrize(
        ("body", "status"),
        [
            ({"root_session_id": "22222222-2222-2222-2222-222222222222", "hours": 1}, 404),
            ({"root_session_id": ROOT, "hours": -1}, 422),
            ({"root_session_id": ROOT, "hours": 401}, 422),
            ({"root_session_id": "not-a-uuid", "hours": 1}, 422),
        ],
    )
    def test_rejects_bad_reports(self, body, status):
        repo = _CalRepo()
        assert _client(repo).post("/api/productivity/calibration", json=body).status_code == status
        assert repo.saved == []

    def test_candidates_are_the_callers_and_carry_no_estimate(self):
        repo = _CalRepo()
        repo.candidate_rows = [
            {"root_session_id": ROOT, "title": "Fix dedupe", "tool": "claude", "repo_name": "n"}
        ]
        resp = _client(repo).get("/api/productivity/calibration/candidates")
        assert resp.status_code == 200
        assert ("calibration_candidates", ME) in repo.calls
        (item,) = resp.json()
        assert "human_equiv_hours" not in item and "estimated_hours" not in item

    def test_stats_are_scoped_and_bucketed(self):
        repo = _CalRepo()
        repo.pair_rows = [
            {
                "root_session_id": ROOT,
                "user_id": ME,
                "self_reported_hours": 4.0,
                "human_equiv_hours": 6.0,
                "complexity": "medium",
                "title": "t",
                "prompt_version": "3",
                "reported_at": datetime(2026, 10, 19, tzinfo=UTC),
            }
        ] * 5 + [
            {
                "root_session_id": ROOT,
                "user_id": OTHER,
                "self_reported_hours": 1.0,
                "human_equiv_hours": 1.0,
                "complexity": "small",
                "reported_at": datetime(2026, 10, 19, tzinfo=UTC),
            }
        ]
        resp = _client(repo).get("/api/productivity/calibration")
        assert resp.status_code == 200
        assert ("calibration_pairs", [ME]) in repo.calls
        body = resp.json()
        buckets = {b["complexity"]: b for b in body["buckets"]}
        assert buckets["medium"]["bias_hours"] == 2.0
        assert buckets["small"]["n"] == 0
        assert len(body["pairs"]) == 5
        assert body["pairs"][0]["estimated_hours"] == 6.0


# ---------------------------------------------------------------- efficiency score (035)


class _EffRepo(_CalRepo):
    def __init__(self) -> None:
        super().__init__()
        self.cost: list[dict[str, Any]] = []
        self.signals: list[dict[str, Any]] = []
        self.days: dict[str, int] = {}

    async def agent_cost_rows(self, user_ids, start, end):
        self.calls.append(("agent_cost_rows", user_ids))
        return self.cost

    async def root_signals(self, user_ids, start, end):
        self.calls.append(("root_signals", user_ids))
        return self.signals

    async def active_days(self, user_ids, start, end):
        return self.days


class _Gh:
    def __init__(self, merged: set[str]) -> None:
        self.merged = merged

    async def merged_pr_keys(self, keys):
        return {k for k in keys if k in self.merged}

    async def users(self, user_ids):
        return []


def _eff_repo(*, gate_open: bool) -> _EffRepo:
    repo = _EffRepo()
    for uid, hours in ((ME, 2.0), (OTHER, 4.0)):
        repo.days[uid] = 10
        for i in range(MIN_USEFUL):
            root = f"{uid}-r{i}"
            repo.cost.append(_cost_row(root, uid, "claude-sonnet-4-6", 100_000))  # 0.3 CU
            repo.signals.append(
                {
                    "root_id": root,
                    "user_id": uid,
                    "useful_work": i > 0 or uid == OTHER,  # ME root 0: useful via its PR
                    "human_equiv_hours": hours,
                    "prompt_version": "3",
                    "stuck": i == 1,
                    "dead_ends": False,
                    "prs": ["abhirupghosh/neura#1"] if i == 0 and uid == ME else None,
                }
            )
    if gate_open:
        repo.pair_rows = [
            {
                "user_id": f"u{i % 5}",
                "human_equiv_hours": 4.0,
                "self_reported_hours": 4.0,
                "complexity": ("medium", "large")[i % 2],
            }
            for i in range(30)
        ]
    return repo


MIN_USEFUL = 10


class TestEfficiency:
    def test_closed_gate_withholds_scores_but_shows_metrics(self):
        repo = _eff_repo(gate_open=False)
        resp = _client(repo, gh=_Gh({"abhirupghosh/neura#1"})).get("/api/productivity/efficiency")
        assert resp.status_code == 200
        body = resp.json()
        assert body["gate"]["passed"] is False and body["gate"]["reasons"]
        (me,) = body["people"]  # a viewer sees only themself
        assert me["user_id"] == ME
        assert me["grade"] == "calibrating" and me["score"] is None
        assert me["useful_sessions"] == MIN_USEFUL and me["merged_prs"] == 1
        # Estimated hours stay hidden with the scores, so they can't anchor self-reports.
        assert me["useful_hours"] is None
        assert me["useful_hours_per_cu"] is None and me["useful_hours_per_day"] is None
        assert me["stuck_loop_rate"] == pytest.approx(0.1)
        assert body["team"]["distribution"] is None
        # Medians are org-wide even for a self-scoped viewer.
        assert ("root_signals", None) in repo.calls

    def test_open_gate_scores_against_org_medians(self):
        repo = _eff_repo(gate_open=True)
        body = (
            _client(repo, user=ADMIN, gh=_Gh({"abhirupghosh/neura#1"}))
            .get("/api/productivity/efficiency?user_ids=all")
            .json()
        )
        people = {p["user_id"]: p for p in body["people"]}
        assert body["gate"]["passed"] is True
        assert people[ME]["grade"] == "scored" and people[OTHER]["grade"] == "scored"
        # OTHER gets twice the hours for the same spend, so ranks higher.
        assert people[OTHER]["score"] > people[ME]["score"]
        # Two gradeable people: medians would leak the other person's figure.
        assert body["team"]["people_scored"] == 0
        assert body["team"]["median_hours_per_cu"] is None
        assert body["team"]["median_hours_per_day"] is None
        assert body["team"]["distribution"] is None

    def test_preview_calls_are_logged(self, monkeypatch):
        from neura.server import api_productivity as mod

        seen: list[tuple[str, dict]] = []
        monkeypatch.setattr(mod.log, "info", lambda event, **kw: seen.append((event, kw)))
        repo = _eff_repo(gate_open=False)
        _client(repo, user=ADMIN).get("/api/productivity/efficiency?preview=true&user_ids=all")
        assert seen and seen[0][0] == "productivity.efficiency_preview"
        assert seen[0][1]["scope"] == "all"

    def test_mostly_unpriced_person_is_unknown(self):
        repo = _eff_repo(gate_open=True)
        for i in range(MIN_USEFUL):
            row = _cost_row(f"{ME}-r{i}", ME, "grok-9", 10_000_000)
            row["provider"] = "grok"
            repo.cost.append(row)
        body = _client(repo, user=ADMIN).get("/api/productivity/efficiency?user_ids=all").json()
        me = next(p for p in body["people"] if p["user_id"] == ME)
        assert me["grade"] == "unknown" and me["score"] is None

    def test_preview_is_admin_only(self):
        repo = _eff_repo(gate_open=False)
        assert _client(repo).get("/api/productivity/efficiency?preview=true").status_code == 403
        body = _client(repo, user=ADMIN).get("/api/productivity/efficiency?preview=true").json()
        assert body["preview"] is True
        (me,) = body["people"]
        # Without GitHub the PR-only root isn't useful: under the minimum, so unknown.
        assert me["grade"] == "unknown" and body["github_available"] is False


class TestEfficiencyPricedShare:
    def test_hours_on_unpriced_usage_do_not_count_as_free(self):
        repo = _eff_repo(gate_open=True)
        # Without GitHub, ME's root 0 isn't useful: 9 useful roots x 2h = 18h. Give
        # root 2 as many unpriced tokens as priced ones, so half of its 2h count.
        row = _cost_row(f"{ME}-r2", ME, "grok-9", 100_000)
        row["provider"] = "grok"
        repo.cost.append(row)
        body = _client(repo, user=ADMIN).get("/api/productivity/efficiency?user_ids=all").json()
        me = next(p for p in body["people"] if p["user_id"] == ME)
        assert me["useful_hours"] == pytest.approx(18.0 - 1.0)

    def test_root_without_any_usage_adds_no_hours(self):
        repo = _eff_repo(gate_open=True)
        repo.cost = [c for c in repo.cost if c["root_id"] != f"{ME}-r1"]
        body = _client(repo, user=ADMIN).get("/api/productivity/efficiency?user_ids=all").json()
        me = next(p for p in body["people"] if p["user_id"] == ME)
        assert me["useful_hours"] == pytest.approx(18.0 - 2.0)  # root 1 has no usage
