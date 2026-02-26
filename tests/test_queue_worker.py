"""Tests for arq worker settings and the process_webhook_event job."""

from __future__ import annotations

from dataclasses import asdict
from unittest.mock import patch

import pytest

from runners.queue.worker import MAX_RETRIES, WorkerSettings, process_webhook_event
from runners.server.adapters.github import NormalizedEvent


def _make_event_dict(**overrides: object) -> dict:
    event = NormalizedEvent(
        source="github",
        event_type="pull_request",
        action="opened",
        repo="owner/repo",
        pr_number=7,
        sender="author",
    )
    d = asdict(event)
    d.update(overrides)
    return d


# ------------------------------------------------------------------
# WorkerSettings
# ------------------------------------------------------------------


class TestWorkerSettings:
    def test_functions_registered(self) -> None:
        assert process_webhook_event in WorkerSettings.functions

    def test_max_tries(self) -> None:
        assert WorkerSettings.max_tries == MAX_RETRIES

    def test_max_jobs(self) -> None:
        assert WorkerSettings.max_jobs == 10

    def test_job_timeout(self) -> None:
        assert WorkerSettings.job_timeout == 300


# ------------------------------------------------------------------
# process_webhook_event
# ------------------------------------------------------------------


class TestProcessWebhookEvent:
    async def test_returns_processed_status(self) -> None:
        ctx = {"job_id": "abc-123", "job_try": 1}
        event_dict = _make_event_dict()
        result = await process_webhook_event(ctx, _event=event_dict)

        assert result["status"] == "processed"
        assert result["event_type"] == "pull_request"
        assert result["pr"] == 7

    async def test_handles_missing_pr(self) -> None:
        ctx = {"job_id": "def-456", "job_try": 1}
        event_dict = _make_event_dict(pr_number=None)
        result = await process_webhook_event(ctx, _event=event_dict)

        assert result["status"] == "processed"
        assert result["pr"] is None

    async def test_retry_count_logged(self) -> None:
        ctx = {"job_id": "retry-job", "job_try": 3}
        event_dict = _make_event_dict()
        # Should not raise; retry_count will be 2
        result = await process_webhook_event(ctx, _event=event_dict)
        assert result["status"] == "processed"

    async def test_unknown_job_id_defaults(self) -> None:
        ctx = {}  # missing job_id and job_try
        event_dict = _make_event_dict()
        result = await process_webhook_event(ctx, _event=event_dict)
        assert result["status"] == "processed"
