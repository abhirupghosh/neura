"""Tests for the website-inquiry PostHog snapshot arq job (project 030)."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

import pytest

from neura.config import get_settings
from neura.integrations.posthog.client import (
    PostHogAuthError,
    PostHogError,
    PostHogRateLimitError,
)
from neura.queue.jobs import website_inquiry_snapshots as job


class _StubRepo:
    def __init__(self, rows: list[dict[str, Any]]) -> None:
        self._rows = rows
        self.updates: list[dict[str, Any]] = []

    async def list_pending_for_snapshot(self, **kwargs: Any) -> list[dict[str, Any]]:
        self.list_kwargs = kwargs
        return list(self._rows)

    async def set_posthog_snapshot(self, inquiry_id: str, **kwargs: Any) -> None:
        self.updates.append({"id": inquiry_id, **kwargs})


class _StubClient:
    def __init__(self, *, error: Exception | None = None) -> None:
        self.error = error
        self.closed = False
        self.person_calls: list[str] = []

    async def fetch_person_events(self, distinct_id: str, **_: Any) -> list[dict[str, Any]]:
        self.person_calls.append(distinct_id)
        if self.error is not None:
            raise self.error
        return [{"event": "$pageview", "pathname": "/book-a-demo"}]

    async def fetch_session_events(self, session_id: str, **_: Any) -> list[dict[str, Any]]:
        return [{"event": "$pageview", "session_id": session_id}]

    async def session_recording_exists(self, session_id: str, **_: Any) -> bool:
        return True

    async def close(self) -> None:
        self.closed = True


@pytest.fixture(autouse=True)
def _clear_settings_cache():
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


@pytest.fixture
def _posthog_configured(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("GITHUB_WEBHOOK_SECRET", "test-secret")
    monkeypatch.setenv("POSTHOG_PERSONAL_API_KEY", "phx_test")
    monkeypatch.setenv("POSTHOG_PROJECT_ID", "12345")
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


def _wire(monkeypatch: pytest.MonkeyPatch, repo: _StubRepo, client: _StubClient) -> None:
    monkeypatch.setattr(
        "neura.db.repositories.website_inquiry_repo.WebsiteInquiryRepository",
        lambda _pool: repo,
    )
    monkeypatch.setattr(job, "_build_client", lambda _settings: client)


def _row(inquiry_id: str, context: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": inquiry_id,
        "context": context,
        "received_at": datetime(2026, 8, 9, 12, 0, tzinfo=UTC),
    }


@pytest.mark.asyncio
async def test_no_op_when_posthog_key_missing(monkeypatch: pytest.MonkeyPatch) -> None:
    """Rows are left pending so enabling the key later back-fills them."""
    monkeypatch.setenv("GITHUB_WEBHOOK_SECRET", "test-secret")
    monkeypatch.setenv("POSTHOG_PERSONAL_API_KEY", "")
    get_settings.cache_clear()

    result = await job.process_website_inquiry_snapshots({"db_pool": object()})
    assert result == {"status": "disabled", "reason": "posthog_key_missing"}


@pytest.mark.asyncio
async def test_unavailable_without_db_pool(_posthog_configured) -> None:
    result = await job.process_website_inquiry_snapshots({})
    assert result["status"] == "unavailable"


@pytest.mark.asyncio
async def test_writes_snapshot_done(_posthog_configured, monkeypatch: pytest.MonkeyPatch) -> None:
    repo = _StubRepo(
        [
            _row(
                "row-1",
                {"posthogDistinctId": "abc123", "posthogSessionId": "sess-1"},
            )
        ]
    )
    client = _StubClient()
    _wire(monkeypatch, repo, client)

    result = await job.process_website_inquiry_snapshots({"db_pool": object()})

    assert result["done"] == 1
    update = repo.updates[0]
    assert update["processing_status"] == "snapshot_done"
    assert update["snapshot"]["distinctId"] == "abc123"
    assert update["snapshot"]["hasSessionRecording"] is True
    assert update["snapshot"]["personEventCount"] == 1
    assert client.closed is True


@pytest.mark.asyncio
async def test_skips_row_without_distinct_id(
    _posthog_configured, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = _StubRepo([_row("row-1", {"pagePath": "/book-a-demo"})])
    client = _StubClient()
    _wire(monkeypatch, repo, client)

    result = await job.process_website_inquiry_snapshots({"db_pool": object()})

    assert result["skipped"] == 1
    assert repo.updates[0]["processing_status"] == "snapshot_skipped"
    assert client.person_calls == []


@pytest.mark.asyncio
async def test_unsafe_session_id_still_pulls_person_history(
    _posthog_configured, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = _StubRepo(
        [_row("row-1", {"posthogDistinctId": "abc123", "posthogSessionId": "bad id'"})]
    )
    client = _StubClient()
    _wire(monkeypatch, repo, client)

    result = await job.process_website_inquiry_snapshots({"db_pool": object()})

    assert result["done"] == 1
    snapshot = repo.updates[0]["snapshot"]
    assert snapshot["sessionId"] is None
    assert snapshot["sessionEvents"] == []


@pytest.mark.asyncio
async def test_marks_failed_on_terminal_4xx(
    _posthog_configured, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A non-auth 4xx is about this row — retrying cannot help."""
    repo = _StubRepo([_row("row-1", {"posthogDistinctId": "abc123"})])
    client = _StubClient(error=PostHogError("bad query", status_code=400))
    _wire(monkeypatch, repo, client)

    result = await job.process_website_inquiry_snapshots({"db_pool": object()})

    assert result["failed"] == 1
    assert repo.updates[0]["processing_status"] == "snapshot_failed"


@pytest.mark.asyncio
async def test_marks_failed_on_bad_token_value_error(
    _posthog_configured, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = _StubRepo([_row("row-1", {"posthogDistinctId": "abc123"})])
    client = _StubClient(error=ValueError("distinct_id is not a safe PostHog token"))
    _wire(monkeypatch, repo, client)

    result = await job.process_website_inquiry_snapshots({"db_pool": object()})

    assert result["failed"] == 1
    assert repo.updates[0]["processing_status"] == "snapshot_failed"


@pytest.mark.asyncio
async def test_rate_limit_leaves_row_pending(
    _posthog_configured, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A 429 is retryable — burning the row to failed would lose the data."""
    repo = _StubRepo([_row("row-1", {"posthogDistinctId": "abc123"})])
    client = _StubClient(error=PostHogRateLimitError(retry_after=120))
    _wire(monkeypatch, repo, client)

    result = await job.process_website_inquiry_snapshots({"db_pool": object()})

    assert result["rate_limited"] == 1
    assert repo.updates == []


@pytest.mark.asyncio
async def test_server_error_leaves_row_pending(
    _posthog_configured, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A PostHog 5xx says nothing about this row.

    The client does not retry 5xx, and ``list_pending_for_snapshot``
    only re-selects ``pending`` rows — so stamping ``snapshot_failed``
    here would make a PostHog incident permanently destroy enrichment
    for every lead that happened to be in the queue.
    """
    repo = _StubRepo([_row("row-1", {"posthogDistinctId": "abc123"})])
    client = _StubClient(error=PostHogError("upstream boom", status_code=503))
    _wire(monkeypatch, repo, client)

    result = await job.process_website_inquiry_snapshots({"db_pool": object()})

    assert result["transient_error"] == 1
    assert result["failed"] == 0
    assert repo.updates == [], "a 5xx must not write a terminal status"


@pytest.mark.asyncio
async def test_transport_error_leaves_row_pending(
    _posthog_configured, monkeypatch: pytest.MonkeyPatch
) -> None:
    """status_code == 0 is a transport failure, not a row property."""
    repo = _StubRepo([_row("row-1", {"posthogDistinctId": "abc123"})])
    client = _StubClient(error=PostHogError("connect timeout", status_code=0))
    _wire(monkeypatch, repo, client)

    result = await job.process_website_inquiry_snapshots({"db_pool": object()})

    assert result["transient_error"] == 1
    assert repo.updates == []


@pytest.mark.asyncio
async def test_auth_error_leaves_every_row_pending(
    _posthog_configured, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A rotated/wrong key is a config fault — fixing it must back-fill."""
    repo = _StubRepo(
        [
            _row("row-1", {"posthogDistinctId": "abc123"}),
            _row("row-2", {"posthogDistinctId": "def456"}),
        ]
    )
    client = _StubClient(error=PostHogAuthError())
    _wire(monkeypatch, repo, client)

    result = await job.process_website_inquiry_snapshots({"db_pool": object()})

    assert result["auth_error"] is True
    assert result["failed"] == 0
    assert repo.updates == []
    assert client.person_calls == ["abc123"], "the tick must stop at the first auth failure"


@pytest.mark.asyncio
async def test_settle_window_is_passed_to_the_repo(
    _posthog_configured, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = _StubRepo([])
    client = _StubClient()
    _wire(monkeypatch, repo, client)

    await job.process_website_inquiry_snapshots({"db_pool": object()}, settle_minutes=30)

    assert repo.list_kwargs["older_than"].total_seconds() == 30 * 60
