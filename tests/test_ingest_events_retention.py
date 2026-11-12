"""Unit tests for ingest_events retention: batching, cutoff, cap, the cron wiring."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta, timezone
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from neura.config import Settings
from neura.ingest.repository import IngestEventRepository
from neura.ingest.retention import prune_ingest_events, retention_cutoff
from neura.queue.jobs.ingest_events_retention import process_ingest_events_retention
from neura.queue.worker import WorkerSettings

NOW = datetime(2026, 11, 12, 5, 30, tzinfo=UTC)


class _FakeStore:
    """Holds ``created_at`` values; deletes the oldest ones first, like the SQL."""

    def __init__(self, created: list[datetime]) -> None:
        self.rows = sorted(created)
        self.calls: list[dict[str, Any]] = []

    async def delete_created_before(self, *, tenant_id: str, cutoff: datetime, limit: int) -> int:
        self.calls.append({"tenant_id": tenant_id, "cutoff": cutoff, "limit": limit})
        doomed = [row for row in self.rows if row < cutoff][:limit]
        for row in doomed:
            self.rows.remove(row)
        return len(doomed)


def _ages(*days: float) -> list[datetime]:
    naive_now = NOW.replace(tzinfo=None)
    return [naive_now - timedelta(days=d) for d in days]


async def _prune(store: _FakeStore, **overrides: Any) -> Any:
    sleep = AsyncMock()
    kwargs: dict[str, Any] = {
        "tenant_id": "platform",
        "retention_days": 30,
        "batch_size": 2,
        "max_rows": 100,
        "pause_seconds": 0.5,
        "now": NOW,
        "sleep": sleep,
    }
    kwargs.update(overrides)
    report = await prune_ingest_events(store, **kwargs)
    return report, sleep


def test_cutoff_is_naive_utc_retention_days_back() -> None:
    assert retention_cutoff(30, now=NOW) == datetime(2026, 10, 13, 5, 30)
    plus_two = NOW.astimezone(timezone(timedelta(hours=2)))
    assert retention_cutoff(30, now=plus_two) == datetime(2026, 10, 13, 5, 30)
    assert retention_cutoff(1, now=datetime(2026, 11, 12)) == datetime(2026, 11, 11)


def test_cutoff_rejects_non_positive_retention() -> None:
    with pytest.raises(ValueError):
        retention_cutoff(0, now=NOW)


async def test_deletes_only_rows_older_than_cutoff() -> None:
    store = _FakeStore(_ages(45, 31, 30.01, 29.99, 3, 0))
    report, _ = await _prune(store)

    assert report.deleted == 3
    assert sorted(store.rows) == sorted(_ages(29.99, 3, 0))
    assert all(call["cutoff"] == datetime(2026, 10, 13, 5, 30) for call in store.calls)
    assert {call["tenant_id"] for call in store.calls} == {"platform"}


async def test_batches_until_a_short_batch_and_pauses_between_full_ones() -> None:
    store = _FakeStore(_ages(*[40 + i for i in range(5)], 1))
    report, sleep = await _prune(store, batch_size=2)

    assert [call["limit"] for call in store.calls] == [2, 2, 2]
    assert report.deleted == 5
    assert report.batches == 3
    assert report.capped is False
    assert sleep.await_count == 2
    sleep.assert_awaited_with(0.5)
    assert store.rows == _ages(1)


async def test_exact_multiple_ends_on_an_empty_batch() -> None:
    store = _FakeStore(_ages(40, 41, 42, 43))
    report, sleep = await _prune(store, batch_size=2)

    assert [call["limit"] for call in store.calls] == [2, 2, 2]
    assert report.deleted == 4
    assert report.batches == 3
    assert sleep.await_count == 2


async def test_oldest_rows_go_first() -> None:
    store = _FakeStore(_ages(31, 90, 60))
    report, _ = await _prune(store, batch_size=1, max_rows=1)

    assert report.deleted == 1
    assert sorted(store.rows) == sorted(_ages(31, 60))


async def test_cap_stops_the_run_and_trims_the_last_batch() -> None:
    store = _FakeStore(_ages(*[40 + i for i in range(10)]))
    report, sleep = await _prune(store, batch_size=4, max_rows=6)

    assert [call["limit"] for call in store.calls] == [4, 2]
    assert report.deleted == 6
    assert report.capped is True
    assert len(store.rows) == 4
    # No pause after the batch that reached the cap.
    assert sleep.await_count == 1


async def test_nothing_to_delete_is_one_query_and_no_pause() -> None:
    store = _FakeStore(_ages(1, 2))
    report, sleep = await _prune(store)

    assert report.deleted == 0
    assert report.batches == 1
    assert report.capped is False
    sleep.assert_not_awaited()


async def test_zero_pause_never_sleeps() -> None:
    store = _FakeStore(_ages(40, 41, 42))
    _, sleep = await _prune(store, batch_size=1, pause_seconds=0)
    sleep.assert_not_awaited()


@pytest.mark.parametrize("field", ["batch_size", "max_rows"])
async def test_rejects_non_positive_limits(field: str) -> None:
    with pytest.raises(ValueError):
        await _prune(_FakeStore([]), **{field: 0})


async def test_batch_failure_logs_committed_progress_and_reraises() -> None:
    store = MagicMock()
    store.delete_created_before = AsyncMock(side_effect=[2, RuntimeError("boom")])
    with (
        patch("neura.ingest.retention.logger") as logger,
        pytest.raises(RuntimeError),
    ):
        await _prune(store, batch_size=2)
    assert store.delete_created_before.await_count == 2
    event, *_ = logger.warning.call_args.args
    assert event == "ingest_events.retention.batch_failed"
    assert logger.warning.call_args.kwargs["deleted"] == 2
    assert logger.warning.call_args.kwargs["batches"] == 1


async def test_repository_issues_one_tenant_scoped_bounded_delete() -> None:
    conn = MagicMock()
    conn.execute = AsyncMock(return_value="DELETE 7")
    scope = MagicMock()
    scope.__aenter__ = AsyncMock(return_value=conn)
    scope.__aexit__ = AsyncMock(return_value=False)
    cutoff = datetime(2026, 10, 13, 5, 30)
    repo = IngestEventRepository(MagicMock(dialect="postgres"))

    with patch("neura.ingest.repository.with_tenant", return_value=scope) as with_tenant:
        deleted = await repo.delete_created_before(tenant_id="platform", cutoff=cutoff, limit=5000)

    assert deleted == 7
    with_tenant.assert_called_once()
    assert with_tenant.call_args.args[1] == "platform"
    sql, *args = conn.execute.await_args.args
    assert args == ["platform", cutoff, 5000]
    assert "DELETE FROM ingest_events" in sql
    assert "tenant_id = $1 AND created_at < $2" in sql
    assert "ORDER BY id" in sql
    assert "LIMIT $3" in sql


async def test_repository_without_a_postgres_connection_deletes_nothing() -> None:
    scope = MagicMock()
    scope.__aenter__ = AsyncMock(return_value=None)
    scope.__aexit__ = AsyncMock(return_value=False)
    repo = IngestEventRepository(MagicMock(dialect="postgres"))
    with patch("neura.ingest.repository.with_tenant", return_value=scope):
        assert await repo.delete_created_before(tenant_id="t", cutoff=NOW, limit=10) == 0


async def test_repository_zero_limit_skips_the_database() -> None:
    repo = IngestEventRepository(MagicMock(dialect="postgres"))
    with patch("neura.ingest.repository.with_tenant") as with_tenant:
        assert await repo.delete_created_before(tenant_id="t", cutoff=NOW, limit=0) == 0
    with_tenant.assert_not_called()


def _settings(**overrides: Any) -> Settings:
    return Settings(_env_file=None, GITHUB_WEBHOOK_SECRET="test", **overrides)


def test_settings_defaults() -> None:
    settings = _settings()
    assert settings.INGEST_EVENTS_RETENTION_ENABLED is True
    assert settings.INGEST_EVENTS_RETENTION_DAYS == 30
    assert settings.INGEST_EVENTS_RETENTION_BATCH_SIZE == 5000
    assert settings.INGEST_EVENTS_RETENTION_MAX_ROWS_PER_RUN == 500_000
    assert settings.INGEST_EVENTS_RETENTION_BATCH_PAUSE_SECONDS == 0.5


def test_settings_read_from_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("INGEST_EVENTS_RETENTION_DAYS", "7")
    monkeypatch.setenv("INGEST_EVENTS_RETENTION_BATCH_SIZE", "1000")
    settings = _settings()
    assert settings.INGEST_EVENTS_RETENTION_DAYS == 7
    assert settings.INGEST_EVENTS_RETENTION_BATCH_SIZE == 1000


def test_settings_reject_zero_days() -> None:
    with pytest.raises(ValueError):
        _settings(INGEST_EVENTS_RETENTION_DAYS=0)


async def test_job_disabled_does_nothing() -> None:
    repo = MagicMock()
    repo.delete_created_before = AsyncMock()
    with patch(
        "neura.queue.jobs.ingest_events_retention.get_settings",
        return_value=_settings(INGEST_EVENTS_RETENTION_ENABLED=False),
    ):
        result = await process_ingest_events_retention({"ingest_event_repo": repo})
    assert result == {"status": "disabled"}
    repo.delete_created_before.assert_not_awaited()


async def test_job_without_database_is_unavailable() -> None:
    with patch("neura.queue.jobs.ingest_events_retention.get_settings", return_value=_settings()):
        result = await process_ingest_events_retention({})
    assert result == {"status": "unavailable", "reason": "db_pool_missing"}


async def test_job_runs_the_prune_with_configured_limits() -> None:
    repo = MagicMock()
    repo.delete_created_before = AsyncMock(side_effect=[3, 3, 1])
    settings = _settings(
        INGEST_EVENTS_RETENTION_DAYS=10,
        INGEST_EVENTS_RETENTION_BATCH_SIZE=3,
        INGEST_EVENTS_RETENTION_BATCH_PAUSE_SECONDS=0,
    )
    with patch("neura.queue.jobs.ingest_events_retention.get_settings", return_value=settings):
        result = await process_ingest_events_retention({"ingest_event_repo": repo})

    assert result["status"] == "completed"
    assert result["deleted"] == 7
    assert result["batches"] == 3
    assert result["tenant_id"] == "platform"
    limits = [call.kwargs["limit"] for call in repo.delete_created_before.await_args_list]
    assert limits == [3, 3, 3]
    cutoff = repo.delete_created_before.await_args_list[0].kwargs["cutoff"]
    expected = datetime.now(UTC).replace(tzinfo=None) - timedelta(days=10)
    assert abs((cutoff - expected).total_seconds()) < 60


async def test_job_builds_the_repository_from_the_pool() -> None:
    ctx: dict[str, Any] = {"db_pool": MagicMock(dialect="postgres")}
    with (
        patch("neura.queue.jobs.ingest_events_retention.get_settings", return_value=_settings()),
        patch.object(
            IngestEventRepository, "delete_created_before", AsyncMock(return_value=0)
        ) as delete,
    ):
        result = await process_ingest_events_retention(ctx)
    assert result["deleted"] == 0
    assert isinstance(ctx["ingest_event_repo"], IngestEventRepository)
    delete.assert_awaited_once()


def test_registered_as_daily_quiet_hour_cron() -> None:
    jobs = [job for job in WorkerSettings.cron_jobs if job.name.endswith("retention")]
    assert len(jobs) == 1
    job = jobs[0]
    assert job.coroutine is process_ingest_events_retention
    assert job.hour == {5}
    assert job.minute == {30}
    assert job.run_at_startup is False
    assert job.max_tries == 1
    names = {getattr(f, "coroutine", f).__name__ for f in WorkerSettings.functions}
    assert "process_ingest_events_retention" in names
