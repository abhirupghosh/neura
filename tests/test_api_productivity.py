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
)
from neura.telemetry.productivity import HOURLY_METRICS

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

    async def list_people(self, user_ids):
        self.calls.append(("list_people", user_ids))
        return [p for p in self.people if user_ids is None or p["user_id"] in user_ids]

    async def computed_through(self):
        return datetime(2026, 9, 24, 12, tzinfo=UTC)

    async def hourly(self, user_ids, start, end):
        self.calls.append(("hourly", user_ids))
        return [r for r in self.hourly_rows if user_ids is None or r["user_id"] in user_ids]

    async def summary_prompts(self, user_ids, start, end):
        self.calls.append(("summary_prompts", user_ids))
        return [r for r in self.prompt_rows if user_ids is None or r["user_id"] in user_ids]

    async def summary_sessions(self, user_ids, start, end):
        return []

    async def summary_questions(self, user_ids, start, end):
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
        assert ("summary_prompts", [ME]) in repo.calls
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
        assert ("summary_prompts", [OTHER]) in repo.calls
        r = client.get("/api/productivity/summary?user_ids=all")
        assert r.status_code == 200
        assert ("summary_prompts", None) in repo.calls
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
