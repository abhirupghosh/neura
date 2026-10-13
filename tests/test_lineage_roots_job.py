"""Unit tests for the hourly lineage sweep (telemetry migration 031).

The SQL it drives runs against Postgres in ``tests/test_telemetry_repo.py``
(``TestLineageRootsAgainstPostgres``); these pin the paging, the cursor, the
automatic backfill and the absence of a feature-flag gate.
"""

from __future__ import annotations

from typing import Any

import pytest

import neura.queue.jobs.lineage_roots as job
from neura.queue.worker import WorkerSettings


def _sid(i: int) -> str:
    return f"00000000-0000-0000-0000-{i:012d}"


class _Repo:
    """Sessions 1…total; each call hands out the next ``limit`` ids after the cursor."""

    def __init__(self, total: int, *, unrooted: bool = False) -> None:
        self.ids = [_sid(i) for i in range(1, total + 1)]
        self.calls: list[tuple[str | None, int]] = []
        self.unrooted = unrooted
        self.fail_on_call: int | None = None

    async def has_unrooted_sessions(self) -> bool:
        return self.unrooted

    async def sweep_lineage_range(self, *, after_id: str | None, limit: int) -> dict[str, Any]:
        self.calls.append((after_id, limit))
        if self.fail_on_call == len(self.calls):
            raise RuntimeError("deadlock detected")
        rest = [i for i in self.ids if after_id is None or i > after_id][:limit]
        return {
            "scanned": len(rest),
            "kinds_corrected": 0,
            "parent_via_filled": 1 if rest else 0,
            "rerooted": len(rest),
            "next_after": rest[-1] if len(rest) == limit else None,
        }


class _Redis:
    def __init__(self, value: bytes | None = None) -> None:
        self.store: dict[str, Any] = {}
        self.value = value

    async def get(self, key: str) -> bytes | None:
        return self.store.get(key, self.value)

    async def set(self, key: str, value: str, ex: int | None = None) -> None:
        self.store[key] = value.encode()

    async def delete(self, key: str) -> None:
        self.store[key] = None
        self.value = None


@pytest.fixture
def wire(monkeypatch: pytest.MonkeyPatch):
    def _wire(total: int, **kwargs: Any) -> _Repo:
        repo = _Repo(total, **kwargs)

        async def fake_pool(ctx: Any) -> object:
            return object()

        monkeypatch.setattr(job, "_resolve_telemetry_pool", fake_pool)
        monkeypatch.setattr(job, "TelemetrySessionRepository", lambda pool: repo)
        return repo

    return _wire


def _key() -> str:
    return job._prefix(job.CURSOR_KEY)


async def test_runs_without_the_rollups_flag(wire, monkeypatch: pytest.MonkeyPatch) -> None:
    """Correctness, not an optional rollup: no ``TELEMETRY_ROLLUPS_ENABLED`` gate."""
    monkeypatch.delenv("TELEMETRY_ROLLUPS_ENABLED", raising=False)
    repo = wire(3)

    result = await job.process_lineage_roots({}, batch=10)

    assert result["status"] == "ok"
    assert result["mode"] == "tick"
    assert result["pass_complete"] is True
    assert repo.calls == [(None, 10)]


async def test_no_pool_is_unavailable(monkeypatch: pytest.MonkeyPatch) -> None:
    async def no_pool(ctx: Any) -> None:
        return None

    monkeypatch.setattr(job, "_resolve_telemetry_pool", no_pool)

    result = await job.process_lineage_roots({})

    assert result == {"status": "unavailable", "reason": "telemetry_pool_missing"}


async def test_a_pass_pages_by_id_to_the_end(wire) -> None:
    """Rows that cannot be repaired never hold the cursor back (they are rows too)."""
    repo = wire(25)

    result = await job.process_lineage_roots({}, batch=10, force=True)

    assert [after for after, _ in repo.calls] == [None, _sid(10), _sid(20)]
    assert result["scanned"] == 25
    assert result["batches"] == 3
    assert (result["mode"], result["pass_complete"]) == ("forced", True)


async def test_a_tick_out_of_time_leaves_its_cursor_for_the_next(
    wire, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = wire(25)
    redis = _Redis()
    clock = iter([0.0, 1.0, 999.0, 1000.0, 2000.0, 3000.0])
    monkeypatch.setattr(job, "monotonic", lambda: next(clock))

    first = await job.process_lineage_roots({"redis": redis}, batch=10, time_budget_s=5)

    assert first["pass_complete"] is False
    assert repo.calls == [(None, 10), (_sid(10), 10)]
    assert redis.store[_key()] == _sid(20).encode()

    clock2 = iter([0.0, 1.0, 2.0])
    monkeypatch.setattr(job, "monotonic", lambda: next(clock2))
    second = await job.process_lineage_roots({"redis": redis}, batch=10, time_budget_s=5)

    assert repo.calls[-1] == (_sid(20), 10)
    assert second["pass_complete"] is True
    # The finished pass clears the cursor: the next tick starts over.
    assert redis.store[_key()] is None


async def test_unrooted_sessions_make_the_run_a_whole_backfill(
    wire, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Right after migration 031 (or a rolling deploy) the first run finishes the table.

    The cron also runs at worker start, so the lists are right within one
    run of the deploy instead of being spread over hourly ticks.
    """
    repo = wire(45, unrooted=True)
    redis = _Redis()
    clock = iter([0.0] + [10_000.0] * 20)
    monkeypatch.setattr(job, "monotonic", lambda: next(clock))

    result = await job.process_lineage_roots({"redis": redis}, batch=10, time_budget_s=5)

    assert result["mode"] == "backfill"
    assert result["pass_complete"] is True
    assert result["scanned"] == 45
    assert len(repo.calls) == 5


async def test_a_batch_that_fails_mid_tick_keeps_the_last_committed_cursor(wire) -> None:
    repo = wire(45)
    repo.fail_on_call = 3
    redis = _Redis()

    with pytest.raises(RuntimeError, match="deadlock"):
        await job.process_lineage_roots({"redis": redis}, batch=10)

    # Batches 1 and 2 committed; the next tick resumes after batch 2.
    assert redis.store[_key()] == _sid(20).encode()
    repo.fail_on_call = None
    result = await job.process_lineage_roots({"redis": redis}, batch=10)
    assert repo.calls[3] == (_sid(20), 10)
    assert result["pass_complete"] is True


@pytest.mark.parametrize("raw", [b"not-a-uuid", b"", b"s0020", b"\xff\xfe"])
async def test_a_malformed_cursor_is_dropped(wire, raw: bytes) -> None:
    repo = wire(5)
    redis = _Redis(value=raw)

    result = await job.process_lineage_roots({"redis": redis}, batch=10)

    assert repo.calls == [(None, 10)]
    assert result["pass_complete"] is True
    assert redis.store[_key()] is None


async def test_a_valid_cursor_is_resumed_from(wire) -> None:
    repo = wire(25)
    redis = _Redis(value=_sid(20).encode())

    await job.process_lineage_roots({"redis": redis}, batch=10)

    assert repo.calls[0] == (_sid(20), 10)


async def test_force_runs_one_whole_pass_from_the_start(wire) -> None:
    repo = wire(25)
    redis = _Redis(value=_sid(20).encode())

    result = await job.process_lineage_roots({"redis": redis}, batch=10, force=True)

    assert repo.calls[0] == (None, 10)
    assert result["pass_complete"] is True


async def test_a_redis_failure_never_stops_the_sweep(wire) -> None:
    class _Broken:
        async def get(self, key: str) -> None:
            raise ConnectionError("down")

        async def set(self, *a: Any, **k: Any) -> None:
            raise ConnectionError("down")

        async def delete(self, key: str) -> None:
            raise ConnectionError("down")

    repo = wire(5)

    result = await job.process_lineage_roots({"redis": _Broken()}, batch=10)

    assert result["pass_complete"] is True
    assert repo.calls == [(None, 10)]


def test_registered_hourly_and_at_worker_start() -> None:
    crons = [
        c
        for c in WorkerSettings.cron_jobs
        if getattr(c.coroutine, "__name__", "") == "process_lineage_roots"
    ]
    assert len(crons) == 1
    assert crons[0].minute == {52}
    assert crons[0].run_at_startup is True
    assert crons[0].timeout_s >= 900
