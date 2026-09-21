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
* :class:`TestTelemetryCapabilities` — ``/capabilities`` advertises
  the caller's read scopes from the same role the gate enforces.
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


def _fake_user_repo(row: _U | None) -> AsyncMock:
    """A ``ctx.user_repo`` stand-in whose ``get_by_id`` returns ``row``.

    Deliberately *not* the role authority. ``_is_org_admin`` reads the role
    off ``request.state.user``; this fake exists so a test can make the
    stored row disagree with it and assert that the stored row loses — the
    shape ``api_auth._drop_admin_on_unverified_email_link`` creates.
    """
    repo = AsyncMock()
    repo.get_by_id.return_value = row
    return repo


def _client(
    *,
    agg: object | None = None,
    parallelism: object | None = None,
    user: _U | None | Any = _UNSET,
    user_repo: object | None | Any = _UNSET,
    auth: bool = True,
) -> TestClient:
    """Build a TestClient with the agg repo and (optional) user stamped.

    ``user_repo`` defaults to a fake echoing the stamped ``user`` back
    as the DB row. Pass ``user_repo=None`` for an unwired context
    (``_is_org_admin`` must fail closed), or an explicit fake to make
    the DB role differ from the request-state one.
    """
    if user is _UNSET:
        user = _U()
    if user_repo is _UNSET:
        user_repo = _fake_user_repo(user if isinstance(user, _U) else None)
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
        telemetry_parallelism_repo=parallelism,
        user_repo=user_repo,
    )
    return TestClient(app)


def _fake_agg_repo(
    *,
    rows: list[dict[str, Any]] | None = None,
    supports_group_by: bool = True,
    truncated: bool = False,
) -> AsyncMock:
    """Build an AsyncMock that satisfies the route's repo contract.

    Wraps a real ``TelemetryAggregateRepository`` instance for the
    sync ``spec()`` + ``kind_supports_group_by()`` methods (those are
    pure functions over class data — no DB), but mocks ``query()``.

    ``query()`` returns the ``(rows, truncated)`` pair the real repo
    returns — ``truncated`` says the row cap was hit and the oldest
    buckets were dropped.
    """
    repo = AsyncMock(spec=TelemetryAggregateRepository)
    real = TelemetryAggregateRepository(db=None)  # type: ignore[arg-type]
    repo.spec.side_effect = real.spec
    repo.kind_supports_group_by.side_effect = (
        real.kind_supports_group_by if supports_group_by else lambda *a, **k: False
    )
    repo.query.return_value = (rows or [], truncated)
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
# Failures — 5-column metrics envelope (telemetry migration 014)
# ---------------------------------------------------------------------------


class TestAggFailures:
    def test_returns_five_failure_counters(self) -> None:
        t0 = datetime(2026, 5, 29, 0, 0, tzinfo=UTC)
        rows = [
            {
                "bucket": t0,
                "user_id": "user-1",
                "repo_name": None,
                "hook_blocks": 2,
                "hook_non_blocking_errors": 5,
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
            "hook_non_blocking_errors": 5,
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

    def test_caller_user_id_without_scope_is_forbidden_not_silently_self(self) -> None:
        """A bare ``user_id=`` naming somebody else is 403, not a relabelled self-read.

        Replaces the pre-scope test that asserted the parameter was
        silently ignored — returning 200 with the caller's own rows
        under another user's label is the bug this contract fixes.
        """
        repo = _fake_agg_repo()
        client = _client(agg=repo)
        r = client.get("/api/telemetry/agg/sessions?user_id=someone-else")
        assert r.status_code == 403
        assert "admin" in r.json()["detail"].lower()
        # No repo round-trip at all — no rows to relabel.
        repo.query.assert_not_awaited()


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


# ---------------------------------------------------------------------------
# /agg/batch — fan-out endpoint (NEURA-655)
# ---------------------------------------------------------------------------


def _fake_parallelism_repo(
    *,
    parallelism_rows: list[dict[str, Any]] | None = None,
    aggregated_rows: list[dict[str, Any]] | None = None,
    session_owner: str | None = "user-1",
    transition_rows: list[dict[str, Any]] | None = None,
) -> AsyncMock:
    """Build an AsyncMock for the parallelism / transitions repo."""
    repo = AsyncMock()
    # (rows, truncated) — the repo signals a capped read the same way
    # ``TelemetryAggregateRepository.query`` does.
    repo.list_parallelism.return_value = (parallelism_rows or [], False)
    repo.aggregate_transitions.return_value = aggregated_rows or []
    repo.get_session_owner.return_value = session_owner
    repo.list_transitions_for_session.return_value = transition_rows or []
    return repo


class TestAggBatchHappyPath:
    def test_three_queries_returns_three_responses_in_order(self) -> None:
        """Happy path: a batch of sessions+tools+failures returns three slots."""
        t0 = datetime(2026, 5, 29, 0, 0, tzinfo=UTC)
        sessions_rows = [
            {
                "bucket": t0,
                "user_id": "user-1",
                "repo_name": "neura",
                "sessions": 4,
                "distinct_users": 1,
            }
        ]
        # The same fake repo serves every agg primitive via the kind
        # arg the dispatcher passes to ``query``. We stamp one rowset
        # and rely on the kind arg's spec to drive the projection.
        repo = _fake_agg_repo(rows=sessions_rows)
        client = _client(agg=repo)

        body = {
            "queries": [
                {"primitive": "sessions", "params": {"bucket": "day"}},
                {"primitive": "tools", "params": {"bucket": "day", "group_by": "tool"}},
                {"primitive": "failures", "params": {"bucket": "day"}},
            ]
        }
        r = client.post("/api/telemetry/agg/batch", json=body)
        assert r.status_code == 200, r.text
        payload = r.json()
        assert len(payload["responses"]) == 3
        # Same order as input.
        assert payload["responses"][0]["primitive"] == "sessions"
        assert payload["responses"][1]["primitive"] == "tools"
        assert payload["responses"][2]["primitive"] == "failures"
        # All succeeded.
        for item in payload["responses"]:
            assert item["error"] is None
            assert item["response"] is not None
            assert "rows" in item["response"]

    def test_repo_invoked_with_auth_user_for_every_subquery(self) -> None:
        """The authenticated user_id is enforced on every dispatched sub-query."""
        repo = _fake_agg_repo(rows=[])
        client = _client(agg=repo)
        body = {
            "queries": [
                {"primitive": "sessions", "params": {}},
                {"primitive": "tools", "params": {}},
            ]
        }
        r = client.post("/api/telemetry/agg/batch", json=body)
        assert r.status_code == 200
        # Two underlying repo calls, both stamped with the auth user.
        assert repo.query.await_count == 2
        for call in repo.query.await_args_list:
            assert call.kwargs["user_id"] == "user-1"

    def test_caller_user_id_in_sub_params_is_forbidden_for_agg(self) -> None:
        """A cross-user /agg/* sub-query is a forbidden slot, not a relabelled self-read.

        Replaces the pre-scope test that asserted the sub-query
        ``user_id`` was silently dropped in favour of the auth user.
        """
        repo = _fake_agg_repo(rows=[])
        client = _client(agg=repo)
        body = {
            "queries": [
                {"primitive": "sessions", "params": {"user_id": "someone-else"}},
            ]
        }
        r = client.post("/api/telemetry/agg/batch", json=body)
        assert r.status_code == 200
        item = r.json()["responses"][0]
        assert item["error"]["code"] == "forbidden"
        assert item["response"] is None
        repo.query.assert_not_awaited()

    def test_parallelism_subquery_routes_to_parallelism_repo(self) -> None:
        """A 'parallelism' primitive lands on the parallelism repo, not the agg one."""
        from datetime import date as _date

        agg = _fake_agg_repo(rows=[])
        parallelism = _fake_parallelism_repo(
            parallelism_rows=[
                {
                    "user_id": "user-1",
                    "day": _date(2026, 5, 29),
                    "peak_concurrent_sessions": 3,
                    "total_overlap_minutes": 45,
                    "longest_overlap_minutes": 12,
                    "sessions_with_overlap": 2,
                    "sessions_total": 5,
                    "computed_at": datetime(2026, 5, 29, 0, 0, tzinfo=UTC),
                }
            ]
        )
        client = _client(agg=agg, parallelism=parallelism)

        r = client.post(
            "/api/telemetry/agg/batch",
            json={"queries": [{"primitive": "parallelism", "params": {}}]},
        )
        assert r.status_code == 200, r.text
        body = r.json()
        item = body["responses"][0]
        assert item["error"] is None
        assert len(item["response"]["rows"]) == 1
        assert item["response"]["rows"][0]["peak_concurrent_sessions"] == 3
        parallelism.list_parallelism.assert_awaited_once()


class TestAggBatchPerItemErrorIsolation:
    def test_invalid_sub_query_does_not_collapse_batch(self) -> None:
        """A single invalid sub-query produces an error slot; others succeed."""
        repo = _fake_agg_repo(rows=[])
        client = _client(agg=repo)
        body = {
            "queries": [
                {"primitive": "sessions", "params": {}},  # valid
                {"primitive": "tools", "params": {"bucket": "month"}},  # invalid
                {"primitive": "failures", "params": {}},  # valid
            ]
        }
        r = client.post("/api/telemetry/agg/batch", json=body)
        assert r.status_code == 200
        items = r.json()["responses"]
        assert len(items) == 3
        assert items[0]["error"] is None
        assert items[1]["error"] is not None
        assert items[1]["error"]["code"] == "invalid_params"
        assert items[1]["response"] is None
        assert items[2]["error"] is None

    def test_unknown_param_returns_invalid_params(self) -> None:
        """A typo on a sub-query param surfaces as invalid_params, not silently dropped."""
        repo = _fake_agg_repo(rows=[])
        client = _client(agg=repo)
        body = {
            "queries": [
                {"primitive": "sessions", "params": {"bukket": "day"}},
            ]
        }
        r = client.post("/api/telemetry/agg/batch", json=body)
        assert r.status_code == 200
        item = r.json()["responses"][0]
        assert item["error"]["code"] == "invalid_params"

    def test_group_by_mismatch_surfaces_as_unsupported(self) -> None:
        """A (kind, group_by) mismatch is the dispatcher's 422 → 'unsupported'."""
        repo = _fake_agg_repo()
        client = _client(agg=repo)
        body = {
            "queries": [
                {
                    "primitive": "sessions",
                    "params": {"group_by": "tool"},  # tool not on sessions CAGG
                }
            ]
        }
        r = client.post("/api/telemetry/agg/batch", json=body)
        assert r.status_code == 200
        item = r.json()["responses"][0]
        assert item["error"]["code"] == "unsupported"

    def test_transitions_subquery_404_isolated_to_one_slot(self) -> None:
        """A not-owned session 404s in its slot, leaves the other slot fine."""
        agg = _fake_agg_repo(rows=[])
        parallelism = _fake_parallelism_repo(
            session_owner="other-user",  # different from "user-1"
            transition_rows=[],
        )
        client = _client(agg=agg, parallelism=parallelism)
        body = {
            "queries": [
                {"primitive": "sessions", "params": {}},
                {"primitive": "transitions", "params": {"session_id": "s-1"}},
            ]
        }
        r = client.post("/api/telemetry/agg/batch", json=body)
        assert r.status_code == 200
        items = r.json()["responses"]
        assert items[0]["error"] is None
        assert items[1]["error"]["code"] == "not_found"


class TestAggBatchValidation:
    def test_eleven_queries_returns_422(self) -> None:
        """MAX_BATCH_QUERIES=10 enforced by Pydantic max_length."""
        repo = _fake_agg_repo()
        client = _client(agg=repo)
        body = {"queries": [{"primitive": "sessions", "params": {}} for _ in range(11)]}
        r = client.post("/api/telemetry/agg/batch", json=body)
        assert r.status_code == 422

    def test_empty_queries_returns_422(self) -> None:
        """An empty list is a contract violation (min_length=1)."""
        repo = _fake_agg_repo()
        client = _client(agg=repo)
        r = client.post("/api/telemetry/agg/batch", json={"queries": []})
        assert r.status_code == 422

    def test_unknown_primitive_returns_422(self) -> None:
        """Pydantic's Literal rejects an unknown primitive at validation time."""
        repo = _fake_agg_repo()
        client = _client(agg=repo)
        body = {
            "queries": [
                {"primitive": "made_up_primitive", "params": {}},
            ]
        }
        r = client.post("/api/telemetry/agg/batch", json=body)
        assert r.status_code == 422

    def test_missing_auth_user_returns_401(self) -> None:
        """No per-user identity → 401 for the whole batch (no per-item degradation)."""
        repo = _fake_agg_repo()
        client = _client(agg=repo, user=None)
        body = {
            "queries": [
                {"primitive": "sessions", "params": {}},
            ]
        }
        r = client.post("/api/telemetry/agg/batch", json=body)
        assert r.status_code == 401

    def test_missing_agg_repo_returns_503(self) -> None:
        """No agg repo wired → 503 for the whole batch."""
        client = _client(agg=None)
        body = {
            "queries": [{"primitive": "sessions", "params": {}}],
        }
        r = client.post("/api/telemetry/agg/batch", json=body)
        assert r.status_code == 503

    def test_ten_queries_at_the_cap_succeeds(self) -> None:
        """Exactly MAX_BATCH_QUERIES queries pass through (boundary check)."""
        repo = _fake_agg_repo(rows=[])
        client = _client(agg=repo)
        body = {
            "queries": [{"primitive": "sessions", "params": {}} for _ in range(10)],
        }
        r = client.post("/api/telemetry/agg/batch", json=body)
        assert r.status_code == 200
        assert len(r.json()["responses"]) == 10


class TestAggBatchAuth:
    def test_per_user_identity_applies_to_every_subquery(self) -> None:
        """auth user_id is the only user_id that ever lands on the repo."""
        agg = _fake_agg_repo(rows=[])
        parallelism = _fake_parallelism_repo()
        client = _client(agg=agg, parallelism=parallelism)
        body = {
            "queries": [
                {"primitive": "sessions", "params": {}},
                {"primitive": "parallelism", "params": {}},
            ]
        }
        r = client.post("/api/telemetry/agg/batch", json=body)
        assert r.status_code == 200
        # Agg repo received the auth user_id, parallelism repo received it too.
        assert agg.query.await_args.kwargs["user_id"] == "user-1"
        assert parallelism.list_parallelism.await_args.kwargs["user_id"] == "user-1"

    def test_parallelism_subquery_with_other_user_returns_forbidden_slot(
        self,
    ) -> None:
        """Cross-user parallelism reads remain blocked at the batch layer."""
        agg = _fake_agg_repo(rows=[])
        parallelism = _fake_parallelism_repo()
        client = _client(agg=agg, parallelism=parallelism)
        body = {
            "queries": [
                {"primitive": "parallelism", "params": {"user_id": "other-user"}},
            ]
        }
        r = client.post("/api/telemetry/agg/batch", json=body)
        assert r.status_code == 200
        item = r.json()["responses"][0]
        assert item["error"]["code"] == "forbidden"


# ---------------------------------------------------------------------------
# scope= self / user / org — cross-user read contract
# ---------------------------------------------------------------------------
#
# The role that gates a cross-user read is read server-side from
# ``users.role`` via ``ctx.user_repo``, NOT from
# ``request.state.user.role`` — on the proxy auth path the latter comes
# from the unsigned ``X-User-Role`` header. The tests below therefore
# vary the row ``user_repo.get_by_id`` returns, and one of them proves
# a header-only "admin" on the request user does not buy access.


_ADMIN = _U(id="user-1", role="admin")
_VIEWER = _U(id="user-1", role="viewer")

_AGG_PATHS = [
    "/api/telemetry/agg/sessions",
    "/api/telemetry/agg/tools",
    "/api/telemetry/agg/skills",
    "/api/telemetry/agg/tokens",
    "/api/telemetry/agg/failures",
]


class TestAggScopeSelf:
    def test_no_scope_param_keeps_auth_user_scoping(self) -> None:
        """Omitting ``scope`` reproduces the pre-change behaviour exactly."""
        repo = _fake_agg_repo()
        client = _client(agg=repo)
        for path in _AGG_PATHS:
            r = client.get(path)
            assert r.status_code == 200, f"{path}: {r.text}"
            assert repo.query.await_args.kwargs["user_id"] == "user-1"

    def test_scope_self_with_own_user_id_is_allowed(self) -> None:
        """``scope=self&user_id=<me>`` is a no-op pass-through."""
        repo = _fake_agg_repo()
        client = _client(agg=repo)
        r = client.get("/api/telemetry/agg/sessions?scope=self&user_id=user-1")
        assert r.status_code == 200
        assert repo.query.await_args.kwargs["user_id"] == "user-1"

    def test_admin_with_scope_self_still_gets_only_own_rows(self) -> None:
        """An admin asking for ``scope=self`` is not silently widened."""
        repo = _fake_agg_repo()
        client = _client(agg=repo, user=_ADMIN)
        r = client.get("/api/telemetry/agg/sessions?scope=self")
        assert r.status_code == 200
        assert repo.query.await_args.kwargs["user_id"] == "user-1"

    def test_non_admin_cross_user_is_403_on_every_agg_path(self) -> None:
        """No agg endpoint leaks another user's rows — or the caller's relabelled."""
        repo = _fake_agg_repo(rows=[{"bucket": datetime(2026, 5, 29, tzinfo=UTC)}])
        client = _client(agg=repo, user=_VIEWER)
        for path in _AGG_PATHS:
            r = client.get(f"{path}?scope=user&user_id=other-user")
            assert r.status_code == 403, f"{path}: {r.text}"
            assert "rows" not in r.text
        repo.query.assert_not_awaited()

    def test_invalid_scope_value_returns_422(self) -> None:
        client = _client(agg=_fake_agg_repo())
        r = client.get("/api/telemetry/agg/sessions?scope=everyone")
        assert r.status_code == 422


class TestAggScopeUserAndOrg:
    def test_admin_scope_user_other_reaches_repo_with_that_user(self) -> None:
        repo = _fake_agg_repo()
        client = _client(agg=repo, user=_ADMIN)
        r = client.get("/api/telemetry/agg/sessions?scope=user&user_id=other-user")
        assert r.status_code == 200, r.text
        assert repo.query.await_args.kwargs["user_id"] == "other-user"

    def test_admin_scope_org_reaches_repo_with_none(self) -> None:
        """``scope=org`` drops the user predicate entirely (repo gets None)."""
        repo = _fake_agg_repo()
        client = _client(agg=repo, user=_ADMIN)
        r = client.get("/api/telemetry/agg/sessions?scope=org")
        assert r.status_code == 200, r.text
        assert repo.query.await_args.kwargs["user_id"] is None

    def test_admin_scope_org_with_group_by_user_is_allowed(self) -> None:
        """Per-user rows for an admin is the whole point of scope=org."""
        repo = _fake_agg_repo()
        client = _client(agg=repo, user=_ADMIN)
        r = client.get("/api/telemetry/agg/sessions?scope=org&group_by=user")
        assert r.status_code == 200, r.text
        assert repo.query.await_args.kwargs["user_id"] is None
        assert repo.query.await_args.kwargs["group_by"] == "user"

    def test_admin_scope_org_still_422s_on_unsupported_group_by(self) -> None:
        """The (kind, group_by) compatibility gate is not bypassed by scope=org."""
        repo = _fake_agg_repo()
        client = _client(agg=repo, user=_ADMIN)
        r = client.get("/api/telemetry/agg/sessions?scope=org&group_by=tool")
        assert r.status_code == 422

    def test_non_admin_scope_org_is_403(self) -> None:
        repo = _fake_agg_repo()
        client = _client(agg=repo, user=_VIEWER)
        r = client.get("/api/telemetry/agg/sessions?scope=org")
        assert r.status_code == 403
        assert "admin" in r.json()["detail"].lower()
        repo.query.assert_not_awaited()

    def test_scope_user_without_user_id_is_400(self) -> None:
        client = _client(agg=_fake_agg_repo(), user=_ADMIN)
        r = client.get("/api/telemetry/agg/sessions?scope=user")
        assert r.status_code == 400

    def test_scope_org_with_user_id_is_400(self) -> None:
        client = _client(agg=_fake_agg_repo(), user=_ADMIN)
        r = client.get("/api/telemetry/agg/sessions?scope=org&user_id=other-user")
        assert r.status_code == 400

    def test_scope_user_with_own_id_needs_no_admin_role(self) -> None:
        repo = _fake_agg_repo()
        client = _client(agg=repo, user=_VIEWER)
        r = client.get("/api/telemetry/agg/sessions?scope=user&user_id=user-1")
        assert r.status_code == 200, r.text
        assert repo.query.await_args.kwargs["user_id"] == "user-1"


class TestAggScopeFailsClosed:
    """``_is_org_admin`` answers from the authenticated user, nothing else.

    This helper used to re-read ``users.role`` by id through
    ``ctx.user_repo``, because the unsigned ``X-User-Role`` header could
    overwrite the in-memory role. ``api_auth`` no longer lets the header
    anywhere near that role — and it now *demotes*, in memory, an admin row
    that was adopted by the unsigned ``X-User-Email`` rather than by the
    signed id (``_drop_admin_on_unverified_email_link``). Against that, a DB
    re-read is not a defence but a bypass: it returns the stored ``admin``
    and discards the demotion. So the user on the request is the authority,
    and ``ctx.user_repo`` is not consulted here at all.
    """

    def test_the_user_repo_is_never_consulted(self) -> None:
        """No OLTP lookup backs the role decision — so none can sway it."""
        repo = _fake_agg_repo()
        user_repo = _fake_user_repo(_ADMIN)
        client = _client(agg=repo, user=_ADMIN, user_repo=user_repo)
        r = client.get("/api/telemetry/agg/sessions?scope=org")
        assert r.status_code == 200, r.text
        user_repo.get_by_id.assert_not_awaited()

    def test_missing_user_repo_is_irrelevant_to_scope_org(self) -> None:
        """An unwired ``ctx.user_repo`` no longer decides anything here."""
        repo = _fake_agg_repo()
        client = _client(agg=repo, user=_ADMIN, user_repo=None)
        r = client.get("/api/telemetry/agg/sessions?scope=org")
        assert r.status_code == 200, r.text

    def test_a_stored_admin_row_cannot_undo_an_in_memory_demotion(self) -> None:
        """The exploitable shape: DB says admin, the request's user says viewer.

        That is exactly the state ``_drop_admin_on_unverified_email_link``
        leaves behind when a signed-but-unknown id names an admin's address.
        Re-reading ``users.role`` would answer ``admin`` and hand the caller
        org-wide telemetry.
        """
        repo = _fake_agg_repo()
        client = _client(
            agg=repo,
            user=_VIEWER,
            user_repo=_fake_user_repo(_U(id="user-1", role="admin")),
        )
        r = client.get("/api/telemetry/agg/sessions?scope=org")
        assert r.status_code == 403
        repo.query.assert_not_awaited()

    def test_deactivated_admin_is_not_an_admin(self) -> None:
        repo = _fake_agg_repo()
        client = _client(agg=repo, user=_U(id="user-1", role="admin", is_active=False))
        r = client.get("/api/telemetry/agg/sessions?scope=org")
        assert r.status_code == 403
        repo.query.assert_not_awaited()

    def test_no_user_on_the_request_is_401(self) -> None:
        """Fail closed, and ahead of the role question entirely."""
        repo = _fake_agg_repo()
        client = _client(agg=repo, user=None)
        r = client.get("/api/telemetry/agg/sessions?scope=org")
        assert r.status_code == 401
        repo.query.assert_not_awaited()


class TestParallelismAndTransitionsScope:
    def test_parallelism_default_scope_uses_auth_user(self) -> None:
        parallelism = _fake_parallelism_repo()
        client = _client(agg=_fake_agg_repo(), parallelism=parallelism)
        r = client.get("/api/telemetry/parallelism")
        assert r.status_code == 200, r.text
        assert parallelism.list_parallelism.await_args.kwargs["user_id"] == "user-1"

    def test_parallelism_non_admin_cross_user_is_403(self) -> None:
        parallelism = _fake_parallelism_repo()
        client = _client(agg=_fake_agg_repo(), parallelism=parallelism, user=_VIEWER)
        r = client.get("/api/telemetry/parallelism?scope=user&user_id=other-user")
        assert r.status_code == 403
        parallelism.list_parallelism.assert_not_awaited()

    def test_parallelism_bare_other_user_id_is_403(self) -> None:
        """The pre-scope 403 on a mismatched bare ``user_id`` still holds."""
        parallelism = _fake_parallelism_repo()
        client = _client(agg=_fake_agg_repo(), parallelism=parallelism, user=_VIEWER)
        r = client.get("/api/telemetry/parallelism?user_id=other-user")
        assert r.status_code == 403

    def test_parallelism_admin_org_scope_passes_none(self) -> None:
        parallelism = _fake_parallelism_repo()
        client = _client(agg=_fake_agg_repo(), parallelism=parallelism, user=_ADMIN)
        r = client.get("/api/telemetry/parallelism?scope=org")
        assert r.status_code == 200, r.text
        assert parallelism.list_parallelism.await_args.kwargs["user_id"] is None

    def test_parallelism_admin_user_scope_passes_that_user(self) -> None:
        parallelism = _fake_parallelism_repo()
        client = _client(agg=_fake_agg_repo(), parallelism=parallelism, user=_ADMIN)
        r = client.get("/api/telemetry/parallelism?scope=user&user_id=other-user")
        assert r.status_code == 200, r.text
        assert parallelism.list_parallelism.await_args.kwargs["user_id"] == "other-user"

    def test_transitions_aggregated_default_scope_uses_auth_user(self) -> None:
        parallelism = _fake_parallelism_repo()
        client = _client(agg=_fake_agg_repo(), parallelism=parallelism)
        r = client.get("/api/telemetry/transitions/aggregated")
        assert r.status_code == 200, r.text
        assert parallelism.aggregate_transitions.await_args.kwargs["user_id"] == "user-1"

    def test_transitions_aggregated_non_admin_cross_user_is_403(self) -> None:
        parallelism = _fake_parallelism_repo()
        client = _client(agg=_fake_agg_repo(), parallelism=parallelism, user=_VIEWER)
        r = client.get("/api/telemetry/transitions/aggregated?scope=user&user_id=other-user")
        assert r.status_code == 403
        parallelism.aggregate_transitions.assert_not_awaited()

    def test_transitions_aggregated_admin_org_scope_passes_none(self) -> None:
        parallelism = _fake_parallelism_repo()
        client = _client(agg=_fake_agg_repo(), parallelism=parallelism, user=_ADMIN)
        r = client.get("/api/telemetry/transitions/aggregated?scope=org")
        assert r.status_code == 200, r.text
        assert parallelism.aggregate_transitions.await_args.kwargs["user_id"] is None

    def test_transitions_aggregated_non_admin_org_scope_is_403(self) -> None:
        parallelism = _fake_parallelism_repo()
        client = _client(agg=_fake_agg_repo(), parallelism=parallelism, user=_VIEWER)
        r = client.get("/api/telemetry/transitions/aggregated?scope=org")
        assert r.status_code == 403
        parallelism.aggregate_transitions.assert_not_awaited()


class TestBatchScope:
    def test_forbidden_slot_does_not_collapse_the_batch(self) -> None:
        """One cross-user sub-query 403s; the other slots still return data."""
        agg = _fake_agg_repo(rows=[])
        client = _client(agg=agg, user=_VIEWER)
        body = {
            "queries": [
                {"primitive": "sessions", "params": {}},
                {
                    "primitive": "tools",
                    "params": {"scope": "user", "user_id": "other-user"},
                },
                {"primitive": "failures", "params": {}},
            ]
        }
        r = client.post("/api/telemetry/agg/batch", json=body)
        assert r.status_code == 200, r.text
        items = r.json()["responses"]
        assert items[0]["error"] is None and items[0]["response"] is not None
        assert items[1]["error"]["code"] == "forbidden"
        assert items[1]["response"] is None
        assert items[2]["error"] is None and items[2]["response"] is not None
        # Only the two permitted sub-queries hit the repo.
        assert agg.query.await_count == 2

    def test_admin_org_scope_in_batch_reaches_repo_with_none(self) -> None:
        agg = _fake_agg_repo(rows=[])
        client = _client(agg=agg, user=_ADMIN)
        body = {"queries": [{"primitive": "sessions", "params": {"scope": "org"}}]}
        r = client.post("/api/telemetry/agg/batch", json=body)
        assert r.status_code == 200, r.text
        assert r.json()["responses"][0]["error"] is None
        assert agg.query.await_args.kwargs["user_id"] is None

    def test_invalid_scope_in_batch_is_invalid_params(self) -> None:
        agg = _fake_agg_repo(rows=[])
        client = _client(agg=agg)
        body = {"queries": [{"primitive": "sessions", "params": {"scope": "everyone"}}]}
        r = client.post("/api/telemetry/agg/batch", json=body)
        assert r.status_code == 200
        assert r.json()["responses"][0]["error"]["code"] == "invalid_params"

    def test_parallelism_org_scope_in_batch(self) -> None:
        agg = _fake_agg_repo(rows=[])
        parallelism = _fake_parallelism_repo()
        client = _client(agg=agg, parallelism=parallelism, user=_ADMIN)
        body = {"queries": [{"primitive": "parallelism", "params": {"scope": "org"}}]}
        r = client.post("/api/telemetry/agg/batch", json=body)
        assert r.status_code == 200, r.text
        assert parallelism.list_parallelism.await_args.kwargs["user_id"] is None

    def test_transitions_aggregated_org_scope_in_batch(self) -> None:
        agg = _fake_agg_repo(rows=[])
        parallelism = _fake_parallelism_repo()
        client = _client(agg=agg, parallelism=parallelism, user=_ADMIN)
        body = {"queries": [{"primitive": "transitions_aggregated", "params": {"scope": "org"}}]}
        r = client.post("/api/telemetry/agg/batch", json=body)
        assert r.status_code == 200, r.text
        assert parallelism.aggregate_transitions.await_args.kwargs["user_id"] is None


# ---------------------------------------------------------------------------
# /capabilities — the UI asks instead of guessing
# ---------------------------------------------------------------------------


class TestTelemetryCapabilities:
    """``GET /api/telemetry/capabilities`` — advertises the read scopes.

    Same ``_is_org_admin`` call that *enforces* cross-user reads, reading
    the same authenticated user, so the two can't drift: whatever this
    endpoint promises, ``_resolve_read_scope`` honours.
    """

    _PATH = "/api/telemetry/capabilities"

    def test_admin_row_can_read_org(self) -> None:
        client = _client(agg=_fake_agg_repo(), user=_ADMIN)
        r = client.get(self._PATH)
        assert r.status_code == 200, r.text
        assert r.json() == {
            "user_id": "user-1",
            "is_admin": True,
            "can_read_org": True,
            "default_scope": "self",
        }

    def test_viewer_row_cannot_read_org(self) -> None:
        client = _client(agg=_fake_agg_repo(), user=_VIEWER)
        r = client.get(self._PATH)
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["is_admin"] is False
        assert body["can_read_org"] is False
        assert body["default_scope"] == "self"

    def test_a_stored_admin_row_cannot_undo_an_in_memory_demotion(self) -> None:
        """``/capabilities`` must agree with the gate, including on demotion.

        The user on the request is a viewer — the state
        ``api_auth._drop_admin_on_unverified_email_link`` produces from an
        unsigned ``X-User-Email`` link. A stored ``admin`` row under the
        same id must not make this endpoint promise an org read that
        ``_resolve_read_scope`` will then 403.
        """
        client = _client(
            agg=_fake_agg_repo(),
            user=_VIEWER,
            user_repo=_fake_user_repo(_ADMIN),
        )
        r = client.get(self._PATH)
        assert r.status_code == 200, r.text
        assert r.json()["is_admin"] is False
        assert r.json()["can_read_org"] is False

    def test_deactivated_admin_cannot_read_org(self) -> None:
        """Deactivation revokes the capability, not just the data read."""
        client = _client(agg=_fake_agg_repo(), user=_U(id="user-1", role="admin", is_active=False))
        r = client.get(self._PATH)
        assert r.status_code == 200, r.text
        assert r.json()["is_admin"] is False
        assert r.json()["can_read_org"] is False

    def test_missing_user_state_returns_401(self) -> None:
        client = _client(agg=_fake_agg_repo(), user=None)
        r = client.get(self._PATH)
        assert r.status_code == 401
        assert "per-user identity" in r.json()["detail"].lower()

    def test_200_without_the_agg_repo(self) -> None:
        """No ``TELEMETRY_DATABASE_URL`` must not 503 the capability probe.

        The UI reads this before it knows whether the substrate is
        wired; a 503 would push it back to guessing the scope.
        """
        client = _client(agg=None, user=_ADMIN)
        r = client.get(self._PATH)
        assert r.status_code == 200, r.text
        assert r.json()["can_read_org"] is True


# ---------------------------------------------------------------------------
# Read bounds — scope=org removed the predicate that used to bound these
# ---------------------------------------------------------------------------
#
# Before ``scope``, every one of these reads was bounded by a mandatory
# ``user_id`` predicate: worst case, one employee's history. ``scope=org``
# drops it, so each route needs a bound of its own — a default window, a
# row cap, or both — and the ``/agg/*`` envelope needs to admit when the
# cap bit.


class TestParallelismReadBounds:
    def test_open_window_defaults_to_trailing_30_days(self) -> None:
        """No ``from``/``to`` must not mean "every (user, day) ever"."""
        parallelism = _fake_parallelism_repo()
        client = _client(agg=_fake_agg_repo(), parallelism=parallelism, user=_ADMIN)
        r = client.get("/api/telemetry/parallelism?scope=org")
        assert r.status_code == 200, r.text
        kwargs = parallelism.list_parallelism.await_args.kwargs
        assert kwargs["from_day"] is not None
        assert kwargs["to_day"] is not None
        assert (kwargs["to_day"] - kwargs["from_day"]).days == 30

    def test_open_window_is_bounded_on_the_self_path_too(self) -> None:
        parallelism = _fake_parallelism_repo()
        client = _client(agg=_fake_agg_repo(), parallelism=parallelism)
        r = client.get("/api/telemetry/parallelism")
        assert r.status_code == 200, r.text
        assert parallelism.list_parallelism.await_args.kwargs["from_day"] is not None

    def test_explicit_bounds_pass_through_untouched(self) -> None:
        from datetime import date as _date

        parallelism = _fake_parallelism_repo()
        client = _client(agg=_fake_agg_repo(), parallelism=parallelism)
        r = client.get("/api/telemetry/parallelism?from=2026-01-01&to=2026-02-01")
        assert r.status_code == 200, r.text
        kwargs = parallelism.list_parallelism.await_args.kwargs
        assert kwargs["from_day"] == _date(2026, 1, 1)
        assert kwargs["to_day"] == _date(2026, 2, 1)

    def test_upper_bound_only_backfills_the_missing_floor(self) -> None:
        """``to`` alone would otherwise leave the read unbounded below."""
        from datetime import date as _date

        parallelism = _fake_parallelism_repo()
        client = _client(agg=_fake_agg_repo(), parallelism=parallelism)
        r = client.get("/api/telemetry/parallelism?to=2026-02-01")
        assert r.status_code == 200, r.text
        kwargs = parallelism.list_parallelism.await_args.kwargs
        assert kwargs["from_day"] == _date(2026, 1, 2)
        assert kwargs["to_day"] == _date(2026, 2, 1)

    def test_limit_defaults_to_1000_and_is_forwarded(self) -> None:
        parallelism = _fake_parallelism_repo()
        client = _client(agg=_fake_agg_repo(), parallelism=parallelism)
        r = client.get("/api/telemetry/parallelism")
        assert r.status_code == 200, r.text
        assert parallelism.list_parallelism.await_args.kwargs["limit"] == 1000

    def test_explicit_limit_is_forwarded(self) -> None:
        parallelism = _fake_parallelism_repo()
        client = _client(agg=_fake_agg_repo(), parallelism=parallelism)
        r = client.get("/api/telemetry/parallelism?limit=25")
        assert r.status_code == 200, r.text
        assert parallelism.list_parallelism.await_args.kwargs["limit"] == 25

    def test_out_of_range_limit_is_422(self) -> None:
        client = _client(agg=_fake_agg_repo(), parallelism=_fake_parallelism_repo())
        assert client.get("/api/telemetry/parallelism?limit=0").status_code == 422
        assert client.get("/api/telemetry/parallelism?limit=10001").status_code == 422

    def test_batch_slot_gets_the_same_window_and_cap(self) -> None:
        """The batch layer is not a way around the GET route's bounds."""
        parallelism = _fake_parallelism_repo()
        client = _client(agg=_fake_agg_repo(rows=[]), parallelism=parallelism, user=_ADMIN)
        body = {"queries": [{"primitive": "parallelism", "params": {"scope": "org"}}]}
        r = client.post("/api/telemetry/agg/batch", json=body)
        assert r.status_code == 200, r.text
        kwargs = parallelism.list_parallelism.await_args.kwargs
        assert kwargs["limit"] == 1000
        assert (kwargs["to_day"] - kwargs["from_day"]).days == 30

    def test_batch_slot_rejects_an_out_of_range_limit(self) -> None:
        parallelism = _fake_parallelism_repo()
        client = _client(agg=_fake_agg_repo(rows=[]), parallelism=parallelism)
        body = {"queries": [{"primitive": "parallelism", "params": {"limit": 99999}}]}
        r = client.post("/api/telemetry/agg/batch", json=body)
        assert r.status_code == 200
        assert r.json()["responses"][0]["error"]["code"] == "invalid_params"
        parallelism.list_parallelism.assert_not_awaited()


class TestParallelismTruncationIsReported:
    """A capped parallelism read must say so, exactly like ``/agg/*``.

    ``/parallelism`` shipped the row cap without the flag, so the
    "top parallel days" panel ranked whatever survived the cut and
    presented it as the whole window — the day with the actual highest
    peak could sit in the dropped tail with nothing on screen to say
    it existed.
    """

    @staticmethod
    def _rows() -> list[dict[str, Any]]:
        from datetime import date as _date

        return [
            {
                "user_id": "user-1",
                "day": _date(2026, 5, 29),
                "peak_concurrent_sessions": 3,
                "total_overlap_minutes": 40,
                "longest_overlap_minutes": 20,
                "sessions_with_overlap": 2,
                "sessions_total": 4,
                "computed_at": datetime(2026, 5, 30, tzinfo=UTC),
            }
        ]

    def test_complete_read_reports_false(self) -> None:
        parallelism = _fake_parallelism_repo(parallelism_rows=self._rows())
        client = _client(agg=_fake_agg_repo(), parallelism=parallelism)
        r = client.get("/api/telemetry/parallelism")
        assert r.status_code == 200, r.text
        assert r.json()["truncated"] is False

    def test_capped_read_reports_true(self) -> None:
        parallelism = _fake_parallelism_repo()
        parallelism.list_parallelism.return_value = (self._rows(), True)
        client = _client(agg=_fake_agg_repo(), parallelism=parallelism)
        r = client.get("/api/telemetry/parallelism")
        assert r.status_code == 200, r.text
        assert r.json()["truncated"] is True

    def test_the_batch_slot_carries_the_flag_too(self) -> None:
        """The preset reads parallelism through the batch, not the GET."""
        parallelism = _fake_parallelism_repo()
        parallelism.list_parallelism.return_value = (self._rows(), True)
        client = _client(agg=_fake_agg_repo(rows=[]), parallelism=parallelism)
        body = {"queries": [{"primitive": "parallelism", "params": {}}]}
        r = client.post("/api/telemetry/agg/batch", json=body)
        assert r.status_code == 200, r.text
        assert r.json()["responses"][0]["response"]["truncated"] is True


class TestTransitionsAggregatedReadBounds:
    def test_open_window_defaults_to_trailing_30_days(self) -> None:
        """An org-wide transitions ⋈ events JOIN is always time-boxed."""
        parallelism = _fake_parallelism_repo()
        client = _client(agg=_fake_agg_repo(), parallelism=parallelism, user=_ADMIN)
        r = client.get("/api/telemetry/transitions/aggregated?scope=org")
        assert r.status_code == 200, r.text
        kwargs = parallelism.aggregate_transitions.await_args.kwargs
        assert kwargs["from_ts"] is not None
        assert kwargs["to_ts"] is not None
        assert (kwargs["to_ts"] - kwargs["from_ts"]).days == 30

    def test_explicit_bounds_pass_through_untouched(self) -> None:
        parallelism = _fake_parallelism_repo()
        client = _client(agg=_fake_agg_repo(), parallelism=parallelism)
        r = client.get(
            "/api/telemetry/transitions/aggregated"
            "?from=2026-01-01T00:00:00Z&to=2026-01-02T00:00:00Z"
        )
        assert r.status_code == 200, r.text
        kwargs = parallelism.aggregate_transitions.await_args.kwargs
        assert kwargs["from_ts"] == datetime(2026, 1, 1, tzinfo=UTC)
        assert kwargs["to_ts"] == datetime(2026, 1, 2, tzinfo=UTC)

    def test_inverted_window_is_still_400(self) -> None:
        client = _client(agg=_fake_agg_repo(), parallelism=_fake_parallelism_repo())
        r = client.get(
            "/api/telemetry/transitions/aggregated"
            "?from=2026-01-02T00:00:00Z&to=2026-01-01T00:00:00Z"
        )
        assert r.status_code == 400

    def test_batch_slot_gets_the_same_default_window(self) -> None:
        parallelism = _fake_parallelism_repo()
        client = _client(agg=_fake_agg_repo(rows=[]), parallelism=parallelism, user=_ADMIN)
        body = {"queries": [{"primitive": "transitions_aggregated", "params": {"scope": "org"}}]}
        r = client.post("/api/telemetry/agg/batch", json=body)
        assert r.status_code == 200, r.text
        kwargs = parallelism.aggregate_transitions.await_args.kwargs
        assert (kwargs["to_ts"] - kwargs["from_ts"]).days == 30

    def test_batch_slot_inverted_window_is_invalid_params(self) -> None:
        parallelism = _fake_parallelism_repo()
        client = _client(agg=_fake_agg_repo(rows=[]), parallelism=parallelism)
        body = {
            "queries": [
                {
                    "primitive": "transitions_aggregated",
                    "params": {"from": "2026-01-02T00:00:00Z", "to": "2026-01-01T00:00:00Z"},
                }
            ]
        }
        r = client.post("/api/telemetry/agg/batch", json=body)
        assert r.status_code == 200
        assert r.json()["responses"][0]["error"]["code"] == "invalid_params"


class TestAggTruncationFlag:
    """A short response must not pass for a complete one."""

    def test_truncated_false_by_default(self) -> None:
        client = _client(agg=_fake_agg_repo(rows=[]))
        r = client.get("/api/telemetry/agg/sessions")
        assert r.status_code == 200, r.text
        assert r.json()["truncated"] is False

    def test_truncated_flag_surfaces_on_every_agg_path(self) -> None:
        for path in _AGG_PATHS:
            client = _client(agg=_fake_agg_repo(rows=[], truncated=True))
            r = client.get(path)
            assert r.status_code == 200, f"{path}: {r.text}"
            assert r.json()["truncated"] is True, path

    def test_truncated_flag_survives_the_batch_envelope(self) -> None:
        client = _client(agg=_fake_agg_repo(rows=[], truncated=True))
        body = {"queries": [{"primitive": "sessions", "params": {}}]}
        r = client.post("/api/telemetry/agg/batch", json=body)
        assert r.status_code == 200, r.text
        assert r.json()["responses"][0]["response"]["truncated"] is True


class TestBatchUsesTheSameRoleAuthority:
    """Batching must not widen the gate, or cost extra to enforce it.

    This class used to pin a memo: ``_is_org_admin`` issued one ``users``
    read per sub-query, so a 10-slot batch fired ten identical OLTP
    round-trips and needed priming before the ``asyncio.gather``. The role
    now comes off ``request.state.user``, so there is no lookup left to
    memoise — and, more importantly, no second authority for a sub-query
    to reach a different answer through.
    """

    def test_a_batch_issues_no_role_lookups_at_all(self) -> None:
        user_repo = _fake_user_repo(_ADMIN)
        client = _client(agg=_fake_agg_repo(rows=[]), user=_ADMIN, user_repo=user_repo)
        body = {
            "queries": [{"primitive": "sessions", "params": {"scope": "org"}} for _ in range(10)]
        }
        r = client.post("/api/telemetry/agg/batch", json=body)
        assert r.status_code == 200, r.text
        assert [i["error"] for i in r.json()["responses"]] == [None] * 10
        assert user_repo.get_by_id.await_count == 0

    def test_every_batch_slot_is_forbidden_for_a_demoted_caller(self) -> None:
        """A stored admin row must not let one slot through the batch path.

        The batch dispatcher is a second route into ``_resolve_read_scope``;
        it has to reach the same verdict the GET route does for the
        in-memory-demoted caller, on every slot.
        """
        client = _client(
            agg=_fake_agg_repo(rows=[]),
            user=_VIEWER,
            user_repo=_fake_user_repo(_ADMIN),
        )
        body = {
            "queries": [
                {"primitive": "sessions", "params": {"scope": "org"}},
                {"primitive": "tools", "params": {"scope": "org"}},
                {"primitive": "failures", "params": {"scope": "org"}},
            ]
        }
        r = client.post("/api/telemetry/agg/batch", json=body)
        assert r.status_code == 200, r.text
        assert [i["error"]["code"] for i in r.json()["responses"]] == ["forbidden"] * 3

    def test_a_broken_user_repo_cannot_fail_a_batch(self) -> None:
        """The role decision no longer touches the OLTP pool, so a blip is moot."""
        user_repo = AsyncMock()
        user_repo.get_by_id.side_effect = RuntimeError("db down")
        client = _client(agg=_fake_agg_repo(rows=[]), user=_ADMIN, user_repo=user_repo)
        body = {
            "queries": [
                {"primitive": "sessions", "params": {"scope": "org"}},
                {"primitive": "tools", "params": {"scope": "org"}},
            ]
        }
        r = client.post("/api/telemetry/agg/batch", json=body)
        assert [i["error"] for i in r.json()["responses"]] == [None, None]
