"""Unit tests for the digest driver's money and failure paths (``session_digest_derivation``).

No database: the DB-touching helpers are monkeypatched, so CI (which has no
``TELEMETRY_TEST_DATABASE_URL``) exercises the budget, the ledger, failure
accounting, the batch-level outage classifier, the run's stops (deadline,
cap, read timeouts) and the gateway-outage stop. The integration suite
covers the SQL.
"""

from __future__ import annotations

import asyncio
import json
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any

import asyncpg
import httpx
import pytest
import respx

import neura.telemetry.session_digest_derivation as sdd
from neura.telemetry.gateway_chat import (
    CAUSE_EXHAUSTED,
    CAUSE_LOST,
    CAUSE_REJECTED,
    CAUSE_UNUSABLE,
    CHAT_URL,
    ChatResult,
    GatewayChatClient,
    GatewayChatError,
)
from neura.telemetry.redaction import REDACTION_VERSION
from neura.telemetry.session_digest import PROMPT_VERSION, DigestUnit, FamilyFacts

GHP = "ghp_" + "aB3dE5fG7hI9jK1lM3nO5pQ7rS9tU1vW3xY5"
NOW = datetime(2026, 10, 4, 12, 0, tzinfo=UTC)
ANSWER = json.dumps({"title": "Fix the alembic head", "outcome": "shipped"})


def family(root: str, text: str = "Fix the alembic head") -> sdd.FamilyInput:
    unit = DigestUnit(root, 1, "human", NOW, text)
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
        "deferred": [],
        "defer_ok": True,
        "rate_limited": [],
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

    async def defer(_conn: Any, root: str, reason: str) -> bool:
        if seen["defer_ok"]:
            seen["deferred"].append((root, reason))
        return seen["defer_ok"]

    async def defer_rate_limited(_conn: Any, root: str, reason: str) -> None:
        seen["rate_limited"].append((root, reason))

    monkeypatch.setattr(sdd, "load_family", load_family)
    monkeypatch.setattr(sdd, "_defer_safely", defer)
    monkeypatch.setattr(sdd, "_defer_rate_limited_safely", defer_rate_limited)
    monkeypatch.setattr(sdd, "spent_today", spent_today)
    monkeypatch.setattr(sdd, "add_spend", add_spend)
    monkeypatch.setattr(sdd, "store_digest", store_digest)
    monkeypatch.setattr(sdd, "_record_failure_safely", record_failure)
    return seen


def cands(*roots: str) -> list[sdd.Candidate]:
    return [sdd.Candidate(r, NOW) for r in roots]


async def batch(
    client: Any, roots: list[str], budget: int = 10_000_000, result: Any = None
) -> tuple[bool, Any]:
    result = result if result is not None else sdd.RunResult()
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
    err = GatewayChatError(
        "chat transport ReadTimeout", transient=True, cause=CAUSE_LOST, maybe_billed_attempts=1
    )
    _, result = await batch(Client(err), ["a"])
    assert net_spend(wired) == est
    # One timeout alone is this family's failure, not an outage.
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
    err = GatewayChatError(
        "chat request rejected", status=401, cause=CAUSE_REJECTED, gateway_unavailable=True
    )
    client = Client(err)
    more, result = await batch(client, ["a", "b"])
    assert more is False
    assert result.status == "gateway_unavailable"
    assert result.gateway_error == "chat request rejected status=401"
    assert result.deferred == 2 and result.failed == 0
    # The key or the model: nothing is written for anyone, not even a deferral.
    assert wired["failures"] == [] and wired["deferred"] == []
    assert net_spend(wired) == 0


def exhausted(status: int = 503) -> GatewayChatError:
    return GatewayChatError(
        "chat failed after 3 attempts: chat transient",
        status=status,
        transient=True,
        cause=CAUSE_EXHAUSTED,
        maybe_billed_attempts=3,
        attempts=3,
    )


def lost() -> GatewayChatError:
    return GatewayChatError(
        "chat transport ReadTimeout", transient=True, cause=CAUSE_LOST, maybe_billed_attempts=1
    )


def rejected(status: int = 400, error_type: str | None = "invalid_request_error") -> Any:
    return GatewayChatError(
        "chat request rejected", status=status, error_type=error_type, cause=CAUSE_REJECTED
    )


class PerFamily:
    """A client whose outcome depends on which family's prompt it was given."""

    model = "test/model"

    def __init__(self, outcomes: dict[str, Any]) -> None:
        self.outcomes = outcomes
        self.calls = 0

    async def complete_json(self, *, user: str, **_kw: Any) -> ChatResult:
        self.calls += 1
        for marker, item in self.outcomes.items():
            if f"Human: {marker}" in user:
                if isinstance(item, BaseException):
                    raise item
                return item
        raise AssertionError("unexpected prompt")


def families(*roots: str) -> dict[str, sdd.FamilyInput]:
    return {r: family(r, f"family-{r}") for r in roots}


async def test_one_family_exhausting_while_others_succeed_is_its_own_failure(
    wired: dict[str, Any],
) -> None:
    """Retries running out for one prompt must not stop the run or skip the backoff."""
    wired["families"] = families("a", "b", "c", "d")
    client = PerFamily(
        {"family-a": exhausted(), "family-b": ok(), "family-c": ok(), "family-d": ok()}
    )
    more, result = await batch(client, ["a", "b", "c", "d"])
    assert more is True and result.gateway_error is None
    assert result.failed == 1 and result.digested == 3 and result.deferred == 0
    assert wired["failures"] == [("a", str(exhausted()))]
    assert wired["deferred"] == []


async def test_a_batch_that_only_exhausts_is_an_outage_and_records_no_attempt(
    wired: dict[str, Any],
) -> None:
    wired["families"] = families("a", "b", "c", "d")
    more, result = await batch(Client(exhausted(), exhausted(502)), ["a", "b", "c", "d"])
    assert more is False and result.status == "gateway_unavailable"
    assert result.deferred == 4 and result.failed == 0
    assert wired["failures"] == []
    # Deferred (moved back, no attempt counted) so they cannot hold the front.
    assert sorted(root for root, _ in wired["deferred"]) == ["a", "b", "c", "d"]


async def test_four_read_timeouts_stop_the_run_without_recording_attempts(
    wired: dict[str, Any],
) -> None:
    more, result = await batch(Client(lost()), ["a", "b", "c", "d"])
    assert more is False and result.status == "gateway_unavailable"
    assert result.failed == 0 and result.deferred == 4 and wired["failures"] == []
    # Every lost call is still charged its estimate: it may have been billed.
    assert net_spend(wired) == 4 * estimate("a")


async def test_exhaustion_and_timeouts_together_are_one_outage(wired: dict[str, Any]) -> None:
    more, result = await batch(Client(exhausted(), lost()), ["a", "b"])
    assert more is False and result.deferred == 2 and wired["failures"] == []


async def test_a_lone_family_in_its_batch_is_never_an_outage(wired: dict[str, Any]) -> None:
    more, result = await batch(Client(exhausted()), ["a"])
    assert more is True and result.failed == 1 and result.gateway_error is None
    assert [root for root, _ in wired["failures"]] == ["a"]


async def test_an_unusable_answer_proves_the_gateway_is_up(wired: dict[str, Any]) -> None:
    wired["families"] = families("a", "b", "c")
    unusable = GatewayChatError(
        "chat answer cut off at the token limit", status=200, cause=CAUSE_UNUSABLE
    )
    client = PerFamily({"family-a": exhausted(), "family-b": exhausted(), "family-c": unusable})
    more, result = await batch(client, ["a", "b", "c"])
    assert more is True and result.gateway_error is None
    assert sorted(root for root, _ in wired["failures"]) == ["a", "b", "c"]


async def test_the_same_rejection_across_a_batch_is_the_configuration(
    wired: dict[str, Any],
) -> None:
    """A model setting every request trips (an unsupported parameter, no ZDR
    provider) must not walk the backlog into give-up."""
    more, result = await batch(Client(rejected()), ["a", "b", "c", "d"])
    assert more is False and result.status == "gateway_unavailable"
    assert result.failed == 0 and result.deferred == 4 and wired["failures"] == []


async def test_rejections_after_answers_in_the_run_are_the_families(
    wired: dict[str, Any],
) -> None:
    """Once the run has been answered, four rejected prompts (each too long,
    say) are four families' failures."""
    result = sdd.RunResult(answered=1)
    more, result = await batch(Client(rejected()), ["a", "b"], result=result)
    assert more is True and result.failed == 2 and result.gateway_error is None


async def test_different_rejections_are_not_one_outage(wired: dict[str, Any]) -> None:
    wired["families"] = families("a", "b")
    client = PerFamily(
        {
            "family-a": rejected(400, "context_length_exceeded"),
            "family-b": rejected(422, "validation_error"),
        }
    )
    more, result = await batch(client, ["a", "b"])
    assert more is True and result.failed == 2


async def test_ambiguous_failures_beside_a_refused_key_are_not_the_families(
    wired: dict[str, Any],
) -> None:
    wired["families"] = families("a", "b")
    refused = GatewayChatError(
        "chat request rejected", status=401, cause=CAUSE_REJECTED, gateway_unavailable=True
    )
    client = PerFamily({"family-a": refused, "family-b": exhausted()})
    more, result = await batch(client, ["a", "b"])
    assert more is False and result.status == "gateway_unavailable"
    assert result.failed == 0 and result.deferred == 2 and wired["failures"] == []
    # The refused one writes nothing; the exhausted one is moved back.
    assert wired["deferred"] == [("b", str(exhausted()))]


async def test_a_family_deferred_too_often_is_recorded_as_failed(wired: dict[str, Any]) -> None:
    wired["defer_ok"] = False
    more, result = await batch(Client(exhausted()), ["a", "b"])
    # Still an outage — the run stops — but these two back off for real now.
    assert more is False and result.status == "gateway_unavailable"
    assert result.failed == 2 and result.deferred == 0
    assert sorted(root for root, _ in wired["failures"]) == ["a", "b"]


async def test_failures_are_recorded_after_the_whole_batch_settles(
    wired: dict[str, Any],
) -> None:
    release = asyncio.Event()

    async def slow() -> ChatResult:
        await release.wait()
        return ok()

    client = Client(exhausted(), slow)
    task = asyncio.create_task(batch(client, ["a", "b"]))
    for _ in range(50):
        await asyncio.sleep(0)
    # The fast failure has settled its ledger but is not recorded yet: the
    # slow call may still prove the gateway up (or down).
    assert len(wired["spend"]) == 2 and wired["failures"] == []
    release.set()
    more, result = await task
    assert more is True and [root for root, _ in wired["failures"]] == ["a"]


async def test_a_failed_settlement_cancels_and_awaits_the_calls_in_flight(
    wired: dict[str, Any],
) -> None:
    wired["store_error"] = asyncpg.ConnectionDoesNotExistError("gone")
    tasks_seen: list[asyncio.Task[Any]] = []
    started = asyncio.Event()

    async def hang() -> ChatResult:
        tasks_seen.append(asyncio.current_task())  # type: ignore[arg-type]
        started.set()
        await asyncio.sleep(3600)
        raise AssertionError("unreachable")

    async def fast() -> ChatResult:
        await started.wait()
        return ok()

    with pytest.raises(asyncpg.ConnectionDoesNotExistError):
        await batch(Client(hang, fast), ["a", "b"])
    # Not just cancelled: finished, so nothing is left pending at shutdown.
    (hung,) = tasks_seen
    assert hung.done()


async def test_a_family_read_that_times_out_backs_that_family_off(
    wired: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    async def slow_load(_conn: Any, root: str) -> sdd.FamilyInput:
        if root == "a":
            raise asyncpg.QueryCanceledError("canceling statement due to statement timeout")
        return family(root)

    monkeypatch.setattr(sdd, "load_family", slow_load)
    client = Client(ok())
    more, result = await batch(client, ["a", "b"])
    assert more is True and result.failed == 1 and result.digested == 1
    assert wired["failures"] == [("a", "family read timed out")]
    assert client.calls == 1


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


@pytest.fixture
def run_wired(monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    """Everything ``run_incremental`` / ``run_backfill`` touch besides ``_drive``, faked."""
    seen: dict[str, Any] = {"index": True, "states": [], "upkeep": 0}

    async def nothing(*_a: Any, **_kw: Any) -> Any:
        return 0

    async def upkeep(*_a: Any, **_kw: Any) -> int:
        seen["upkeep"] += 1
        return 0

    async def spent(_conn: Any) -> tuple[str, int]:
        return "2026-10-04", 0

    async def locked(_conn: Any) -> bool:
        return True

    async def now(_conn: Any) -> datetime:
        return NOW

    async def index(_conn: Any) -> bool:
        return seen["index"]

    async def put_state(_conn: Any, key: str, _at: Any, details: Any) -> None:
        seen["states"].append((key, details))

    for name, fake in (
        ("rescrub_stale", upkeep),
        ("drop_orphaned", upkeep),
        ("spent_today", spent),
        ("try_lock", locked),
        ("_release", nothing),
        ("put_state", put_state),
        ("db_now", now),
        ("family_index_ready", index),
    ):
        monkeypatch.setattr(sdd, name, fake)
    return seen


async def test_run_status_reports_the_gateway_outage(
    run_wired: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    async def fake_drive(*_a: Any, **_kw: Any) -> tuple[sdd.RunResult, bool]:
        return sdd.RunResult(gateway_error="chat failed after 3 attempts", deferred=4), True

    monkeypatch.setattr(sdd, "_drive", fake_drive)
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

    def transaction(self, **_kw: Any) -> Any:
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
    assert (PROMPT_VERSION, sdd.input_fingerprint()) == ("1", "219b2c4d851c7d03")


# ---------------------------------------------------------------- run stops and statuses


async def test_run_reports_partial_when_it_stopped_early(
    run_wired: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    async def fake_drive(*_a: Any, **_kw: Any) -> tuple[sdd.RunResult, bool]:
        return sdd.RunResult(digested=2), True

    monkeypatch.setattr(sdd, "_drive", fake_drive)
    stats = await sdd.run_incremental("conn", Client(), idle_minutes=1, budget_tokens=1)
    assert stats["status"] == "partial" and stats["digested"] == 2
    assert run_wired["states"][-1][0] == sdd.STATE_LAST_RUN


async def test_a_missing_family_index_stops_before_any_candidate_query(
    run_wired: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    async def must_not_run(*_a: Any, **_kw: Any) -> Any:
        raise AssertionError("the candidate query must not run without its index")

    monkeypatch.setattr(sdd, "_drive", must_not_run)
    run_wired["index"] = False
    stats = await sdd.run_incremental("conn", Client(), idle_minutes=1, budget_tokens=1)
    assert stats["status"] == "index_missing" and stats["index"] == sdd.STATE_FAMILY_INDEX
    # The free upkeep still ran, and the run is on record.
    assert run_wired["upkeep"] == 2
    assert run_wired["states"][-1][0] == sdd.STATE_LAST_RUN
    stats = await sdd.run_backfill("conn", None, idle_minutes=1, budget_tokens=1, dry_run=True)
    assert stats["status"] == "index_missing"


def _drive_kw(**kw: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "idle_minutes": 1,
        "budget_tokens": 1,
        "max_digests": 10,
        "deadline": None,
        "dry_run": False,
        "regenerate": False,
    }
    return {**base, **kw}


@pytest.fixture
def driven(monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    """``_drive`` over fake candidates with ``_process_batch`` recorded."""
    seen: dict[str, Any] = {"pages": [cands("a", "b", "c", "d", "e"), []], "batches": []}

    async def list_candidates(_conn: Any, **_kw: Any) -> list[sdd.Candidate]:
        page = seen["pages"].pop(0)
        if isinstance(page, BaseException):
            raise page
        return page

    async def caught_up(_conn: Any, page: list[sdd.Candidate]) -> list[sdd.Candidate]:
        return page

    async def process(_conn: Any, _client: Any, b: Any, result: Any, **_kw: Any) -> bool:
        seen["batches"].append([c.root_id for c in b])
        result.digested += len(b)
        return True

    monkeypatch.setattr(sdd, "list_candidates", list_candidates)
    monkeypatch.setattr(sdd, "filter_caught_up", caught_up)
    monkeypatch.setattr(sdd, "_process_batch", process)
    return seen


async def test_a_spent_deadline_starts_no_batch(driven: dict[str, Any]) -> None:
    import time

    result, stopped = await sdd._drive("conn", None, **_drive_kw(deadline=time.monotonic() - 1))
    assert stopped is True and driven["batches"] == [] and result.digested == 0


async def test_max_digests_caps_the_run(driven: dict[str, Any]) -> None:
    result, stopped = await sdd._drive("conn", None, **_drive_kw(max_digests=1))
    assert driven["batches"] == [["a"]] and result.digested == 1 and stopped is True
    driven["pages"] = [cands("a", "b"), []]
    driven["batches"].clear()
    result, stopped = await sdd._drive("conn", None, **_drive_kw(max_digests=2))
    # Exactly the eligible families: nothing remains, so not stopped early.
    assert driven["batches"] == [["a", "b"]] and stopped is False


async def test_batches_are_concurrency_wide(driven: dict[str, Any]) -> None:
    result, stopped = await sdd._drive("conn", None, **_drive_kw())
    assert driven["batches"] == [["a", "b", "c", "d"], ["e"]] and stopped is False


async def test_a_read_timeout_ends_the_run_with_its_status(
    driven: dict[str, Any], run_wired: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    driven["pages"] = [asyncpg.QueryCanceledError("canceling statement due to statement timeout")]
    result, stopped = await sdd._drive("conn", None, **_drive_kw())
    assert stopped is True and result.read_timeout and result.status == "read_timeout"
    driven["pages"] = [asyncpg.QueryCanceledError("statement timeout")]
    stats = await sdd.run_incremental("conn", Client(), idle_minutes=1, budget_tokens=1)
    assert stats["status"] == "read_timeout" and stats["read_timeout"] is True


async def test_the_keyset_carries_the_never_digested_flag(
    driven: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(sdd, "CANDIDATE_PAGE", 2)
    afters: list[Any] = []
    pages = [
        [sdd.Candidate("a", NOW, True), sdd.Candidate("b", NOW, True)],
        [sdd.Candidate("c", NOW, False)],
    ]

    async def list_candidates(_conn: Any, **kw: Any) -> list[sdd.Candidate]:
        afters.append(kw["after"])
        return pages.pop(0)

    monkeypatch.setattr(sdd, "list_candidates", list_candidates)
    await sdd._drive("conn", None, **_drive_kw())
    assert afters == [None, (True, NOW, "b")]


async def test_list_candidates_binds_every_parameter_in_place() -> None:
    conn = FetchConn()
    await sdd.list_candidates(
        conn, idle_minutes=120, after=(True, NOW, "r"), regenerate=True, retry_failed=True
    )
    (args,) = conn.fetch_args
    assert len(args) == 12
    assert (args[5], args[6], args[11]) == (NOW, "r", True)  # $6, $7, $12: the keyset
    assert (args[8], args[9]) == (True, PROMPT_VERSION)  # $9, $10: regenerate
    assert args[10] is True  # $11: retry failed
    # Bounded: the read runs under a statement timeout.
    assert any("statement_timeout" in e[0] for e in conn.executed)
    assert (
        "$12::boolean" in sdd._CANDIDATES_SQL
        and "ORDER BY (d.family_root_session_id IS NULL) DESC" in sdd._CANDIDATES_SQL
    )


async def test_upkeep_runs_without_a_model_under_the_lock(run_wired: dict[str, Any]) -> None:
    stats = await sdd.run_upkeep("conn")
    assert stats == {"status": "upkeep", "rescrubbed": 0, "orphaned_deleted": 0}
    assert run_wired["upkeep"] == 2


async def test_index_ready_reads_validity() -> None:
    class Conn:
        def __init__(self, value: Any) -> None:
            self.value = value

        async def fetchval(self, _sql: str, name: str) -> Any:
            assert name == sdd.STATE_FAMILY_INDEX
            return self.value

    assert await sdd.family_index_ready(Conn(True)) is True
    assert await sdd.family_index_ready(Conn(False)) is False
    assert await sdd.family_index_ready(Conn(None)) is False


# ---------------------------------------------------------------- review round 4


@respx.mock
async def test_an_answer_without_usage_keeps_its_whole_estimate_charged(
    wired: dict[str, Any],
) -> None:
    """A gateway route that leaves out ``usage`` must not make every digest free."""
    body = {
        "model": "m",
        "choices": [{"message": {"content": ANSWER}, "finish_reason": "stop"}],
    }
    respx.post(CHAT_URL).mock(return_value=httpx.Response(200, json=body))
    client = GatewayChatClient("key", model="m")
    try:
        more, result = await batch(client, ["a"])
    finally:
        await client.aclose()
    assert more is True and result.digested == 1
    assert net_spend(wired) == estimate("a")
    assert result.run_tokens == estimate("a")


async def test_a_dry_run_family_read_timeout_writes_nothing(
    wired: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    async def slow_load(_conn: Any, root: str) -> sdd.FamilyInput:
        if root == "a":
            raise asyncpg.QueryCanceledError("canceling statement due to statement timeout")
        return family(root)

    monkeypatch.setattr(sdd, "load_family", slow_load)
    result = sdd.RunResult()
    more = await sdd._process_batch(
        "conn", None, cands("a", "b"), result, budget_tokens=10_000_000, dry_run=True
    )
    assert more is True
    assert result.failed == 0 and result.family_read_timeouts == 1 and result.planned == 1
    assert wired["failures"] == [] and wired["spend"] == []


def rate_limited() -> GatewayChatError:
    return exhausted(429)


async def test_a_lone_rate_limited_family_is_deferred_not_failed(wired: dict[str, Any]) -> None:
    more, result = await batch(Client(rate_limited()), ["a"])
    assert more is False and result.status == "gateway_unavailable"
    assert result.failed == 0 and result.deferred == 1 and wired["failures"] == []
    # Its own write path: the outage deferral (and its cap) is never touched.
    assert [root for root, _ in wired["rate_limited"]] == ["a"] and wired["deferred"] == []


async def test_a_rate_limit_beside_a_success_defers_and_stops_the_run(
    wired: dict[str, Any],
) -> None:
    wired["families"] = families("a", "b")
    client = PerFamily({"family-a": rate_limited(), "family-b": ok()})
    more, result = await batch(client, ["a", "b"])
    assert more is False and result.gateway_error is not None
    assert result.digested == 1 and result.failed == 0 and result.deferred == 1
    assert wired["failures"] == [] and [r for r, _ in wired["rate_limited"]] == ["a"]


async def test_a_rate_limit_past_max_deferrals_is_still_not_a_failure(
    wired: dict[str, Any],
) -> None:
    wired["defer_ok"] = False
    more, result = await batch(Client(rate_limited()), ["a"])
    assert more is False and result.failed == 0 and wired["failures"] == []
    # Still moved back: a family past the outage cap keeps backing off on 429s.
    assert [r for r, _ in wired["rate_limited"]] == ["a"]


async def test_a_rate_limit_does_not_make_other_exhaustions_an_outage(
    wired: dict[str, Any],
) -> None:
    """A 429 and one 503 exhaustion beside a success: the 503 is its family's."""
    wired["families"] = families("a", "b", "c")
    client = PerFamily({"family-a": rate_limited(), "family-b": exhausted(), "family-c": ok()})
    more, result = await batch(client, ["a", "b", "c"])
    assert more is False and result.deferred == 1 and result.failed == 1
    assert [r for r, _ in wired["failures"]] == ["b"]


async def test_the_budget_bounds_a_run_that_crosses_utc_midnight(
    wired: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    """The ledger resets at midnight; the run's own spend does not."""
    days = iter(["2026-10-04", "2026-10-05"])

    async def spent_today(_conn: Any) -> tuple[str, int]:
        return next(days), 0  # a fresh day each batch: the ledger says 0

    monkeypatch.setattr(sdd, "spent_today", spent_today)
    est = estimate("a")
    budget = est + est // 2
    result = sdd.RunResult()
    more, result = await batch(Client(ok((est, 0))), ["a"], budget=budget, result=result)
    assert more is True and result.digested == 1 and result.run_tokens == est
    client = Client(ok())
    more, result = await batch(client, ["b"], budget=budget, result=result)
    assert client.calls == 0 and more is False and result.budget_exhausted


async def test_drive_stops_at_the_deadline_between_pages_with_nothing_ready(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(sdd, "CANDIDATE_PAGE", 1)
    calls = 0
    clock = iter([0.0, 100.0, 200.0, 300.0])
    # The module's own clock only: the event loop keeps the real one.
    monkeypatch.setattr(sdd, "time", SimpleNamespace(monotonic=lambda: next(clock)))

    async def list_candidates(_conn: Any, **_kw: Any) -> list[sdd.Candidate]:
        nonlocal calls
        calls += 1
        # Finite, so a regression fails the assertion instead of hanging.
        return cands(f"r{calls}") if calls < 5 else []

    async def nothing_ready(_conn: Any, _page: list[sdd.Candidate]) -> list[sdd.Candidate]:
        return []

    monkeypatch.setattr(sdd, "list_candidates", list_candidates)
    monkeypatch.setattr(sdd, "filter_caught_up", nothing_ready)
    result, stopped = await sdd._drive("conn", None, **_drive_kw(deadline=150.0))
    # Pages at t=0 and t=100; the check at t=200 ends the walk.
    assert stopped is True and calls == 2


class _FailingWriteConn(FetchConn):
    def __init__(self, error: BaseException) -> None:
        super().__init__()
        self.error = error

    async def execute(self, sql: str, *args: Any) -> None:
        raise self.error

    async def fetchval(self, _sql: str, *_a: Any) -> Any:
        raise self.error


async def test_defer_safely_swallows_a_lock_timeout_and_reraises_a_dead_connection() -> None:
    conn = _FailingWriteConn(asyncpg.LockNotAvailableError("lock timeout"))
    # The family simply stays eligible: reported as deferred, not as past the cap.
    assert await sdd._defer_safely(conn, "a", "reason") is True
    with pytest.raises(asyncpg.ConnectionDoesNotExistError):
        await sdd._defer_safely(
            _FailingWriteConn(asyncpg.ConnectionDoesNotExistError("gone")), "a", "reason"
        )


async def test_record_failure_safely_swallows_a_lock_timeout_and_reraises_a_dead_connection() -> (
    None
):
    await sdd._record_failure_safely(
        _FailingWriteConn(asyncpg.LockNotAvailableError("lock timeout")), "a", "reason"
    )
    with pytest.raises(asyncpg.ConnectionDoesNotExistError):
        await sdd._record_failure_safely(
            _FailingWriteConn(asyncpg.ConnectionDoesNotExistError("gone")), "a", "reason"
        )


# ---------------------------------------------------------------- rate-limit deferrals


async def test_defer_rate_limited_always_writes_and_never_touches_the_outage_count() -> None:
    conn = FetchConn()
    await sdd.defer_rate_limited(conn, "a", "chat failed after 3 attempts status=429")
    (write,) = [e for e in conn.executed if "telemetry_session_digest_state" in e[0]]
    sql = write[0]
    # No cap read first (defer_family's SELECT ... FOR UPDATE): it always writes.
    assert sql.startswith("INSERT")
    # Its own counter doubles the wait; deferrals (the outage cap) and
    # attempts (MAX_ATTEMPTS) are never incremented.
    assert "rate_limits = ds.rate_limits + 1" in sql
    assert "deferrals" not in sql and "attempts = ds.attempts" not in sql
    assert "greatest(ds.next_attempt_at" in sql and "power(2, least(ds.rate_limits" in sql
    assert write[1:] == (
        "a",
        "chat failed after 3 attempts status=429",
        sdd.DEFER_BASE_MINUTES,
        sdd.MAX_RETRY_MINUTES,
    )


async def test_defer_rate_limited_safely_swallows_a_lock_timeout_and_reraises_a_dead_conn() -> None:
    await sdd._defer_rate_limited_safely(
        _FailingWriteConn(asyncpg.LockNotAvailableError("lock timeout")), "a", "reason"
    )
    with pytest.raises(asyncpg.ConnectionDoesNotExistError):
        await sdd._defer_rate_limited_safely(
            _FailingWriteConn(asyncpg.ConnectionDoesNotExistError("gone")), "a", "reason"
        )


# ---------------------------------------------------------------- deadline after reads


async def test_a_deadline_passed_during_the_family_reads_reserves_nothing(
    wired: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    clock = {"now": 0.0}
    monkeypatch.setattr(sdd, "time", SimpleNamespace(monotonic=lambda: clock["now"]))

    async def slow_load(_conn: Any, root: str) -> sdd.FamilyInput:
        clock["now"] += 50.0  # each family read takes 50 s
        return family(root)

    monkeypatch.setattr(sdd, "load_family", slow_load)
    client = Client(ok())
    result = sdd.RunResult()
    more = await sdd._process_batch(
        "conn",
        client,
        cands("a", "b", "c", "d"),
        result,
        budget_tokens=10_000_000,
        dry_run=False,
        deadline=120.0,
    )
    # The deadline passed while reading: stopped, no reservation, no call.
    assert more is False and client.calls == 0
    assert wired["spend"] == [] and result.run_tokens == 0 and result.estimated_tokens == 0
    assert wired["failures"] == [] and result.digested == 0


async def test_a_deadline_still_ahead_after_the_reads_lets_the_batch_run(
    wired: dict[str, Any],
) -> None:
    import time

    client = Client(ok())
    result = sdd.RunResult()
    more = await sdd._process_batch(
        "conn",
        client,
        cands("a"),
        result,
        budget_tokens=10_000_000,
        dry_run=False,
        deadline=time.monotonic() + 3600,
    )
    assert more is True and client.calls == 1 and result.digested == 1


async def test_drive_hands_its_deadline_to_each_batch(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[Any] = []

    async def list_candidates(_conn: Any, **_kw: Any) -> list[sdd.Candidate]:
        return cands("a") if not seen else []

    async def caught_up(_conn: Any, page: list[sdd.Candidate]) -> list[sdd.Candidate]:
        return page

    async def process(_conn: Any, _client: Any, _b: Any, _result: Any, **kw: Any) -> bool:
        seen.append(kw.get("deadline"))
        return True

    monkeypatch.setattr(sdd, "list_candidates", list_candidates)
    monkeypatch.setattr(sdd, "filter_caught_up", caught_up)
    monkeypatch.setattr(sdd, "_process_batch", process)
    import time

    deadline = time.monotonic() + 3600
    await sdd._drive("conn", None, **_drive_kw(deadline=deadline))
    assert seen == [deadline]


# ---------------------------------------------------------------- shared rules


def test_the_job_and_the_reader_share_one_exclusion_rule() -> None:
    from neura.db.repositories import telemetry_session_digest_repo as repo_module
    from neura.telemetry import session_digest_rules as rules

    assert sdd.EXCLUDED_CLASSES is rules.EXCLUDED_CLASSES
    assert sdd.STATE_LAST_RUN is rules.STATE_LAST_RUN
    assert sdd.MAX_ATTEMPTS is rules.MAX_ATTEMPTS
    assert rules.excluded_root_sql("c.root", "$4") in sdd._CANDIDATES_SQL
    assert rules.has_human_sql("c.root") in sdd._CANDIDATES_SQL
    assert rules.excluded_root_sql("r.root", "%s") in repo_module._MISSING_REASON_SQL
    assert rules.has_human_sql("r.root") in repo_module._MISSING_REASON_SQL
