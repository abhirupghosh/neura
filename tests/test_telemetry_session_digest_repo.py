"""Read-time re-redaction of stored digests (``telemetry_session_digest_repo.scrub_row``).

A row stored under an older ``REDACTION_VERSION`` is served from GET /digest,
session-list titles and the MCP tool before the hourly re-scrub reaches it, so
the read path must redact it again; a current row is only decoded.
"""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any

import pytest

from neura.db.repositories import telemetry_session_digest_repo as digest_repo
from neura.db.repositories.telemetry_session_digest_repo import (
    TelemetrySessionDigestRepository,
    UnservableDigestError,
    scrub_row,
)
from neura.telemetry.redaction import REDACTION_VERSION
from neura.telemetry.session_digest import scrub_stored_digest
from neura.telemetry.session_digest_rules import EXCLUDED_CLASSES, MAX_ATTEMPTS, STATE_LAST_RUN
from neura.telemetry.session_text_derivation import MAX_ATTEMPTS as L1_MAX_ATTEMPTS

GHP = "ghp_" + "aB3dE5fG7hI9jK1lM3nO5pQ7rS9tU1vW3xY5"


def stored(version: str) -> dict[str, object]:
    return {
        "family_root_session_id": "root",
        "redaction_version": version,
        "title": f"Rotate {GHP}",
        "goal": f"Stop leaking {GHP}",
        "outcome": "shipped",
        "summary_md": f"# Rotate\n\nThe key {GHP} leaked.",
        "decisions": json.dumps(
            [{"what": "rotate", "why": f"because {GHP} leaked", "alternatives_rejected": [GHP]}]
        ),
        "dead_ends": json.dumps([{"tried": GHP, "why_failed": "x"}]),
        "gotchas": json.dumps([{"symptom": "s", "cause": GHP, "fix": "f"}]),
        "follow_ups": json.dumps([f"revoke {GHP}"]),
        "artifacts": json.dumps(
            {"files_touched": [f"/tmp/{GHP}/a.py", "src/neura/x.py"], "prs": [], "commits": []}
        ),
    }


def test_a_stale_row_is_redacted_everywhere_and_decoded() -> None:
    out = scrub_row(stored("0"))
    assert GHP not in json.dumps(out, ensure_ascii=False)
    assert isinstance(out["decisions"], list) and out["decisions"][0]["what"] == "rotate"
    assert "[REDACTED:" in out["decisions"][0]["why"]
    assert isinstance(out["follow_ups"], list) and "[REDACTED:" in out["follow_ups"][0]
    # Artifacts are structural: the shaped secret goes, plain paths stay.
    files = out["artifacts"]["files_touched"]
    assert GHP not in files[0] and files[1] == "src/neura/x.py"
    assert out["outcome"] == "shipped" and out["family_root_session_id"] == "root"


def test_a_current_row_is_decoded_but_not_rewritten() -> None:
    row = stored(REDACTION_VERSION)
    out = scrub_row(row)
    # Stored rows are already redacted under the current rules: served as stored.
    assert out["title"] == row["title"]
    assert out["decisions"] == json.loads(row["decisions"])  # type: ignore[arg-type]
    assert out["artifacts"]["files_touched"][0] == f"/tmp/{GHP}/a.py"


def test_a_partial_row_only_touches_its_columns() -> None:
    out = scrub_row({"id": "root", "title": f"Rotate {GHP}", "outcome": "partial"})
    assert set(out) == {"id", "title", "outcome"}
    assert GHP not in out["title"]


def test_read_path_and_rescrub_share_one_definition() -> None:
    row = stored("0")
    scrubbed, hits = scrub_stored_digest(row)
    assert scrub_row(row) == scrubbed
    assert hits == 9  # eight text fields plus one structural artifact path


# ---------------------------------------------------------------- missing_reason


class UndefinedTableError(Exception):
    """Stands in for asyncpg's ``UndefinedTableError`` (matched by name)."""


class _ReasonRepo(TelemetrySessionDigestRepository):
    """``missing_reason`` over a canned flag row (or a raised error), no database."""

    def __init__(self, row: dict[str, object] | None = None, error: Exception | None = None):
        self.row = row
        self.error = error
        self.calls: list[tuple[str, tuple]] = []

    async def _execute(self, query, args=()):  # type: ignore[override]
        self.calls.append((query, args))
        if self.error is not None:
            raise self.error
        return [] if self.row is None else [self.row]


def flags(**kw: bool) -> dict[str, object]:
    base = {
        "projected": True,
        "excluded": False,
        "has_human": True,
        "job_ran": True,
        "gave_up": False,
        "member_blocked": False,
    }
    return {**base, **kw}


@pytest.mark.parametrize(
    ("row", "generation_enabled", "reason"),
    [
        # Headless / subagent root: never, whatever the switch says.
        (flags(excluded=True), True, "not_digestible"),
        (flags(excluded=True, job_ran=False), False, "not_digestible"),
        # Projected, but no human prompt anywhere in the family.
        (flags(has_human=False), True, "not_digestible"),
        # Not projected yet: no human unit is not evidence of anything.
        (flags(projected=False, has_human=False), True, "pending"),
        # Generation off here and nothing has ever written a digest.
        (flags(job_ran=False), False, "disabled"),
        # Generation off in this process, but the worker has run: pending.
        (flags(job_ran=True), False, "pending"),
        # Generation on: pending even before the first run.
        (flags(job_ran=False), True, "pending"),
        # The job gave up on the family (MAX_ATTEMPTS, no activity since).
        (flags(gave_up=True), True, "failed"),
        (flags(gave_up=True), False, "failed"),
        # A member's projection failed past the L1 cap: never digested.
        (flags(member_blocked=True), True, "failed"),
        # Never digestible wins over failed; disabled wins when nothing ever ran.
        (flags(excluded=True, gave_up=True), True, "not_digestible"),
        (flags(job_ran=False, member_blocked=True), False, "disabled"),
        # No row at all (should not happen): the safe default for the switch.
        (None, True, "pending"),
        (None, False, "disabled"),
    ],
)
async def test_missing_reason_maps_the_flags(
    row: dict[str, object] | None, generation_enabled: bool, reason: str
) -> None:
    repo = _ReasonRepo(row)
    assert await repo.missing_reason("s1", generation_enabled=generation_enabled) == reason
    ((_, args),) = repo.calls
    assert args[0] == args[1] == "s1"
    assert args[2] == args[3] == list(EXCLUDED_CLASSES)
    assert args[4] == MAX_ATTEMPTS and args[5] == L1_MAX_ATTEMPTS
    assert args[6] == STATE_LAST_RUN


@pytest.mark.parametrize("error", [RuntimeError("boom"), UndefinedTableError("no relation")])
@pytest.mark.parametrize(("generation_enabled", "reason"), [(True, "pending"), (False, "disabled")])
async def test_missing_reason_falls_back_on_any_error(
    error: Exception, generation_enabled: bool, reason: str
) -> None:
    repo = _ReasonRepo(error=error)
    assert await repo.missing_reason("s1", generation_enabled=generation_enabled) == reason


def test_the_missing_reason_query_binds_one_value_per_placeholder() -> None:
    from neura.db.repositories.telemetry_session_digest_repo import _MISSING_REASON_SQL

    assert _MISSING_REASON_SQL.count("%s") == 7
    # The job's give-up rule: the attempt cap, unless there was activity since.
    assert "ds.attempts >= %s" in _MISSING_REASON_SQL
    assert "> ds.last_attempt_at" in _MISSING_REASON_SQL
    assert "fs.last_error IS NOT NULL AND fs.attempts >= %s" in _MISSING_REASON_SQL


# ---------------------------------------------------------------- get_for_session / titles_for


class _RowsRepo(TelemetrySessionDigestRepository):
    """``_execute`` returns canned rows (or raises), no database."""

    def __init__(self, rows: list[dict[str, object]] | None = None, error: Exception | None = None):
        self.rows = rows or []
        self.error = error
        self.calls: list[tuple[str, tuple]] = []

    async def _execute(self, query, args=()):  # type: ignore[override]
        self.calls.append((query, args))
        if self.error is not None:
            raise self.error
        return self.rows


async def test_get_for_session_is_none_before_025_is_applied() -> None:
    repo = _RowsRepo(error=UndefinedTableError('relation "telemetry_session_digests" missing'))
    assert await repo.get_for_session("s1") is None


async def test_get_for_session_raises_any_other_error() -> None:
    repo = _RowsRepo(error=RuntimeError("connection reset"))
    with pytest.raises(RuntimeError):
        await repo.get_for_session("s1")


async def test_get_for_session_is_none_without_a_row() -> None:
    repo = _RowsRepo([])
    assert await repo.get_for_session("s1") is None
    ((_, args),) = repo.calls
    assert args == ("s1", "s1")


async def test_get_for_session_re_redacts_a_stale_row() -> None:
    repo = _RowsRepo([stored("0")])
    row = await repo.get_for_session("s1")
    assert row is not None
    assert GHP not in json.dumps(row, ensure_ascii=False)
    assert isinstance(row["decisions"], list)


@pytest.mark.parametrize("ids", [[], [None], [""], [None, ""]])
async def test_titles_for_issues_no_query_without_ids(ids: list) -> None:
    repo = _RowsRepo(error=AssertionError("must not query"))
    assert await repo.titles_for(ids) == {}
    assert repo.calls == []


@pytest.mark.parametrize("error", [RuntimeError("boom"), UndefinedTableError("no relation")])
async def test_titles_for_never_raises(error: Exception) -> None:
    repo = _RowsRepo(error=error)
    assert await repo.titles_for(["s1"]) == {}


async def test_titles_for_scrubs_a_stale_title_and_dedupes_ids() -> None:
    repo = _RowsRepo(
        [
            {"id": "s1", "title": f"Rotate {GHP}", "outcome": "shipped", "redaction_version": "0"},
            {
                "id": "s2",
                "title": "Fix the head",
                "outcome": "partial",
                "redaction_version": REDACTION_VERSION,
            },
        ]
    )
    out = await repo.titles_for(["s2", "s1", "s1", None])
    assert set(out) == {"s1", "s2"}
    assert GHP not in out["s1"]["title"] and "[REDACTED:" in out["s1"]["title"]
    assert out["s2"] == {"title": "Fix the head", "outcome": "partial"}
    ((_, args),) = repo.calls
    assert args == (["s1", "s2"],)


# ---------------------------------------------------------------- export_page
#
# The feed's correctness is the Python merge of two keyset reads: each table
# read with ``limit + 1``, merged on ``(changed_at, root)``, cut to ``limit``,
# ``has_more`` from the merged length. A fake connection answers both reads
# the way Postgres would (horizon, keyset, order, LIMIT), so a page boundary
# that drops or repeats an item fails here, with no database.

_H0 = datetime(2026, 10, 4, 9, 0, tzinfo=UTC)


def _at(minutes: int) -> datetime:
    return _H0 + timedelta(minutes=minutes)


def _root(n: int) -> str:
    return f"00000000-0000-4000-8000-{n:012d}"


class _Tx:
    async def start(self) -> None:
        pass

    async def commit(self) -> None:
        pass

    async def rollback(self) -> None:
        pass


class _ExportConn:
    """Answers ``export_page``'s statements like Postgres over two canned tables."""

    def __init__(
        self, horizon: datetime, digests: list[dict[str, Any]], tombstones: list[dict[str, Any]]
    ) -> None:
        self.horizon = horizon
        self.tables = {"digests": digests, "tombstones": tombstones}
        self.executed: list[str] = []
        self.reads: list[tuple[str, str, tuple[Any, ...]]] = []
        #: The horizon statement and its bound args, as executed.
        self.horizon_reads: list[tuple[str, tuple[Any, ...]]] = []

    def transaction(self) -> _Tx:
        return _Tx()

    async def execute(self, query: str, *args: Any) -> str:
        self.executed.append(query)
        return "SET"

    async def fetch(self, query: str, *args: Any) -> list[dict[str, Any]]:
        if "clock_timestamp()" in query:
            # Canned: the caller's settle window is checked from the bound args.
            self.horizon_reads.append((query, args))
            return [{"horizon": self.horizon}]
        if "FROM telemetry_session_digests d " in query:
            table, stamp = "digests", "changed_at"
            # Only answer SQL whose horizon predicate matches what is applied below.
            assert "WHERE d.changed_at <= $1" in query, query
        else:
            assert "FROM telemetry_session_digest_tombstones t " in query
            table, stamp = "tombstones", "deleted_at"
            assert "WHERE t.deleted_at <= $1" in query, query
        self.reads.append((table, query, args))
        horizon, *keyset, limit = args
        rows = [r for r in self.tables[table] if r[stamp] <= horizon]
        if keyset:
            after = (keyset[0], keyset[1])
            rows = [r for r in rows if (r[stamp], r["family_root_session_id"]) > after]
        rows.sort(key=lambda r: (r[stamp], r["family_root_session_id"]))
        out = []
        for r in rows[:limit]:
            row = dict(r)
            if table == "tombstones":
                row["changed_at"] = row.pop("deleted_at")
            out.append(row)
        return out


class _ExportPool:
    def __init__(self, conn: _ExportConn) -> None:
        self.conn = conn

    @asynccontextmanager
    async def acquire(self) -> AsyncIterator[_ExportConn]:
        yield self.conn


def _export_repo(conn: _ExportConn) -> TelemetrySessionDigestRepository:
    return TelemetrySessionDigestRepository(SimpleNamespace(pool=_ExportPool(conn)))  # type: ignore[arg-type]


def _digest(n: int, minutes: int) -> dict[str, Any]:
    return {
        "family_root_session_id": _root(n),
        "changed_at": _at(minutes),
        "redaction_version": REDACTION_VERSION,
        "title": f"Family {n}",
        "decisions": "[]",
    }


def _tomb(n: int, minutes: int) -> dict[str, Any]:
    return {"family_root_session_id": _root(n), "deleted_at": _at(minutes)}


def _export_fixture() -> _ExportConn:
    # Interleaved in time, with a same-instant tie across the two tables that
    # only the root breaks, and one change of each kind past the horizon.
    digests = [_digest(1, 1), _digest(3, 3), _digest(6, 5), _digest(7, 7), _digest(9, 60)]
    tombstones = [_tomb(2, 2), _tomb(4, 4), _tomb(5, 5), _tomb(8, 61)]
    return _ExportConn(_at(30), digests, tombstones)


_EXPECTED = [
    ("digest", _root(1)),
    ("deleted", _root(2)),
    ("digest", _root(3)),
    ("deleted", _root(4)),
    ("deleted", _root(5)),
    ("digest", _root(6)),
    ("digest", _root(7)),
]


def _kinds(items: list[dict[str, Any]]) -> list[tuple[str, str]]:
    return [(i["kind"], i["family_root_session_id"]) for i in items]


async def test_export_page_merges_both_tables_in_change_order() -> None:
    conn = _export_fixture()
    page = await _export_repo(conn).export_page(after=None, limit=50, settle_seconds=300)
    assert _kinds(page.items) == _EXPECTED
    assert page.has_more is False and page.horizon == _at(30)
    # Digests come back decoded; tombstones carry only their key and stamp.
    assert page.items[0]["decisions"] == [] and page.items[0]["title"] == "Family 1"
    assert page.items[1] == {
        "family_root_session_id": _root(2),
        "changed_at": _at(2),
        "kind": "deleted",
    }


async def test_export_page_cuts_the_merge_and_reads_one_more_from_each_table() -> None:
    conn = _export_fixture()
    page = await _export_repo(conn).export_page(after=None, limit=3, settle_seconds=300)
    assert _kinds(page.items) == _EXPECTED[:3]
    assert page.has_more is True
    # Both reads asked for limit + 1, under the one horizon the page reports.
    assert [(t, a[0], a[-1]) for t, _, a in conn.reads] == [
        ("digests", _at(30), 4),
        ("tombstones", _at(30), 4),
    ]
    # One snapshot for both reads, bounded.
    assert conn.executed[0] == "SET TRANSACTION ISOLATION LEVEL REPEATABLE READ"
    assert any("statement_timeout" in q for q in conn.executed)


@pytest.mark.parametrize("settle_seconds", [300, 120])
async def test_export_page_horizon_is_settle_seconds_behind_the_db_clock(
    settle_seconds: int,
) -> None:
    """The settle window is the horizon: bound as given, subtracted from the clock."""
    conn = _export_fixture()
    await _export_repo(conn).export_page(after=None, limit=3, settle_seconds=settle_seconds)
    assert len(conn.horizon_reads) == 1
    query, args = conn.horizon_reads[0]
    assert "clock_timestamp() - make_interval(secs => $1)" in query
    assert args == (float(settle_seconds),)


async def test_export_page_has_more_exactly_when_a_further_item_is_ready() -> None:
    # Seven items behind the horizon: a page of seven is the last.
    full = await _export_repo(_export_fixture()).export_page(
        after=None, limit=7, settle_seconds=300
    )
    assert len(full.items) == 7 and full.has_more is False
    short = await _export_repo(_export_fixture()).export_page(
        after=None, limit=6, settle_seconds=300
    )
    assert len(short.items) == 6 and short.has_more is True


@pytest.mark.parametrize("limit", [1, 2, 3, 4])
async def test_export_page_keyset_walk_matches_the_whole_feed(limit: int) -> None:
    conn = _export_fixture()
    repo = _export_repo(conn)
    walked: list[dict[str, Any]] = []
    after = None
    while True:
        page = await repo.export_page(after=after, limit=limit, settle_seconds=300)
        walked += page.items
        if not page.has_more:
            break
        last = page.items[-1]
        after = (last["changed_at"], last["family_root_session_id"])
    assert _kinds(walked) == _EXPECTED
    # The keyset reached both reads, typed for the uuid comparison.
    keyset_reads = [q for _, q, a in conn.reads if len(a) == 4]
    assert keyset_reads and all("%s::uuid" not in q for q in keyset_reads)
    assert all(
        ", d.family_root_session_id) > ($2::timestamptz, $3::uuid)" in q
        or ", t.family_root_session_id) > ($2::timestamptz, $3::uuid)" in q
        for q in keyset_reads
    )


@pytest.mark.parametrize("keyset", [True, False])
def test_export_reads_order_by_the_uuid_column_not_its_text_alias(keyset: bool) -> None:
    """A bare ``family_root_session_id`` in ORDER BY binds to the ``::text`` output column.

    The settle horizon is pinned here too: the fake connection applies
    ``<= horizon`` from the bound args, so only the SQL text proves it.
    """
    from neura.db.repositories.telemetry_session_digest_repo import _export_sql

    sql = _export_sql("t_table t", "t.stamp", "t.family_root_session_id", "x", keyset=keyset)
    assert sql.startswith("SELECT x FROM t_table t WHERE t.stamp <= %s")
    assert sql.endswith("ORDER BY t.stamp, t.family_root_session_id LIMIT %s")
    keyset_predicate = "(t.stamp, t.family_root_session_id) > (%s::timestamptz, %s::uuid)"
    assert (keyset_predicate in sql) is keyset


async def test_export_page_redacts_a_row_stored_under_an_older_redactor() -> None:
    """The feed goes to an external store that keeps what it is given."""
    stale = {**stored("0"), "family_root_session_id": _root(1), "changed_at": _at(1)}
    conn = _ExportConn(_at(30), [stale], [])
    page = await _export_repo(conn).export_page(after=None, limit=50, settle_seconds=300)
    assert len(page.items) == 1
    assert GHP not in json.dumps(page.items, default=str, ensure_ascii=False)
    item = page.items[0]
    assert isinstance(item["decisions"], list) and item["decisions"][0]["what"] == "rotate"
    assert item["kind"] == "digest" and item["family_root_session_id"] == _root(1)


async def test_export_page_redacts_the_raw_identifier_columns() -> None:
    """``repo_owner`` / ``repo_name`` / ``branch`` are stored as captured; items are redacted."""
    from neura.telemetry.session_digest_derivation import redact_identifier

    row = {
        **_digest(1, 1),
        "repo_owner": f"o-{GHP}",
        "repo_name": f"leak-{GHP}",
        "branch": f"fix/{GHP}",
    }
    plain = {**_digest(3, 3), "repo_owner": "abhirupghosh", "repo_name": "neura", "branch": None}
    conn = _ExportConn(_at(30), [row, plain], [])
    page = await _export_repo(conn).export_page(after=None, limit=50, settle_seconds=300)
    leaked, kept = page.items
    assert GHP not in json.dumps(page.items, default=str)
    for key in ("repo_owner", "repo_name", "branch"):
        assert leaked[key] == redact_identifier(row[key]) and "[REDACTED" in leaked[key]
    assert leaked["branch"].startswith("fix/")
    assert (kept["repo_owner"], kept["repo_name"], kept["branch"]) == (
        "abhirupghosh",
        "neura",
        None,
    )


async def test_export_page_scrubs_only_the_page_it_returns_off_the_event_loop(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The ``limit + 1``-th row only decides ``has_more``; scrubbing it is wasted regex."""
    scrubbed: list[str] = []
    threads: list[object] = []
    real = digest_repo.scrub_row

    def spy(row: dict[str, Any]) -> dict[str, Any]:
        scrubbed.append(row["family_root_session_id"])
        return real(row)

    real_to_thread = digest_repo.asyncio.to_thread

    async def to_thread(fn: Any, *args: Any) -> Any:
        threads.append(fn)
        return await real_to_thread(fn, *args)

    monkeypatch.setattr(digest_repo, "scrub_row", spy)
    monkeypatch.setattr(digest_repo.asyncio, "to_thread", to_thread)
    page = await _export_repo(_export_fixture()).export_page(
        after=None, limit=3, settle_seconds=300
    )
    assert _kinds(page.items) == _EXPECTED[:3] and page.has_more is True
    # Digests 1 and 3 are on the page; digest 6 (read as the limit + 1 row) is not.
    assert scrubbed == [_root(1), _root(3)]
    assert threads == [digest_repo._scrub_export_rows]


async def test_export_page_tombstones_only_needs_no_thread(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def to_thread(*_: Any) -> Any:  # pragma: no cover - must not run
        raise AssertionError("no digests, nothing to scrub")

    monkeypatch.setattr(digest_repo.asyncio, "to_thread", to_thread)
    conn = _ExportConn(_at(30), [], [_tomb(2, 2)])
    page = await _export_repo(conn).export_page(after=None, limit=50, settle_seconds=300)
    assert _kinds(page.items) == [("deleted", _root(2))]


async def test_export_page_names_a_digest_that_will_not_decode() -> None:
    """Raised with its root, never skipped and never served as stored."""
    broken = {**_digest(3, 3), "decisions": "{not json"}
    conn = _ExportConn(_at(30), [_digest(1, 1), broken], [])
    with pytest.raises(UnservableDigestError) as info:
        await _export_repo(conn).export_page(after=None, limit=50, settle_seconds=300)
    assert info.value.root == _root(3) and info.value.changed_at == _at(3)
    assert info.value.error == "JSONDecodeError" and _root(3) in str(info.value)


async def test_export_page_names_a_digest_nested_past_the_recursion_limit() -> None:
    """Stored JSON too deep to decode is that row's fault: unservable, not a bare 500."""
    deep = {**_digest(3, 3), "decisions": "[" * 20_000 + "]" * 20_000}
    conn = _ExportConn(_at(30), [_digest(1, 1), deep], [])
    with pytest.raises(UnservableDigestError) as info:
        await _export_repo(conn).export_page(after=None, limit=50, settle_seconds=300)
    assert info.value.root == _root(3) and info.value.error == "RecursionError"


async def test_export_page_names_a_digest_whose_scrub_recurses_too_deep(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def deep(_: dict[str, Any]) -> dict[str, Any]:
        raise RecursionError("maximum recursion depth exceeded")

    monkeypatch.setattr(digest_repo, "scrub_row", deep)
    conn = _ExportConn(_at(30), [_digest(1, 1)], [])
    with pytest.raises(UnservableDigestError) as info:
        await _export_repo(conn).export_page(after=None, limit=50, settle_seconds=300)
    assert info.value.root == _root(1) and info.value.error == "RecursionError"


def test_unservable_digest_error_round_trips_through_pickle() -> None:
    import pickle

    err = UnservableDigestError(_root(3), _at(3), "JSONDecodeError")
    clone = pickle.loads(pickle.dumps(err))
    assert (clone.root, clone.changed_at, clone.error) == (_root(3), _at(3), "JSONDecodeError")


async def test_a_rewind_cursor_re_reads_the_last_settle_window() -> None:
    """Starting from ``rewind_cursor`` re-serves the cursor's own item and its window."""
    from neura.server.api_telemetry_export import decode_cursor, rewind_cursor

    repo = _export_repo(_export_fixture())
    first = await repo.export_page(after=None, limit=50, settle_seconds=300)
    last = first.items[-1]  # digest 7, minute 7
    rewound = decode_cursor(
        rewind_cursor((last["changed_at"], last["family_root_session_id"]))  # type: ignore[arg-type]
    )
    again = await repo.export_page(after=rewound, limit=50, settle_seconds=300)
    # Everything stamped at or after minute 7 - 5 = 2, ending with the last item again.
    assert _kinds(again.items) == _EXPECTED[1:]
