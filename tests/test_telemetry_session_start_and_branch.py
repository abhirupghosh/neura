"""Regressions: epoch-0 session starts and the search branch facet (no database).

Observed in production on 2026-10-11:

* Most Claude sessions read ``started_at = 1970-01-01T00:00:00Z`` and a
  ~56-year ``duration_sec``, and ``GET /sessions/{id}`` answered ``null`` for
  ``turn_count`` / ``tool_call_count`` / ``duration_sec``. Claude writes
  untimestamped bookkeeping lines (``mode``, ``permission-mode``,
  ``atis-latch``, ``bridge-session``, ``file-history-snapshot``,
  ``last-prompt``, ``ai-title``) ahead of the first prompt; the daemon stamps
  a chunk holding only such lines with the unix epoch, and ingest took the
  ``min`` of every ``occurred_at`` as the start.
* ``GET /sessions/search?branch=…`` judged units by their projected
  ``telemetry_session_text.branch`` while each hit is labelled with (and the
  digest / coverage facets use) the session record's ``branch``. The record
  branch is first-write-wins, so the facet takes every branch the session or
  its family root was on (``telemetry_session_branches``) as well.

The database-backed halves live in ``tests/test_telemetry_repo.py``
(``TestPlaceholderStarts``) and ``tests/test_telemetry_session_text_search.py``
(``test_branch_finds_every_branch_the_session_was_on``).
"""

from __future__ import annotations

import re
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from starlette.middleware.base import BaseHTTPMiddleware

from neura.config import get_settings
from neura.db.repositories.telemetry_repo import BatchResult, TelemetryEventRepository
from neura.db.repositories.telemetry_session_text_repo import (
    FamilySearchFilters,
    _coverage_statement,
    _family_search_sql,
)
from neura.server.api_auth import (
    api_auth_dependency,
    rate_limit_dependency,
    read_rate_limit_dependency,
)
from neura.server.api_telemetry import SessionRow, SessionSummaryRow
from neura.telemetry.derivation import FactEvent
from neura.telemetry.timestamps import (
    EPOCH_PLACEHOLDER,
    PLACEHOLDER_FLOOR,
    is_real_time,
    real_time_or_none,
)

EPOCH = datetime(1970, 1, 1, tzinfo=UTC)
T0 = datetime(2026, 10, 7, 22, 38, 58, 138000, tzinfo=UTC)


@pytest.fixture(autouse=True)
def _settings_env(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("GITHUB_WEBHOOK_SECRET", "ci-test-secret")
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


def _client(*, sessions: Any = None, events: Any = None) -> TestClient:
    from neura.server.api_telemetry import telemetry_read_router, telemetry_router

    app = FastAPI()
    app.include_router(telemetry_router)
    app.include_router(telemetry_read_router)
    app.dependency_overrides[api_auth_dependency] = lambda: "test"
    app.dependency_overrides[rate_limit_dependency] = lambda: None
    app.dependency_overrides[read_rate_limit_dependency] = lambda: None

    class UserMiddleware(BaseHTTPMiddleware):
        async def dispatch(self, request, call_next):
            request.state.user = SimpleNamespace(id="user-1", role="viewer", is_active=True)
            return await call_next(request)

    app.add_middleware(UserMiddleware)
    app.state.ctx = SimpleNamespace(
        telemetry_session_repo=sessions,
        telemetry_event_repo=events,
        telemetry_device_repo=None,
        telemetry_session_text_repo=None,
        telemetry_session_digest_repo=None,
        telemetry_agg_repo=None,
        database_view_repo=None,
        user_repo=None,
    )
    return TestClient(app)


# --------------------------------------------------------------- placeholder


class TestPlaceholderHelpers:
    @pytest.mark.parametrize(
        ("at", "real"),
        [
            (None, False),
            (EPOCH, False),
            (PLACEHOLDER_FLOOR, False),
            (datetime(1970, 1, 1), False),  # naive epoch, as some drivers hand it back
            (PLACEHOLDER_FLOOR + timedelta(seconds=1), True),
            (T0, True),
        ],
    )
    def test_is_real_time(self, at: datetime | None, real: bool) -> None:
        assert is_real_time(at) is real
        assert real_time_or_none(at) == (at if real else None)


# ------------------------------------------------------------------- ingest


def _claude_line(
    key: str, line_type: str, at: datetime, *, event_type: str = "raw_event", **extra: Any
) -> dict:
    """One daemon event shaped like a Claude JSONL line the daemon shipped."""
    payload: dict[str, Any] = {"type": line_type, **extra}
    return {
        "external_session_id": "7e7244fc-8e4a-475f-be0d-174faecf055e",
        "tool": "claude",
        "type": event_type,
        "occurred_at": at.isoformat(),
        "idempotency_key": (key + "-" + "0" * 32)[:32],
        "payload": payload,
    }


def _leading_bookkeeping(at: datetime = EPOCH) -> list[dict]:
    """Claude's untimestamped preamble, as the daemon stamps a chunk of only these."""
    return [
        _claude_line("k-mode", "mode", at, mode="normal"),
        _claude_line(
            "k-perm",
            "permission-mode",
            at,
            event_type="permission_mode_change",
            permissionMode="default",
        ),
        _claude_line("k-atis", "atis-latch", at),
        _claude_line("k-bridge", "bridge-session", at),
        _claude_line(
            "k-fhs",
            "file-history-snapshot",
            at,
            # The snapshot's own time is nested, never top-level.
            snapshot={"timestamp": T0.isoformat(), "trackedFileBackups": {}},
            isSnapshotUpdate=False,
        ),
    ]


def _upload(events: list[dict]) -> dict:
    sessions = AsyncMock()
    sessions.upsert.return_value = {
        "id": "internal-1",
        "user_id": "user-1",
        "tool": "claude",
        "external_session_id": events[0]["external_session_id"],
    }
    events_repo = AsyncMock()
    events_repo.insert_batch.return_value = BatchResult(accepted=len(events), deduped=0)
    r = _client(sessions=sessions, events=events_repo).post(
        "/api/telemetry/events", json={"events": events}
    )
    assert r.status_code == 200, r.text
    sessions.upsert.assert_awaited_once()
    return sessions.upsert.await_args.kwargs


class TestIngestStart:
    def test_placeholders_never_become_the_start(self) -> None:
        """The production shape: an epoch preamble, then the first prompt."""
        events = [
            *_leading_bookkeeping(),
            _claude_line(
                "k-user",
                "user",
                T0,
                event_type="user_message",
                uuid="u-1",
                gitBranch="abhirupghosh/issue-861",
                message={"role": "user", "content": "hello"},
            ),
            _claude_line(
                "k-att",
                "attachment",
                T0 - timedelta(milliseconds=5),
                event_type="attachment",
                uuid="a-1",
            ),
            # Mid-session bookkeeping that arrived in a chunk of its own.
            _claude_line("k-last", "last-prompt", EPOCH),
            _claude_line("k-title", "ai-title", EPOCH),
            _claude_line(
                "k-asst",
                "assistant",
                T0 + timedelta(seconds=2),
                event_type="assistant_message",
                uuid="as-1",
                isSidechain=False,
                message={"role": "assistant", "content": [{"type": "text", "text": "hi"}]},
            ),
        ]

        kwargs = _upload(events)

        assert kwargs["started_at"] == T0 - timedelta(milliseconds=5)
        assert kwargs["last_event_at"] == T0 + timedelta(seconds=2)

    def test_a_batch_of_only_placeholders_has_no_start(self) -> None:
        """The daemon's first chunk of a live Claude session: unknown, not 1970."""
        kwargs = _upload(_leading_bookkeeping())

        assert kwargs["started_at"] is None

    def test_a_sidechain_summary_with_a_real_time_counts(self) -> None:
        events = [
            _claude_line("k-sum", "summary", EPOCH, summary="Fix Ship Mode", leafUuid="x"),
            _claude_line(
                "k-side",
                "user",
                T0 + timedelta(minutes=3),
                event_type="user_message",
                uuid="s-1",
                isSidechain=True,
                message={"role": "user", "content": "subagent brief"},
            ),
        ]

        assert _upload(events)["started_at"] == T0 + timedelta(minutes=3)


# ------------------------------------------------------------- API surface


def _row(**over: Any) -> dict:
    row = {
        "id": "3fb0c73b-ede4-4c0e-bb26-9e6e65178b33",
        "user_id": "user-1",
        "device_id": None,
        "hostname": None,
        "tool": "claude",
        "external_session_id": "7e7244fc-8e4a-475f-be0d-174faecf055e",
        "started_at": EPOCH,
        "last_event_at": T0 + timedelta(days=4),
        "cwd": None,
        "repo_owner": None,
        "repo_name": None,
        "branch": "abhirupghosh/issue-861",
        "base_commit": None,
        "created_at": T0,
        "kind": "human_root",
        # Rollup columns as ``get`` now joins them.
        "duration_sec": 1_791_749_299,
        "user_turn_count": 294,
        "tool_calls": 12,
        "hook_block_count": 0,
        "tool_denial_count": 0,
        "interruption_count": 0,
        "stuck_loop_detected": False,
        "child_count": 2,
    }
    row.update(over)
    return row


class TestApiNeverEmitsTheEpoch:
    def test_models_drop_the_placeholder(self) -> None:
        for model in (SessionRow, SessionSummaryRow):
            fields: dict[str, Any] = {
                "id": "s",
                "tool": "claude",
                "external_session_id": "e",
                "started_at": EPOCH,
                "last_event_at": EPOCH,
                "cwd": None,
                "repo_owner": None,
                "repo_name": None,
                "branch": None,
            }
            if model is SessionRow:
                fields.update(user_id="u", device_id=None, base_commit=None, created_at=T0)
            row = model(**fields)
            assert row.started_at is None
            assert row.last_event_at is None
            assert model(**{**fields, "started_at": T0}).started_at == T0

    def test_get_session_reports_null_start_no_bogus_duration_and_its_counts(self) -> None:
        sessions = AsyncMock()
        sessions.get.return_value = _row()
        sessions.list_session_repos.return_value = []

        body = _client(sessions=sessions).get(f"/api/telemetry/sessions/{_row()['id']}").json()

        assert body["started_at"] is None
        assert "1970" not in str(body)
        # A duration measured from the placeholder is not a duration.
        assert body["duration_sec"] is None
        # The rollup the list rows carry reaches the single-session read too.
        assert body["turn_count"] == 294
        assert body["tool_call_count"] == 12
        assert body["child_count"] == 2

    def test_get_session_with_a_real_start_keeps_its_duration(self) -> None:
        sessions = AsyncMock()
        sessions.get.return_value = _row(started_at=T0, duration_sec=3600)
        sessions.list_session_repos.return_value = []

        body = _client(sessions=sessions).get(f"/api/telemetry/sessions/{_row()['id']}").json()

        assert body["started_at"].startswith("2026-10-07T22:38:58")
        assert body["duration_sec"] == 3600
        assert body["turn_count"] == 294

    def test_session_healed_before_its_rollup_reports_no_duration(self) -> None:
        """Between repair pass 1 and pass 2 (or after a failed pass 2, or a
        dedup-only re-send that healed only the session row): the session's
        start is real, the rollup's is still the placeholder."""
        sessions = AsyncMock()
        sessions.get.return_value = _row(
            started_at=T0, last_event_at=T0 + timedelta(hours=2), fact_started_at=EPOCH
        )
        sessions.list_session_repos.return_value = []

        body = _client(sessions=sessions).get(f"/api/telemetry/sessions/{_row()['id']}").json()

        assert body["started_at"].startswith("2026-10-07T22:38:58")
        assert body["duration_sec"] is None
        assert body["turn_count"] == 294

    def test_rollup_with_its_own_real_start_keeps_its_duration(self) -> None:
        sessions = AsyncMock()
        sessions.get.return_value = _row(
            started_at=T0,
            last_event_at=T0 + timedelta(hours=2),
            fact_started_at=T0,
            duration_sec=7200,
        )
        sessions.list_session_repos.return_value = []

        body = _client(sessions=sessions).get(f"/api/telemetry/sessions/{_row()['id']}").json()

        assert body["duration_sec"] == 7200


class TestRollupDuration:
    """``_rollup_duration``: no duration unless it was measured from a real start."""

    @pytest.mark.parametrize(
        ("over", "expected"),
        [
            ({}, 3600),
            # No fact columns joined (an older schema): the session start rules.
            ({"fact_started_at": "absent"}, 3600),
            ({"started_at": EPOCH}, None),
            ({"started_at": None}, None),
            ({"fact_started_at": EPOCH}, None),
            ({"fact_started_at": None}, None),
            ({"duration_sec": None}, None),
            # Longer than the session's own span plus slack: not believed.
            ({"duration_sec": 1_791_749_299}, None),
            ({"duration_sec": 2 * 3600 + 3599}, 2 * 3600 + 3599),
            ({"duration_sec": 2 * 3600 + 3601}, None),
            # No real last event: no span to bound by.
            ({"last_event_at": EPOCH, "duration_sec": 99_999}, 99_999),
        ],
    )
    def test_cases(self, over: dict[str, Any], expected: int | None) -> None:
        from neura.server.api_telemetry import _rollup_duration

        row: dict[str, Any] = {
            "started_at": T0,
            "last_event_at": T0 + timedelta(hours=2),
            "fact_started_at": T0,
            "duration_sec": 3600,
        }
        row.update(over)
        if row["fact_started_at"] == "absent":
            del row["fact_started_at"]
        assert _rollup_duration(row) == expected


# --------------------------------------------------------- fact_sessions rollup


class _RecordingCursor:
    def __init__(self) -> None:
        self.calls: list[tuple[str, tuple]] = []

    async def execute(self, sql: str, args: tuple = ()) -> None:
        self.calls.append((sql, args))

    async def fetchall(self) -> list[dict]:
        return []

    def upsert_args(self) -> tuple:
        (args,) = [a for s, a in self.calls if "INSERT INTO telemetry_fact_sessions" in s]
        return args


def _fact(at: datetime, event_type: str = "user_message") -> FactEvent:
    return FactEvent(
        session_id="s1",
        user_id="u1",
        occurred_at=at,
        event_type=event_type,
        provider="claude",
        source_event_id="e1",
    )


class TestFactSessionStart:
    async def _started(self, *, session_started: datetime | None, facts: list[FactEvent]) -> Any:
        cur = _RecordingCursor()
        repo = TelemetryEventRepository(None)  # type: ignore[arg-type]
        await repo._update_session_shape(
            cur,
            session_id="s1",
            user_id="u1",
            provider="claude",
            repo_name=None,
            branch=None,
            started_at=session_started,
            derived_facts=facts,
        )
        args = cur.upsert_args()
        # (session_id, user_id, repo_name, branch, provider, started_at, ...)
        return args[5]

    async def test_placeholder_session_start_falls_back_to_the_earliest_real_fact(self) -> None:
        facts = [_fact(EPOCH, "permission_mode_change"), _fact(T0), _fact(T0 + timedelta(1))]
        assert await self._started(session_started=EPOCH, facts=facts) == T0

    async def test_only_placeholders_store_the_placeholder_not_a_real_looking_time(self) -> None:
        facts = [_fact(EPOCH, "permission_mode_change")]
        assert await self._started(session_started=None, facts=facts) == EPOCH_PLACEHOLDER

    async def test_real_session_start_wins(self) -> None:
        facts = [_fact(T0 + timedelta(minutes=5))]
        assert await self._started(session_started=T0, facts=facts) == T0

    def test_upsert_heals_a_placeholder_start_and_measures_no_duration_from_one(self) -> None:
        import inspect

        src = inspect.getsource(TelemetryEventRepository._upsert_fact_session)
        assert "started_at = {new_started}" in src
        assert "WHEN {new_started} <= {PLACEHOLDER_FLOOR_SQL}" in src


# ------------------------------------------------------------- branch facet


def _placeholders(sql: str) -> int:
    return len(re.findall(r"(?<!%)%s", sql))


class TestBranchFacetSql:
    """Every branch the session or its root was on: semi-joined arms, unioned."""

    _CTE = (
        "branch_sessions AS MATERIALIZED (\n"
        "  SELECT bs.id FROM telemetry_sessions bs WHERE bs.branch = %s\n"
        "  UNION\n"
        "  SELECT sb.session_id FROM telemetry_session_branches sb WHERE sb.branch = %s\n"
        ")"
    )

    def test_units_match_own_copy_or_any_branch_of_session_or_root(self) -> None:
        f = FamilySearchFilters(branch="abhirupghosh/issue-861", user_id="user-1")
        sql, args = _family_search_sql("telemetry_session_text", "ship mode", f, (0, 30, 3))

        assert self._CTE in sql
        # Three capped scans, each with the caller's facets, deduplicated.
        assert sql.count("WHERE t.tsv @@ p.tsq AND t.user_id = %s AND ") == 3
        assert "AND t.user_id = %s AND t.branch = %s\n    LIMIT %s)" in sql
        assert "AND t.session_id IN (SELECT id FROM branch_sessions)\n    LIMIT %s)" in sql
        assert (
            "AND t.family_root_session_id IN (SELECT id FROM branch_sessions)\n    LIMIT %s)" in sql
        )
        assert "\n    UNION\n" in sql
        # The digest side: the root's copy, record or seen branches.
        assert "(d.branch = %s OR EXISTS (SELECT 1 FROM telemetry_sessions bs " in sql
        assert "WHERE sb.session_id = d.family_root_session_id AND sb.branch = %s))" in sql
        assert _placeholders(sql) == len(args)
        # The set (2), the own-copy arm (1), the digest side (3).
        assert args.count("abhirupghosh/issue-861") == 6
        # Each arm and the union are capped at the same candidate cap.
        assert args.count(50_001) == 5

    def test_no_subquery_under_or(self) -> None:
        """``IN (SELECT ...)`` under OR cannot be a semi-join; a correlated
        probe per unit costs index reads per GIN match."""
        f = FamilySearchFilters(branch="main")
        sql, _ = _family_search_sql("telemetry_session_text", "ship mode", f, (0, 30, 3))
        _key, coverage, _ = _coverage_statement(f)
        for text in (sql, coverage):
            assert not re.search(r"OR [\w.]+ IN \(SELECT (id FROM branch_sessions|bs\.id)", text)
            assert "bs.id IN (" not in text and "sb.session_id IN (" not in text

    def test_unfiltered_search_is_one_capped_scan(self) -> None:
        sql, args = _family_search_sql(
            "telemetry_session_text", "ship mode", FamilySearchFilters(), (0, 30, 3)
        )
        assert "branch_sessions" not in sql and "UNION\n" not in sql
        assert "bs.branch" not in sql and "d.branch" not in sql and "sb.branch" not in sql
        assert sql.count("LIMIT %s") >= 1 and args.count(50_001) == 2  # units, digests
        assert _placeholders(sql) == len(args)

    def test_coverage_uses_the_same_sessions(self) -> None:
        _key, sql, args = _coverage_statement(FamilySearchFilters(branch="main"))
        assert self._CTE in sql
        assert "LEFT JOIN branch_sessions bf_own ON bf_own.id = s.id" in sql
        assert "LEFT JOIN branch_sessions bf_root ON bf_root.id = st.family_root_session_id" in sql
        assert (
            "(bf_own.id IS NOT NULL OR bf_root.id IS NOT NULL\n   OR (st.rule_version = %s" in sql
        )
        # The ranking's own-copy arm, probed only for a pending projected session.
        assert "WHERE tx.session_id = s.id AND tx.branch = %s)))" in sql
        assert _placeholders(sql) == len(args)
        # The set (2) and the own-copy arm (1).
        assert args.count("main") == 3

    def test_coverage_with_repo_and_branch_keeps_both_predicates(self) -> None:
        """Regression: the repo facet reused the branch clause's variables, so
        with both set the WHERE held the repo predicate twice and no branch."""
        f = FamilySearchFilters(repo_name="neura", branch="fix/x", user_id="u-1")
        _key, sql, args = _coverage_statement(f)
        where = sql.split("\nWHERE ", 1)[1]
        assert where.count("telemetry_session_repos") == 1
        assert where.count("bf_own.id IS NOT NULL OR bf_root.id IS NOT NULL") == 1
        assert "tx.branch = %s" in where
        assert _placeholders(sql) == len(args)
        assert args.count("fix/x") == 3
        # Each %s gets its own value, in order: the branch arm's are the branch's.
        params = [m.start() for m in re.finditer(r"%s", sql)]
        by_position = dict(zip(params, args, strict=True))
        assert by_position[sql.index("tx.branch = %s") + len("tx.branch = ")] == "fix/x"
        assert by_position[sql.index("s.user_id = %s") + len("s.user_id = ")] == "u-1"

    def test_coverage_without_a_branch_has_no_set(self) -> None:
        _key, sql, args = _coverage_statement(FamilySearchFilters())
        assert "branch_sessions" not in sql
        assert _placeholders(sql) == len(args)


class TestFactSessionHeal:
    """A batch that derives no facts still carries a healed start onto the rollup."""

    async def test_real_start_updates_only_a_placeholder_rollup(self) -> None:
        cur = _RecordingCursor()
        repo = TelemetryEventRepository(None)  # type: ignore[arg-type]
        await repo._heal_fact_session_start(cur, session_id="s1", started_at=T0)
        (sql, args) = [c for c in cur.calls if "UPDATE telemetry_fact_sessions" in c[0]][0]
        assert "WHERE session_id = %s AND started_at <= timestamptz '1970-01-02" in sql
        assert "WHEN ended_at > timestamptz '1970-01-02" in sql
        assert args == (T0, T0, "s1")
        assert [c[0] for c in cur.calls if "SAVEPOINT" in c[0]] == [
            "SAVEPOINT telemetry_fact_session_heal",
            "RELEASE SAVEPOINT telemetry_fact_session_heal",
        ]

    @pytest.mark.parametrize("start", [None, EPOCH])
    async def test_no_real_start_writes_nothing(self, start: datetime | None) -> None:
        cur = _RecordingCursor()
        repo = TelemetryEventRepository(None)  # type: ignore[arg-type]
        await repo._heal_fact_session_start(cur, session_id="s1", started_at=start)
        assert cur.calls == []


# ----------------------------------------------------------- the repair job


class _FakeRepairConn:
    """Answers the rollup pass's batches from a script; records batch sizes."""

    def __init__(self, script: list[Any]) -> None:
        self.script = list(script)
        self.calls: list[tuple[str, int]] = []

    @asynccontextmanager
    async def _tx(self) -> AsyncIterator[None]:
        yield

    def transaction(self) -> Any:
        return self._tx()

    async def execute(self, sql: str, *args: Any) -> str:
        return "SET"

    async def fetchrow(self, sql: str, cursor: str, size: int) -> Any:
        self.calls.append((cursor, size))
        step = self.script.pop(0)
        if isinstance(step, BaseException):
            raise step
        return step


def _batch(last_id: str, scanned: int, updated: int = 0) -> dict[str, Any]:
    return {
        "last_id": last_id,
        "scanned": scanned,
        "updated": updated,
        "real_starts": updated,
        "min_start": T0 if updated else None,
        "max_start": T0 + timedelta(hours=1) if updated else None,
    }


class TestRepairBatches:
    async def test_a_timeout_halves_the_batch_and_retries_from_the_same_cursor(self) -> None:
        import asyncpg

        from neura.telemetry.session_start_repair import repair_fact_session_starts

        conn = _FakeRepairConn(
            [
                asyncpg.exceptions.QueryCanceledError("canceling statement due to timeout"),
                asyncpg.exceptions.LockNotAvailableError("lock timeout"),
                _batch("id-1", 1, 1),
                _batch("id-2", 1, 1),
                {"last_id": None, "scanned": 0},
            ]
        )

        result = await repair_fact_session_starts(conn, batch_size=4, start_after=None)

        first = "00000000-0000-0000-0000-000000000000"
        assert conn.calls == [(first, 4), (first, 2), (first, 1), ("id-1", 1), ("id-2", 1)]
        assert (result.updated, result.batch_size, result.cursor) == (2, 1, "id-2")
        assert (result.min_start, result.max_start) == (T0, T0 + timedelta(hours=1))

    async def test_repeated_timeouts_at_one_stop_with_the_cursor(self) -> None:
        import asyncpg

        from neura.telemetry.session_start_repair import (
            RepairInterruptedError,
            repair_fact_session_starts,
        )

        timeout = asyncpg.exceptions.QueryCanceledError("canceling statement due to timeout")
        conn = _FakeRepairConn([_batch("id-1", 1, 1), timeout, timeout, timeout])

        with pytest.raises(RepairInterruptedError) as stopped:
            await repair_fact_session_starts(conn, batch_size=1, start_after="id-0")

        assert (stopped.value.pass_name, stopped.value.cursor) == ("facts", "id-1")
        assert stopped.value.partial.updated == 1

    async def test_a_lost_connection_stops_with_the_cursor(self) -> None:
        import asyncpg

        from neura.telemetry.session_start_repair import (
            RepairInterruptedError,
            repair_fact_session_starts,
        )

        conn = _FakeRepairConn(
            [
                _batch("id-1", 2, 2),
                asyncpg.exceptions.ConnectionDoesNotExistError("connection was closed"),
            ]
        )

        with pytest.raises(RepairInterruptedError) as stopped:
            await repair_fact_session_starts(conn, batch_size=2)

        assert stopped.value.cursor == "id-1"
        assert isinstance(stopped.value.cause, asyncpg.exceptions.ConnectionDoesNotExistError)

    def test_pass_2_skips_settled_rollups(self) -> None:
        from neura.telemetry.session_start_repair import FACT_SESSIONS_BATCH_SQL

        assert "f.duration_sec IS NOT NULL OR COALESCE(s.started_at >" in FACT_SESSIONS_BATCH_SQL

    def test_preimage_prefix_is_dated_and_identifiers_are_checked(self) -> None:
        from datetime import date

        from neura.telemetry.session_start_repair import _preimage_sql, preimage_prefix

        assert preimage_prefix(date(2026, 10, 11)) == "telemetry_start_repair_preimage_20261011"
        assert all("ON CONFLICT" in q for q in _preimage_sql("p_x") if q.startswith("INSERT"))
        with pytest.raises(ValueError):
            _preimage_sql("x; DROP TABLE telemetry_sessions")


def _repair_script() -> Any:
    import importlib.util
    from pathlib import Path

    path = Path(__file__).resolve().parents[1] / "scripts" / "repair_session_start_times.py"
    spec = importlib.util.spec_from_file_location("repair_session_start_times", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class TestRepairScript:
    def test_dry_run_is_the_default_and_apply_is_explicit(self) -> None:
        script = _repair_script()
        assert script._parse_args([]).apply is False
        assert script._parse_args(["--apply"]).apply is True
        assert script._parse_args(["--yes"]).apply is True
        with pytest.raises(SystemExit):
            script._parse_args(["--apply", "--dry-run"])
        with pytest.raises(SystemExit):
            script._parse_args(["--start-after", "not-a-uuid"])

    def test_dry_run_prints_the_target_and_writes_nothing(
        self, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> None:
        script = _repair_script()
        conn = AsyncMock()
        conn.fetchrow.return_value = {
            "sessions": 3,
            "fact_sessions": 2,
            "fact_sessions_settled": 1,
        }
        monkeypatch.setenv(
            "TELEMETRY_DATABASE_URL", "postgresql://u:p@db.internal:5432/neura_telemetry"
        )
        conn.fetch.return_value = []  # no pre-image yet
        monkeypatch.setattr(script.asyncpg, "connect", AsyncMock(return_value=conn))
        capture = AsyncMock()
        monkeypatch.setattr(script, "capture_preimage", capture)

        assert script.main([]) == 0

        out = capsys.readouterr().out
        assert "target: host=db.internal db=neura_telemetry mode=DRY RUN" in out
        assert "to repair: sessions=3 fact_sessions=2" in out
        assert "pre-image: telemetry_start_repair_preimage_" in out and "(new)" in out
        capture.assert_not_awaited()
        conn.execute.assert_not_awaited()

    def test_a_stopped_pass_prints_how_to_resume(self) -> None:
        import asyncpg

        from neura.telemetry.session_start_repair import PassResult, RepairInterruptedError

        script = _repair_script()
        cause = asyncpg.exceptions.ConnectionDoesNotExistError("closed")
        both = script._parse_args(["--apply"])
        stopped_1 = RepairInterruptedError("sessions", "id-9", PassResult(), cause)
        assert script._resume_hint(stopped_1, both).endswith("--pass both --start-after id-9")
        stopped_2 = RepairInterruptedError("facts", "id-7", PassResult(), cause)
        assert script._resume_hint(stopped_2, both).endswith("--pass facts --start-after id-7")

    def test_refresh_only_mode_needs_both_days_and_the_flag(self) -> None:
        from datetime import date

        script = _repair_script()
        args = script._parse_args(
            ["--apply", "--refresh-parallelism", "--since", "2026-05-01", "--until", "2026-10-11"]
        )
        assert (args.since, args.until) == (date(2026, 5, 1), date(2026, 10, 11))
        for bad in (
            ["--refresh-parallelism", "--since", "2026-05-01"],
            ["--since", "2026-05-01", "--until", "2026-10-11"],
            ["--refresh-parallelism", "--since", "2026-10-12", "--until", "2026-10-11"],
            [
                "--refresh-parallelism",
                "--since",
                "2026-05-01",
                "--until",
                "2026-10-11",
                "--pass",
                "facts",
            ],
            ["--refresh-parallelism", "--since", "not-a-day", "--until", "2026-10-11"],
            ["--preimage-prefix", "x; DROP TABLE t"],
        ):
            with pytest.raises(SystemExit):
                script._parse_args(bad)

    def test_the_manual_backfill_command_covers_the_last_day(self) -> None:
        """``backfill_fact_parallelism.py --until`` is exclusive."""
        from datetime import date

        script = _repair_script()
        args = script._parse_args(["--apply"])
        hints = "\n".join(script._refresh_hints(date(2026, 5, 1), date(2026, 10, 11), args))
        assert "backfill_fact_parallelism.py --since 2026-05-01 --until 2026-10-12" in hints
        assert (
            "repair_session_start_times.py --apply --refresh-parallelism "
            "--since 2026-05-01 --until 2026-10-11" in hints
        )

    def _apply_env(self, monkeypatch: pytest.MonkeyPatch, script: Any) -> dict[str, AsyncMock]:
        from neura.telemetry.session_start_repair import RepairResult

        monkeypatch.setenv(
            "TELEMETRY_DATABASE_URL", "postgresql://u:p@db.internal:5432/neura_telemetry"
        )
        monkeypatch.setattr(script.asyncpg, "connect", AsyncMock(return_value=AsyncMock()))
        mocks = {
            "count_placeholder_starts": AsyncMock(
                return_value={"sessions": 0, "fact_sessions": 0, "fact_sessions_settled": 0}
            ),
            "resolve_preimage_prefix": AsyncMock(return_value=("pre_x", True)),
            "capture_preimage": AsyncMock(
                return_value=SimpleNamespace(
                    prefix="pre_x", sessions_added=0, fact_sessions_added=0
                )
            ),
            "repair": AsyncMock(return_value=RepairResult()),
            "repaired_range": AsyncMock(
                return_value=(
                    datetime(2026, 5, 1, 9, tzinfo=UTC),
                    datetime(2026, 10, 11, 23, tzinfo=UTC),
                )
            ),
            "refresh_parallelism": AsyncMock(return_value={"deleted": 4, "upserted": 9}),
        }
        for name, mock in mocks.items():
            monkeypatch.setattr(script, name, mock)
        return mocks

    def test_a_rerun_with_nothing_left_still_refreshes_the_repaired_range(
        self, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> None:
        """The range comes from the pre-image, not from what this run repaired."""
        from datetime import date

        script = _repair_script()
        mocks = self._apply_env(monkeypatch, script)

        assert script.main(["--apply", "--refresh-parallelism"]) == 0

        mocks["refresh_parallelism"].assert_awaited_once()
        assert mocks["refresh_parallelism"].await_args.args[1:] == (
            date(2026, 5, 1),
            date(2026, 10, 11),
        )
        out = capsys.readouterr().out
        # The range and the commands are printed before the refresh runs.
        assert out.index("--until 2026-10-12") < out.index("parallelism: recomputed 9")

    def test_a_stopped_refresh_prints_how_to_finish_it(
        self, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> None:
        import asyncpg

        script = _repair_script()
        mocks = self._apply_env(monkeypatch, script)
        mocks["refresh_parallelism"].side_effect = asyncpg.exceptions.QueryCanceledError("t/o")

        assert script.main(["--apply", "--refresh-parallelism"]) == script.EXIT_FAILED

        captured = capsys.readouterr()
        assert "--apply --refresh-parallelism --since 2026-05-01 --until 2026-10-11" in captured.out
        assert "parallelism refresh stopped: QueryCanceledError" in captured.err

    def test_refresh_only_mode_runs_no_pass(
        self, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> None:
        from datetime import date

        script = _repair_script()
        mocks = self._apply_env(monkeypatch, script)

        argv = [
            "--apply",
            "--refresh-parallelism",
            "--since",
            "2026-06-01",
            "--until",
            "2026-06-02",
        ]
        assert script.main(argv) == 0

        for name in ("count_placeholder_starts", "capture_preimage", "repair"):
            mocks[name].assert_not_awaited()
        assert mocks["refresh_parallelism"].await_args.args[1:] == (
            date(2026, 6, 1),
            date(2026, 6, 2),
        )

    def test_the_resume_hint_keeps_the_prefix_and_the_refresh(self) -> None:
        import asyncpg

        from neura.telemetry.session_start_repair import PassResult, RepairInterruptedError

        script = _repair_script()
        args = script._parse_args(["--apply", "--refresh-parallelism", "--preimage-prefix", "p_x"])
        cause = asyncpg.exceptions.ConnectionDoesNotExistError("closed")
        hint = script._resume_hint(
            RepairInterruptedError("facts", "id-7", PassResult(), cause), args
        )
        assert hint.endswith("--start-after id-7 --preimage-prefix p_x --refresh-parallelism")
