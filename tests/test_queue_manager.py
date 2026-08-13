"""Tests for QueueManager with mocked Redis/arq."""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from neura.events.normalized import NormalizedEvent
from neura.queue.manager import DEDUP_TTL_SECONDS, PR_LOCK_TTL_SECONDS, QueueManager


def _make_event(**overrides: object) -> NormalizedEvent:
    defaults = {
        "source": "github",
        "event_type": "pull_request",
        "action": "opened",
        "repo_owner": "owner",
        "repo_name": "repo",
        "pr_number": 42,
        "sender": "user1",
    }
    defaults.update(overrides)
    return NormalizedEvent(**defaults)


@pytest.fixture
def mock_pool() -> AsyncMock:
    pool = AsyncMock()
    # enqueue_job returns an object with a job_id attribute
    job = MagicMock()
    job.job_id = "test-job-id"
    pool.enqueue_job.return_value = job
    return pool


@pytest.fixture
def manager(mock_pool: AsyncMock) -> QueueManager:
    return QueueManager(pool=mock_pool)


# ------------------------------------------------------------------
# Enqueue
# ------------------------------------------------------------------


class TestEnqueue:
    async def test_enqueue_calls_pool(self, manager: QueueManager, mock_pool: AsyncMock) -> None:
        event = _make_event()
        job_id = await manager.enqueue("process_webhook_event", event)

        assert job_id == "test-job-id"
        mock_pool.enqueue_job.assert_awaited_once()
        call_args = mock_pool.enqueue_job.call_args
        assert call_args[0][0] == "process_webhook_event"

    async def test_enqueue_serialises_event(
        self, manager: QueueManager, mock_pool: AsyncMock
    ) -> None:
        event = _make_event()
        await manager.enqueue("process_webhook_event", event)

        call_kwargs = mock_pool.enqueue_job.call_args[1]
        assert call_kwargs["_event"]["repo_owner"] == "owner"
        assert call_kwargs["_event"]["repo_name"] == "repo"
        assert call_kwargs["_event"]["pr_number"] == 42

    async def test_enqueue_returns_uuid_on_none_job(self, mock_pool: AsyncMock) -> None:
        mock_pool.enqueue_job.return_value = None
        mgr = QueueManager(pool=mock_pool)
        event = _make_event()
        job_id = await mgr.enqueue("process_webhook_event", event)
        # Should return a valid UUID string even when job is None
        assert isinstance(job_id, str)
        assert len(job_id) > 0

    async def test_enqueue_job_returns_none_when_arq_rejects(
        self, manager: QueueManager, mock_pool: AsyncMock
    ) -> None:
        mock_pool.enqueue_job.return_value = None
        job_id = await manager.enqueue_job(
            "process_evidence_github_comment",
            job_id="stable-id",
            repo="acme/widgets",
        )
        assert job_id is None


# ------------------------------------------------------------------
# Deduplication
# ------------------------------------------------------------------


class TestDeduplication:
    async def test_not_duplicate_when_key_missing(
        self, manager: QueueManager, mock_pool: AsyncMock
    ) -> None:
        mock_pool.get.return_value = None
        event = _make_event()
        assert await manager.is_duplicate(event) is False

    async def test_duplicate_when_key_exists(
        self, manager: QueueManager, mock_pool: AsyncMock
    ) -> None:
        mock_pool.get.return_value = b"1"
        event = _make_event()
        assert await manager.is_duplicate(event) is True

    async def test_mark_seen_sets_key_with_ttl(
        self, manager: QueueManager, mock_pool: AsyncMock
    ) -> None:
        event = _make_event()
        await manager.mark_seen(event)

        mock_pool.set.assert_awaited_once()
        call_args = mock_pool.set.call_args
        key = call_args[0][0]
        assert "dedup:" in key
        assert "owner/repo" in key
        assert "42" in key
        assert call_args[1]["px"] == DEDUP_TTL_SECONDS * 1000

    async def test_mark_seen_custom_ttl(self, manager: QueueManager, mock_pool: AsyncMock) -> None:
        event = _make_event()
        await manager.mark_seen(event, ttl=60)

        call_kwargs = mock_pool.set.call_args[1]
        assert call_kwargs["px"] == 60_000

    async def test_dedup_key_varies_by_event_type(self, manager: QueueManager) -> None:
        e1 = _make_event(event_type="pull_request", action="opened")
        e2 = _make_event(event_type="issue_comment", action="created")
        assert manager._dedup_key(e1) != manager._dedup_key(e2)


# ------------------------------------------------------------------
# PR Lock
# ------------------------------------------------------------------


class TestPRLock:
    async def test_acquire_success(self, manager: QueueManager, mock_pool: AsyncMock) -> None:
        mock_pool.set.return_value = True
        result = await manager.acquire_pr_lock("owner/repo#42")

        assert result is True
        call_args = mock_pool.set.call_args
        assert call_args[0][0] == "prlock:owner/repo#42"
        assert call_args[1]["nx"] is True
        assert call_args[1]["px"] == PR_LOCK_TTL_SECONDS * 1000

    async def test_acquire_failure(self, manager: QueueManager, mock_pool: AsyncMock) -> None:
        mock_pool.set.return_value = None
        result = await manager.acquire_pr_lock("owner/repo#42")
        assert result is False

    async def test_release(self, manager: QueueManager, mock_pool: AsyncMock) -> None:
        await manager.release_pr_lock("owner/repo#42")
        mock_pool.delete.assert_awaited_once_with("prlock:owner/repo#42")


# ------------------------------------------------------------------
# Pool lifecycle
# ------------------------------------------------------------------


class TestPoolLifecycle:
    @patch("neura.queue.manager.create_pool", new_callable=AsyncMock)
    @patch("neura.queue.manager.get_settings")
    async def test_lazy_pool_creation(
        self, mock_settings: MagicMock, mock_create_pool: AsyncMock
    ) -> None:
        mock_settings.return_value.REDIS_URL = "redis://localhost:6379"
        fake_pool = AsyncMock()
        fake_pool.get.return_value = None
        mock_create_pool.return_value = fake_pool

        mgr = QueueManager()  # no pool injected
        event = _make_event()
        await mgr.is_duplicate(event)

        mock_create_pool.assert_awaited_once()

    async def test_close(self, manager: QueueManager, mock_pool: AsyncMock) -> None:
        await manager.close()
        mock_pool.aclose.assert_awaited_once()
        # After close, pool is None
        assert manager._pool is None
