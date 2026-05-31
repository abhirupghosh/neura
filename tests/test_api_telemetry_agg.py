"""Tests for the ``/api/telemetry/agg/*`` continuous-aggregate routes (NEURA-649).

Mirrors the AsyncMock-backed pattern from
``tests/test_api_telemetry.py``: override the auth + rate-limit
dependencies, stamp ``request.state.user`` via middleware, hang a
mocked ``telemetry_agg_repo`` off ``app.state.ctx``. The SQL itself
(``TelemetryAggregateRepository.query``) is exercised in this file at
the *query-construction* level (verify it was called with the right
args), not at the SQL-execution level — Timescale CAGG behaviour is
covered by the migration smoke test.

Coverage matrix:

* :class:`TestAggAuth` — every endpoint 401s without a per-user identity.
* :class:`TestAggSessions` — happy-path; rolled-up envelope structure.
* :class:`TestAggTools` — group_by passes through; filter args land
  on the repo call.
* :class:`TestAggSkills` — empty-rows shape.
* :class:`TestAggTokens` — int / Decimal coercion in the metrics dict.
* :class:`TestAggFailures` — failure-kind metrics + 4-column envelope.
* :class:`TestAggQueryParams` — bucket grain validation, group_by /
  CAGG compatibility 422, time window resolution.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from starlette.middleware.base import BaseHTTPMiddleware

from neura.config import get_settings
from neura.db.repositories.telemetry_agg_repo import (
    _CAGG_SPECS,
    TelemetryAggregateRepository,
)
from neura.server.api_auth import (
    api_auth_dependency,
    rate_limit_dependency,
    read_rate_limit_dependency,
)
from neura.server.api_telemetry import telemetry_read_router, telemetry_router


@dataclass
class _U:
    id: str = "user-1"
    role: str = "viewer"
    is_active: bool = True


_UNSET: Any = object()


def _client(
    *,
    agg: object | None = None,
    user: _U | None | Any = _UNSET,
    auth: bool = True,
) -> TestClient:
    """Build a TestClient with the agg repo and (optional) user stamped."""
    if user is _UNSET:
        user = _U()
    app = FastAPI()
    app.include_router(telemetry_router)
    app.include_router(telemetry_read_router)
    if auth:
        app.dependency_overrides[api_auth_dependency] = lambda: "test"
        app.dependency_overrides[rate_limit_dependency] = lambda: None
        app.dependency_overrides[read_rate_limit_dependency] = lambda: None

    class UserMiddleware(BaseHTTPMiddleware):
        async def dispatch(self, request, call_next):
            if user is not None:
                request.state.user = user
            return await call_next(request)

    app.add_middleware(UserMiddleware)
    app.state.ctx = SimpleNamespace(
        telemetry_device_repo=None,
        telemetry_session_repo=None,
        telemetry_event_repo=None,
        telemetry_agg_repo=agg,
    )
    return TestClient(app)


def _fake_agg_repo(
    *,
    rows: list[dict[str, Any]] | None = None,
    supports_group_by: bool = True,
) -> AsyncMock:
    """Build an AsyncMock that satisfies the route's repo contract.

    Wraps a real ``TelemetryAggregateRepository`` instance for the
    sync ``spec()`` + ``kind_supports_group_by()`` methods (those are
    pure functions over class data — no DB), but mocks ``query()``.
    """
    repo = AsyncMock(spec=TelemetryAggregateRepository)
    real = TelemetryAggregateRepository(db=None)  # type: ignore[arg-type]
    repo.spec.side_effect = real.spec
    repo.kind_supports_group_by.side_effect = (
        real.kind_supports_group_by if supports_group_by else lambda *a, **k: False
    )
    repo.query.return_value = rows or []
    return repo


@pytest.fixture(autouse=True)
def _settings_env(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("GITHUB_WEBHOOK_SECRET", "ci-test-secret")
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


# ---------------------------------------------------------------------------
# Auth — every agg route requires a per-user identity
# ---------------------------------------------------------------------------


class TestAggAuth:
    @pytest.mark.parametrize(
        "path",
        [
            "/api/telemetry/agg/sessions",
            "/api/telemetry/agg/tools",
            "/api/telemetry/agg/skills",
            "/api/telemetry/agg/tokens",
            "/api/telemetry/agg/failures",
        ],
    )
    def test_missing_user_state_returns_401(self, path: str) -> None:
        """Every agg endpoint rejects shared-token / no-user-header requests."""
        client = _client(agg=_fake_agg_repo(), user=None)
        r = client.get(path)
        assert r.status_code == 401
        assert "per-user identity" in r.json()["detail"].lower()

    def test_503_when_agg_repo_missing(self) -> None:
        """Unwired telemetry DSN → 503 on every agg call."""
        client = _client(agg=None)
        r = client.get("/api/telemetry/agg/sessions")
        assert r.status_code == 503


# ---------------------------------------------------------------------------
# Sessions — envelope + dimension projection
# ---------------------------------------------------------------------------


class TestAggSessions:
    def test_returns_envelope_with_buckets_and_dimensions(self) -> None:
        t0 = datetime(2026, 5, 29, 0, 0, tzinfo=UTC)
        rows = [
            {
                "bucket": t0,
                "user_id": "user-1",
                "repo_name": "neura",
                "sessions": 4,
                "distinct_users": 1,
            },
            {
                "bucket": t0 + timedelta(days=1),
                "user_id": "user-1",
                "repo_name": "neura",
                "sessions": 6,
                "distinct_users": 1,
            },
        ]
        repo = _fake_agg_repo(rows=rows)
        client = _client(agg=repo)

        r = client.get(
            "/api/telemetry/agg/sessions?"
            "bucket=day&from=2026-05-29T00:00:00Z&to=2026-05-31T00:00:00Z"
        )
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["bucket"] == "day"
        assert body["total_buckets"] == 2
        assert body["total_dimensions"] == 1  # same (user, repo) pair both rows
        assert len(body["rows"]) == 2
        row0 = body["rows"][0]
        assert row0["dimensions"] == {"user_id": "user-1", "repo_name": "neura"}
        assert row0["metrics"] == {"sessions": 4, "distinct_users": 1}

        # Repo was called with the auth user_id (not whatever query string passed).
        call_kwargs = repo.query.await_args.kwargs
        assert call_kwargs["user_id"] == "user-1"
        assert call_kwargs["kind"] == "sessions"
        assert call_kwargs["bucket"] == "day"

    def test_default_window_is_last_7_days(self) -> None:
        repo = _fake_agg_repo(rows=[])
        client = _client(agg=repo)
        r = client.get("/api/telemetry/agg/sessions")
        assert r.status_code == 200
        kwargs = repo.query.await_args.kwargs
        delta = kwargs["to"] - kwargs["from_"]
        # 7d ± a small drift for clock-read latency.
        assert (
            timedelta(days=7) - timedelta(seconds=10)
            <= delta
            <= timedelta(days=7) + timedelta(seconds=10)
        )


# ---------------------------------------------------------------------------
# Tools — group_by + filter args
# ---------------------------------------------------------------------------


class TestAggTools:
    def test_group_by_tool_passes_through_to_repo(self) -> None:
        t0 = datetime(2026, 5, 29, 0, 0, tzinfo=UTC)
        rows = [
            {
                "bucket": t0,
                "tool_name_canonical": "Bash",
                "tool_calls": 12,
                "tool_errors": 1,
            },
            {
                "bucket": t0,
                "tool_name_canonical": "Read",
                "tool_calls": 45,
                "tool_errors": 0,
            },
        ]
        repo = _fake_agg_repo(rows=rows)
        client = _client(agg=repo)
        r = client.get("/api/telemetry/agg/tools?group_by=tool&bucket=day")
        assert r.status_code == 200
        body = r.json()
        assert body["total_dimensions"] == 2
        assert body["rows"][0]["dimensions"] == {"tool_name_canonical": "Bash"}
        assert body["rows"][0]["metrics"]["tool_calls"] == 12

        call_kwargs = repo.query.await_args.kwargs
        assert call_kwargs["group_by"] == "tool"
        assert call_kwargs["kind"] == "tools"

    def test_repo_name_filter_lands_on_repo_call(self) -> None:
        repo = _fake_agg_repo(rows=[])
        client = _client(agg=repo)
        r = client.get("/api/telemetry/agg/tools?repo_name=neura")
        assert r.status_code == 200
        kwargs = repo.query.await_args.kwargs
        assert kwargs["repo_name"] == "neura"


# ---------------------------------------------------------------------------
# Skills — empty result shape
# ---------------------------------------------------------------------------


class TestAggSkills:
    def test_empty_rows_returns_zero_totals(self) -> None:
        repo = _fake_agg_repo(rows=[])
        client = _client(agg=repo)
        r = client.get("/api/telemetry/agg/skills")
        assert r.status_code == 200
        body = r.json()
        assert body["rows"] == []
        assert body["total_buckets"] == 0
        assert body["total_dimensions"] == 0


# ---------------------------------------------------------------------------
# Tokens — Decimal / int coercion in metrics dict
# ---------------------------------------------------------------------------


class TestAggTokens:
    def test_decimal_metrics_coerced_to_int(self) -> None:
        from decimal import Decimal

        t0 = datetime(2026, 5, 29, 0, 0, tzinfo=UTC)
        # asyncpg returns SUM(bigint) as Decimal in some setups —
        # verify we coerce to int round-trippably so the JSON payload
        # stays numeric.
        rows = [
            {
                "bucket": t0,
                "gen_ai_request_model": "claude-opus-4-7",
                "input_tokens": Decimal("12345"),
                "output_tokens": Decimal("6789"),
                "cache_read_tokens": Decimal("0"),
                "cache_create_tokens": Decimal("100"),
            }
        ]
        repo = _fake_agg_repo(rows=rows)
        client = _client(agg=repo)
        r = client.get("/api/telemetry/agg/tokens")
        assert r.status_code == 200
        body = r.json()
        metrics = body["rows"][0]["metrics"]
        assert metrics["input_tokens"] == 12345
        assert metrics["output_tokens"] == 6789
        assert metrics["cache_create_tokens"] == 100
        # All ints (not stringified Decimals).
        for v in metrics.values():
            assert isinstance(v, int)

    def test_null_metrics_default_to_zero(self) -> None:
        t0 = datetime(2026, 5, 29, 0, 0, tzinfo=UTC)
        rows = [
            {
                "bucket": t0,
                "gen_ai_request_model": None,
                "input_tokens": None,
                "output_tokens": None,
                "cache_read_tokens": None,
                "cache_create_tokens": None,
            }
        ]
        repo = _fake_agg_repo(rows=rows)
        client = _client(agg=repo)
        r = client.get("/api/telemetry/agg/tokens")
        assert r.status_code == 200
        metrics = r.json()["rows"][0]["metrics"]
        assert all(v == 0 for v in metrics.values())


# ---------------------------------------------------------------------------
# Failures — 4-column metrics envelope
# ---------------------------------------------------------------------------


class TestAggFailures:
    def test_returns_four_failure_counters(self) -> None:
        t0 = datetime(2026, 5, 29, 0, 0, tzinfo=UTC)
        rows = [
            {
                "bucket": t0,
                "user_id": "user-1",
                "repo_name": None,
                "hook_blocks": 2,
                "tool_denials": 3,
                "interruptions": 1,
                "tool_errors": 7,
            }
        ]
        repo = _fake_agg_repo(rows=rows)
        client = _client(agg=repo)
        r = client.get("/api/telemetry/agg/failures")
        assert r.status_code == 200
        metrics = r.json()["rows"][0]["metrics"]
        assert metrics == {
            "hook_blocks": 2,
            "tool_denials": 3,
            "interruptions": 1,
            "tool_errors": 7,
        }


# ---------------------------------------------------------------------------
# Query-parameter validation
# ---------------------------------------------------------------------------


class TestAggQueryParams:
    def test_invalid_bucket_value_returns_422(self) -> None:
        repo = _fake_agg_repo()
        client = _client(agg=repo)
        r = client.get("/api/telemetry/agg/sessions?bucket=month")
        # ``month`` is not in the BucketGrain literal — Pydantic 422.
        assert r.status_code == 422

    def test_invalid_group_by_value_returns_422(self) -> None:
        repo = _fake_agg_repo()
        client = _client(agg=repo)
        r = client.get("/api/telemetry/agg/sessions?group_by=foo")
        assert r.status_code == 422

    def test_group_by_tool_on_sessions_cagg_returns_422(self) -> None:
        """The agg_sessions CAGG has no tool dimension — reject group_by=tool."""
        # Need a repo with the *real* kind_supports_group_by behaviour
        # so the route's 422 fires correctly.
        repo = _fake_agg_repo()
        client = _client(agg=repo)
        r = client.get("/api/telemetry/agg/sessions?group_by=tool")
        assert r.status_code == 422
        assert "tool" in r.text.lower()

    def test_group_by_skill_on_failures_cagg_returns_422(self) -> None:
        repo = _fake_agg_repo()
        client = _client(agg=repo)
        r = client.get("/api/telemetry/agg/failures?group_by=skill")
        assert r.status_code == 422

    def test_group_by_user_works_on_every_cagg(self) -> None:
        """user_id is a dimension on every CAGG, so group_by=user is universal."""
        repo = _fake_agg_repo()
        client = _client(agg=repo)
        for kind in ("sessions", "tools", "skills", "tokens", "failures"):
            r = client.get(f"/api/telemetry/agg/{kind}?group_by=user")
            assert r.status_code == 200, f"{kind}: {r.text}"

    def test_limit_above_max_returns_422(self) -> None:
        repo = _fake_agg_repo()
        client = _client(agg=repo)
        r = client.get("/api/telemetry/agg/sessions?limit=10001")
        assert r.status_code == 422

    def test_to_le_from_returns_400(self) -> None:
        repo = _fake_agg_repo()
        client = _client(agg=repo)
        r = client.get(
            "/api/telemetry/agg/sessions?from=2026-05-30T00:00:00Z&to=2026-05-29T00:00:00Z"
        )
        assert r.status_code == 400

    def test_bucket_passes_through_to_repo(self) -> None:
        """Each bucket grain reaches the repo verbatim."""
        repo = _fake_agg_repo()
        client = _client(agg=repo)
        for bucket in ("hour", "day", "week"):
            r = client.get(f"/api/telemetry/agg/sessions?bucket={bucket}")
            assert r.status_code == 200
            assert repo.query.await_args.kwargs["bucket"] == bucket

    def test_caller_user_id_query_param_ignored_in_favor_of_auth(self) -> None:
        """``user_id=`` query-string is silently ignored — auth wins."""
        repo = _fake_agg_repo()
        client = _client(agg=repo)
        r = client.get("/api/telemetry/agg/sessions?user_id=someone-else")
        assert r.status_code == 200
        # The repo always sees the authenticated user_id ("user-1"
        # from the default `_U()` fixture), never the query-string
        # value.
        assert repo.query.await_args.kwargs["user_id"] == "user-1"


# ---------------------------------------------------------------------------
# Spec metadata smoke test — guards against migration / repo drift
# ---------------------------------------------------------------------------


class TestCaggSpecs:
    def test_five_caggs_registered(self) -> None:
        assert set(_CAGG_SPECS.keys()) == {
            "sessions",
            "tools",
            "skills",
            "tokens",
            "failures",
        }

    def test_every_cagg_carries_user_id_and_repo_name(self) -> None:
        for kind, spec in _CAGG_SPECS.items():
            assert "user_id" in spec.dimensions, kind
            assert "repo_name" in spec.dimensions, kind

    def test_metric_columns_are_non_empty(self) -> None:
        for kind, spec in _CAGG_SPECS.items():
            assert len(spec.metrics) > 0, kind
