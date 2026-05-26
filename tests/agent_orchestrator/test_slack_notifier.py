"""Unit tests for :mod:`neura.agent_orchestrator.slack_notifier`.

Validates the non-raising contract + the 60s coalescing window. The
Slack client is mocked end-to-end via :class:`AsyncMock` so we can
assert on the exact ``post_blocks`` calls without hitting Slack.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any
from unittest.mock import AsyncMock, MagicMock

from neura.agent_orchestrator.models import TicketProgress
from neura.agent_orchestrator.slack_notifier import (
    SlackDmResult,
    post_claim_dm,
    post_progress_dm,
    post_release_dm,
)

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _make_slack_client(
    *,
    lookup_user: str | None = "U_assignee",
    open_dm: str | None = "D_channel",
    post_response: dict[str, Any] | None = None,
    post_exc: Exception | None = None,
) -> Any:
    client = MagicMock(name="SlackClient")
    client.lookup_user_by_email = AsyncMock(return_value=lookup_user)
    client.open_dm = AsyncMock(return_value=open_dm)
    if post_exc is not None:
        client.post_blocks = AsyncMock(side_effect=post_exc)
    else:
        client.post_blocks = AsyncMock(
            return_value=post_response or {"ok": True, "ts": "1700000000.000100"}
        )
    return client


def _make_progress_repo(recent: TicketProgress | None) -> Any:
    repo = MagicMock(name="TicketProgressRepository")
    repo.find_recent_slack_thread = AsyncMock(return_value=recent)
    return repo


# ---------------------------------------------------------------------------
# post_progress_dm
# ---------------------------------------------------------------------------


class TestProgressDM:
    async def test_no_slack_client_skips(self) -> None:
        result = await post_progress_dm(
            linear_issue_id="NEU-1",
            assignee_email="a@x.io",
            summary="hi",
            claim_token=None,
            slack_client=None,
        )
        assert result.status == "skipped"
        assert result.reason == "no_slack_client"

    async def test_empty_email_skips(self) -> None:
        client = _make_slack_client()
        result = await post_progress_dm(
            linear_issue_id="NEU-1",
            assignee_email="",
            summary="hi",
            claim_token=None,
            slack_client=client,
        )
        assert result.status == "skipped"
        assert result.reason == "no_assignee_email"
        client.post_blocks.assert_not_awaited()

    async def test_user_not_found_skips(self) -> None:
        client = _make_slack_client(lookup_user=None)
        result = await post_progress_dm(
            linear_issue_id="NEU-1",
            assignee_email="missing@x.io",
            summary="hi",
            claim_token=None,
            slack_client=client,
        )
        assert result.status == "skipped"
        assert result.reason == "slack_user_not_found"

    async def test_dm_open_failed_skips(self) -> None:
        client = _make_slack_client(open_dm=None)
        result = await post_progress_dm(
            linear_issue_id="NEU-1",
            assignee_email="x@y.io",
            summary="hi",
            claim_token=None,
            slack_client=client,
        )
        assert result.status == "skipped"
        assert result.reason == "dm_open_failed"

    async def test_happy_path_starts_new_thread(self) -> None:
        client = _make_slack_client(post_response={"ok": True, "ts": "1700000000.123456"})
        repo = _make_progress_repo(recent=None)
        result = await post_progress_dm(
            linear_issue_id="NEU-1",
            assignee_email="x@y.io",
            summary="Phase 3 wired",
            claim_token="cccccccc-aaaa-bbbb-dddd-eeeeeeeeeeee",
            slack_client=client,
            progress_repo=repo,
        )
        assert result.status == "ok"
        assert result.channel == "D_channel"
        assert result.thread_ts == "1700000000.123456"
        assert result.coalesced is False
        # post_blocks was called *without* thread_ts when starting fresh.
        call = client.post_blocks.await_args
        assert call.kwargs["thread_ts"] is None
        assert call.kwargs["channel"] == "D_channel"

    async def test_coalesces_within_window(self) -> None:
        existing = TicketProgress(
            id="11111111-1111-1111-1111-111111111111",
            claim_token="cccccccc-aaaa-bbbb-dddd-eeeeeeeeeeee",
            linear_issue_id="NEU-1",
            agent_user_id="22222222-2222-2222-2222-222222222222",
            summary="prior",
            created_at=datetime.now(UTC),
            slack_thread_ts="1700000000.111111",
            slack_channel="D_channel",
            mirrored_to_slack=True,
        )
        client = _make_slack_client(post_response={"ok": True, "ts": "1700000000.222222"})
        repo = _make_progress_repo(recent=existing)
        result = await post_progress_dm(
            linear_issue_id="NEU-1",
            assignee_email="x@y.io",
            summary="follow-up",
            claim_token="cccccccc-aaaa-bbbb-dddd-eeeeeeeeeeee",
            slack_client=client,
            progress_repo=repo,
        )
        assert result.status == "ok"
        assert result.coalesced is True
        # Persisted ts is the *parent* thread, not the reply's ts.
        assert result.thread_ts == "1700000000.111111"
        # post_blocks was called WITH thread_ts.
        call = client.post_blocks.await_args
        assert call.kwargs["thread_ts"] == "1700000000.111111"

    async def test_post_blocks_exception_returns_failed(self) -> None:
        client = _make_slack_client(post_exc=RuntimeError("slack 503"))
        repo = _make_progress_repo(recent=None)
        result = await post_progress_dm(
            linear_issue_id="NEU-1",
            assignee_email="x@y.io",
            summary="x",
            claim_token=None,
            slack_client=client,
            progress_repo=repo,
        )
        assert result.status == "failed"
        assert result.reason == "post_failed"
        assert result.channel == "D_channel"

    async def test_coalesce_lookup_failure_falls_back_to_fresh(self) -> None:
        repo = MagicMock(name="TicketProgressRepository")
        repo.find_recent_slack_thread = AsyncMock(side_effect=RuntimeError("db down"))
        client = _make_slack_client(post_response={"ok": True, "ts": "1700000000.333333"})
        result = await post_progress_dm(
            linear_issue_id="NEU-1",
            assignee_email="x@y.io",
            summary="x",
            claim_token=None,
            slack_client=client,
            progress_repo=repo,
        )
        assert result.status == "ok"
        assert result.coalesced is False
        assert result.thread_ts == "1700000000.333333"


# ---------------------------------------------------------------------------
# post_claim_dm + post_release_dm
# ---------------------------------------------------------------------------


class TestClaimReleaseDM:
    async def test_claim_dm_happy(self) -> None:
        client = _make_slack_client(post_response={"ok": True, "ts": "1700000000.999"})
        result = await post_claim_dm(
            linear_issue_id="NEU-1",
            assignee_email="x@y.io",
            ttl_seconds=1800,
            agent_label="pepper",
            slack_client=client,
        )
        assert result.status == "ok"
        assert result.coalesced is False
        # Claim DMs never coalesce (no thread_ts).
        assert client.post_blocks.await_args.kwargs["thread_ts"] is None

    async def test_claim_dm_no_client_skips(self) -> None:
        result = await post_claim_dm(
            linear_issue_id="NEU-1",
            assignee_email="x@y.io",
            ttl_seconds=1800,
            slack_client=None,
        )
        assert result.status == "skipped"

    async def test_release_dm_happy(self) -> None:
        client = _make_slack_client(post_response={"ok": True, "ts": "1700000000.888"})
        result = await post_release_dm(
            linear_issue_id="NEU-1",
            assignee_email="x@y.io",
            reason="workflow_terminal",
            slack_client=client,
        )
        assert result.status == "ok"
        assert client.post_blocks.await_args.kwargs["thread_ts"] is None

    async def test_release_dm_no_client_skips(self) -> None:
        result = await post_release_dm(
            linear_issue_id="NEU-1",
            assignee_email="x@y.io",
            reason="manual_release",
            slack_client=None,
        )
        assert result.status == "skipped"


# ---------------------------------------------------------------------------
# Result shape
# ---------------------------------------------------------------------------


def test_slack_dm_result_default_shape() -> None:
    r = SlackDmResult(status="ok")
    assert r.status == "ok"
    assert r.coalesced is False
    assert r.channel is None
    assert r.thread_ts is None
