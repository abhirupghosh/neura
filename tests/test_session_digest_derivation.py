"""Unit tests for the digest driver's money and failure paths (``session_digest_derivation``).

No database: the DB-touching helpers are monkeypatched, so CI (which has no
``TELEMETRY_TEST_DATABASE_URL``) exercises the budget, the ledger, failure
accounting and the gateway-outage stop. The integration suite covers the SQL.
"""

from __future__ import annotations

import asyncio
import json
from datetime import UTC, datetime
from typing import Any

import asyncpg
import pytest

import neura.telemetry.session_digest_derivation as sdd
from neura.telemetry.gateway_chat import ChatResult, GatewayChatError
from neura.telemetry.redaction import REDACTION_VERSION
from neura.telemetry.session_digest import PROMPT_VERSION, DigestUnit, FamilyFacts

GHP = "ghp_" + "aB3dE5fG7hI9jK1lM3nO5pQ7rS9tU1vW3xY5"
NOW = datetime(2026, 10, 4, 12, 0, tzinfo=UTC)
ANSWER = json.dumps({"title": "Fix the alembic head", "outcome": "shipped"})


def family(root: str, text: str = "Fix the alembic head") -> sdd.FamilyInput:
    unit = DigestUnit(root, 1, 0, "human", NOW, text)
    return sdd.FamilyInput(
        root_id=root,
        user_id="u",
        tool="claude",
        repo_owner=None,
        repo_name=None,
        branch=None,
        units=[unit],
        facts=FamilyFacts(tool="claude"),
        source_watermark=NOW,
        source_units=1,
        source_sessions=1,
        read_at=NOW,
    )


def estimate(root: str) -> int:
    return sdd.prepare(family(root)).estimate


class Client:
    """A stand-in gateway client: per-call outcomes, recorded calls."""

    model = "test/model"

    def __init__(self, *outcomes: Any) -> None:
        self.outcomes = list(outcomes)
        self.calls = 0

    async def complete_json(self, **_kwargs: Any) -> ChatResult:
        self.calls += 1
        item = self.outcomes[min(self.calls, len(self.outcomes)) - 1]
        if isinstance(item, BaseException):
            raise item
        if callable(item):
            return await item()
        return item


def ok(tokens: tuple[int, int] = (1000, 200), *, maybe_billed: int = 0) -> ChatResult:
    return ChatResult(ANSWER, *tokens, model="m", maybe_billed_attempts=maybe_billed)


@pytest.fixture
def wired(monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    """Every DB helper ``_process_batch`` calls, faked and recorded."""
    seen: dict[str, Any] = {
        "spend": [],
        "failures": [],
        "stored": [],
        "spent": 0,
        "families": {},
        "store_error": None,
    }

    async def load_family(_conn: Any, root: str) -> sdd.FamilyInput | None:
        return seen["families"].get(root, family(root))

    async def spent_today(_conn: Any) -> tuple[str, int]:
        return "2026-10-04", seen["spent"]

    async def add_spend(_conn: Any, tokens: int, **kw: Any) -> None:
        seen["spend"].append((tokens, kw))

    async def store_digest(_conn: Any, generated: Any) -> int:
        if seen["store_error"] is not None:
            raise seen["store_error"]
        seen["stored"].append(generated.family.root_id)
        return 0

    async def record_failure(_conn: Any, root: str, reason: str) -> None:
        seen["failures"].append((root, reason))

    monkeypatch.setattr(sdd, "load_family", load_family)
    monkeypatch.setattr(sdd, "spent_today", spent_today)
    monkeypatch.setattr(sdd, "add_spend", add_spend)
    monkeypatch.setattr(sdd, "store_digest", store_digest)
    monkeypatch.setattr(sdd, "_record_failure_safely", record_failure)
    return seen


def cands(*roots: str) -> list[sdd.Candidate]:
    return [sdd.Candidate(r, NOW) for r in roots]


async def batch(client: Any, roots: list[str], budget: int = 10_000_000) -> tuple[bool, Any]:
    result = sdd.RunResult()
    more = await sdd._process_batch(
        "conn", client, cands(*roots), result, budget_tokens=budget, dry_run=False
    )
    return more, result


def net_spend(seen: dict[str, Any]) -> int:
    return sum(tokens for tokens, _ in seen["spend"])


# ---------------------------------------------------------------- budget


async def test_a_budget_that_fits_one_family_calls_the_model_once(wired: dict[str, Any]) -> None:
    client = Client(ok())
    more, result = await batch(client, ["a", "b"], budget=estimate("a") + 1)
    assert client.calls == 1
    assert more is False and result.budget_exhausted and result.status == "budget_exhausted"
    assert wired["stored"] == ["a"]


async def test_spend_already_today_counts_against_the_budget(wired: dict[str, Any]) -> None:
    wired["spent"] = 10
    client = Client(ok())
    more, result = await batch(client, ["a"], budget=estimate("a") + 5)
    assert client.calls == 0 and more is False and result.budget_exhausted
    assert wired["spend"] == []


async def test_a_batch_of_only_skipped_families_keeps_the_run_going(
    wired: dict[str, Any],
) -> None:
    wired["families"] = {"a": None, "b": family("b", "")}
    wired["families"]["b"].units.clear()
    client = Client(ok())
    more, result = await batch(client, ["a", "b"], budget=1)
    assert more is True and result.skipped == 2 and not result.budget_exhausted
    assert client.calls == 0


# ---------------------------------------------------------------- ledger


async def test_the_estimate_is_reserved_then_settled_to_what_was_billed(
    wired: dict[str, Any],
) -> None:
    more, result = await batch(Client(ok((1000, 200))), ["a"])
    est = estimate("a")
    assert more is True and result.digested == 1
    reserve, settle = wired["spend"]
    assert reserve == (est, {"calls": 0})
    assert settle == (1200 - est, {"reserved_on": "2026-10-04"})
    assert net_spend(wired) == 1200


async def test_a_gateway_error_with_usage_charges_that_usage(wired: dict[str, Any]) -> None:
    err = GatewayChatError("chat answer cut off at the token limit", status=200)
    err.input_tokens, err.output_tokens = 900, 4000
    more, result = await batch(Client(err), ["a"])
    assert more is True and result.failed == 1
    assert net_spend(wired) == 4900
    assert (result.input_tokens, result.output_tokens) == (900, 4000)
    assert wired["failures"] == [("a", "chat answer cut off at the token limit status=200")]


async def test_any_other_error_charges_nothing_and_records_the_failure(
    wired: dict[str, Any],
) -> None:
    more, result = await batch(Client(RuntimeError("boom " + GHP)), ["a"])
    assert more is True and result.failed == 1
    assert net_spend(wired) == 0
    # The class name only: never an exception message, which can carry text.
    assert wired["failures"] == [("a", "RuntimeError")]


async def test_attempts_that_may_have_been_billed_are_charged_the_estimate(
    wired: dict[str, Any],
) -> None:
    est = estimate("a")
    await batch(Client(ok((1000, 200), maybe_billed=2)), ["a"])
    assert net_spend(wired) == 1200 + 2 * est

    wired["spend"].clear()
    err = GatewayChatError("chat transport ReadTimeout", transient=True)
    err.maybe_billed_attempts = 1
    _, result = await batch(Client(err), ["a"])
    assert net_spend(wired) == est
    # A timeout after the request was sent is this family's failure, not an outage.
    assert result.failed == 1 and result.gateway_error is None


async def test_a_cancelled_batch_keeps_its_reservation(wired: dict[str, Any]) -> None:
    started = asyncio.Event()

    async def hang() -> ChatResult:
        started.set()
        await asyncio.sleep(3600)
        raise AssertionError("unreachable")

    client = Client(hang)
    task = asyncio.create_task(batch(client, ["a"]))
    await started.wait()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    # Reserved before the call, never settled down: the ledger keeps the estimate.
    assert wired["spend"] == [(estimate("a"), {"calls": 0})]


async def test_spend_is_settled_per_call_as_each_completes(wired: dict[str, Any]) -> None:
    release = asyncio.Event()

    async def slow() -> ChatResult:
        await release.wait()
        return ok()

    client = Client(ok(), slow)
    task = asyncio.create_task(batch(client, ["a", "b"]))
    for _ in range(50):
        await asyncio.sleep(0)
        if len(wired["spend"]) == 2:
            break
    # The fast call settled while the slow one is still in flight.
    assert len(wired["spend"]) == 2 and wired["stored"] == ["a"]
    release.set()
    await task
    assert wired["stored"] == ["a", "b"] and len(wired["spend"]) == 3


# ---------------------------------------------------------------- failures


async def test_a_gateway_outage_stops_the_run_without_recording_failures(
    wired: dict[str, Any],
) -> None:
    err = GatewayChatError("chat request rejected", status=401)
    err.gateway_unavailable = True
    client = Client(err)
    more, result = await batch(client, ["a", "b"])
    assert more is False
    assert result.status == "gateway_unavailable"
    assert result.gateway_error == "chat request rejected status=401"
    assert result.deferred == 2 and result.failed == 0
    assert wired["failures"] == []
    assert net_spend(wired) == 0


async def test_a_connection_error_from_the_store_ends_the_run(wired: dict[str, Any]) -> None:
    wired["store_error"] = asyncpg.ConnectionDoesNotExistError("gone")
    with pytest.raises(asyncpg.ConnectionDoesNotExistError):
        await batch(Client(ok()), ["a"])
    assert wired["failures"] == []


async def test_a_lock_timeout_on_the_store_backs_the_family_off(wired: dict[str, Any]) -> None:
    wired["store_error"] = asyncpg.LockNotAvailableError("lock timeout")
    more, result = await batch(Client(ok()), ["a"])
    assert more is True and result.failed == 1
    assert wired["failures"] == [("a", "store failed: LockNotAvailableError")]


async def test_run_status_reports_the_gateway_outage(monkeypatch: pytest.MonkeyPatch) -> None:
    async def fake_drive(*_a: Any, **_kw: Any) -> tuple[sdd.RunResult, bool]:
        return sdd.RunResult(gateway_error="chat failed after 3 attempts", deferred=4), True

    async def nothing(*_a: Any, **_kw: Any) -> Any:
        return 0

    async def spent(_conn: Any) -> tuple[str, int]:
        return "2026-10-04", 0

    async def locked(_conn: Any) -> bool:
        return True

    async def now(_conn: Any) -> datetime:
        return NOW

    for name, fake in (
        ("_drive", fake_drive),
        ("rescrub_stale", nothing),
        ("drop_orphaned", nothing),
        ("spent_today", spent),
        ("try_lock", locked),
        ("_release", nothing),
        ("put_state", nothing),
        ("db_now", now),
    ):
        monkeypatch.setattr(sdd, name, fake)
    stats = await sdd.run_incremental("conn", Client(), idle_minutes=1, budget_tokens=1)
    assert stats["status"] == "gateway_unavailable" and stats["deferred"] == 4
    stats = await sdd.run_backfill("conn", Client(), idle_minutes=1, budget_tokens=1)
    assert stats["status"] == "gateway_unavailable" and stats["limited"] is False


# ---------------------------------------------------------------- the ledger itself


class StateConn:
    """Just enough of a connection for ``add_spend`` / ``spent_today``."""

    def __init__(self, now: datetime, details: dict[str, Any] | None = None) -> None:
        self.now = now
        self.details = details

    async def fetchval(self, _sql: str, *_a: Any) -> datetime:
        return self.now

    async def fetchrow(self, _sql: str, *_a: Any) -> dict[str, Any] | None:
        if self.details is None:
            return None
        return {"value_at": self.now, "details": json.dumps(self.details)}

    async def execute(self, _sql: str, _key: str, _at: Any, details: str) -> None:
        self.details = json.loads(details)


async def test_add_spend_settles_down_but_never_below_zero() -> None:
    conn = StateConn(NOW)
    await sdd.add_spend(conn, 5000, calls=0)
    assert conn.details == {"day": "2026-10-04", "tokens": 5000, "calls": 0}
    await sdd.add_spend(conn, -3800, reserved_on="2026-10-04")
    assert conn.details == {"day": "2026-10-04", "tokens": 1200, "calls": 1}
    await sdd.add_spend(conn, -9999, reserved_on="2026-10-04")
    assert conn.details["tokens"] == 0


async def test_a_settlement_after_midnight_does_not_come_off_the_new_day() -> None:
    conn = StateConn(NOW, {"day": "2026-10-04", "tokens": 700, "calls": 3})
    await sdd.add_spend(conn, -500, reserved_on="2026-10-03")
    assert conn.details == {"day": "2026-10-04", "tokens": 700, "calls": 4}
    await sdd.add_spend(conn, 250, reserved_on="2026-10-03")
    assert conn.details["tokens"] == 950


# ---------------------------------------------------------------- candidates, upkeep, facts


class FetchConn:
    def __init__(self, rows: list[Any] | None = None) -> None:
        self.rows = rows or []
        self.fetch_args: list[tuple[Any, ...]] = []
        self.executed: list[tuple[Any, ...]] = []
        self.fail_on: set[str] = set()

    async def fetchval(self, _sql: str, *_a: Any) -> datetime:
        return NOW

    async def fetch(self, _sql: str, *args: Any) -> list[Any]:
        self.fetch_args.append(args)
        return self.rows

    async def execute(self, sql: str, *args: Any) -> None:
        if sql.startswith("UPDATE") and args and args[0] in self.fail_on:
            raise asyncpg.LockNotAvailableError("lock timeout")
        self.executed.append((sql, *args))

    def transaction(self) -> Any:
        return _Tx()


class _Tx:
    async def __aenter__(self) -> None:
        return None

    async def __aexit__(self, *_exc: Any) -> None:
        return None


async def test_list_candidates_reads_the_page_size_at_call_time(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    conn = FetchConn()
    monkeypatch.setattr(sdd, "CANDIDATE_PAGE", 3)
    await sdd.list_candidates(conn, idle_minutes=120)
    await sdd.list_candidates(conn, idle_minutes=120, limit=7)
    assert [args[4] for args in conn.fetch_args] == [3, 7]


async def test_drive_asks_for_and_pages_by_the_same_size(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sdd, "CANDIDATE_PAGE", 1)
    pages = [cands("a"), cands("b"), []]
    limits: list[int | None] = []

    async def list_candidates(_conn: Any, **kw: Any) -> list[sdd.Candidate]:
        limits.append(kw.get("limit"))
        return pages.pop(0)

    async def caught_up(_conn: Any, page: list[sdd.Candidate]) -> list[sdd.Candidate]:
        return page

    async def process(_conn: Any, _client: Any, b: Any, result: Any, **_kw: Any) -> bool:
        result.digested += len(b)
        return True

    monkeypatch.setattr(sdd, "list_candidates", list_candidates)
    monkeypatch.setattr(sdd, "filter_caught_up", caught_up)
    monkeypatch.setattr(sdd, "_process_batch", process)
    result, stopped = await sdd._drive(
        "conn",
        None,
        idle_minutes=1,
        budget_tokens=1,
        max_digests=10,
        deadline=None,
        dry_run=False,
        regenerate=False,
    )
    assert result.digested == 2 and stopped is False
    assert limits == [1, 1, 1]


def stale_row(root: str) -> dict[str, Any]:
    return {
        "root": root,
        "title": f"Leaked {GHP}",
        "goal": "",
        "summary_md": GHP,
        "decisions": json.dumps([{"what": "w", "why": GHP, "alternatives_rejected": [GHP]}]),
        "dead_ends": "[]",
        "gotchas": [],
        "follow_ups": json.dumps([f"rotate {GHP}"]),
        "artifacts": json.dumps({"files_touched": [f"/tmp/{GHP}/a.py"], "prs": []}),
    }


async def test_rescrub_skips_a_failing_row_and_goes_on() -> None:
    conn = FetchConn([stale_row("a"), stale_row("b")])
    conn.fail_on = {"a"}
    assert await sdd.rescrub_stale(conn) == 1
    updates = [e for e in conn.executed if e[0].startswith("UPDATE")]
    (update,) = updates
    assert update[1] == "b"
    stored = " ".join(str(v) for v in update[2:])
    assert GHP not in stored
    assert update[9] == REDACTION_VERSION and update[10] > 0


async def test_rescrub_reraises_a_dead_connection() -> None:
    conn = FetchConn([stale_row("a")])

    async def gone(*_a: Any) -> None:
        raise asyncpg.ConnectionDoesNotExistError("gone")

    conn.execute = gone  # type: ignore[method-assign]
    with pytest.raises(asyncpg.ConnectionDoesNotExistError):
        await sdd.rescrub_stale(conn)


def test_preview_text_drops_a_cut_token_and_redacts() -> None:
    cut = ("Use this key " + GHP)[: sdd.QUESTION_PREVIEW_CHARS]
    cut = cut + "x" * (sdd.QUESTION_PREVIEW_CHARS - len(cut))
    assert sdd._preview_text(cut) == "Use this key"
    assert GHP not in sdd._preview_text(f"rotate {GHP} now")
    assert sdd._preview_text("short and safe") == "short and safe"
    assert sdd._preview_text(None) == ""


def test_identifiers_are_redacted_structurally() -> None:
    assert GHP not in (sdd._structural(f"fix/{GHP}") or "")
    assert sdd._structural("feat/transcripts-session-digests") == (
        "feat/transcripts-session-digests"
    )
    assert sdd._structural(None) is None and sdd._structural("") == ""


def test_input_fingerprint_is_pinned_to_the_prompt_version() -> None:
    """The unit / fact loading here shapes what the model sees as much as the
    prompt module does: an edit to it must bump ``PROMPT_VERSION`` and repin."""
    assert (PROMPT_VERSION, sdd.input_fingerprint()) == ("1", "d627d53078a3e6ac")
