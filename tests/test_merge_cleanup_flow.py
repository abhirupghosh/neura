"""Tests for MergeCleanupFlow (NEURA-290)."""

from __future__ import annotations

from unittest.mock import AsyncMock

import pytest

from neura.flows.base import NormalizedEvent
from neura.flows.merge_cleanup import MergeCleanupFlow


def _make_check_event(
    event_type: str = "check_suite",
    action: str = "completed",
    pr_number: int = 42,
) -> NormalizedEvent:
    prs = [{"number": pr_number}]
    payload: dict = {}
    if event_type == "check_suite":
        payload["check_suite"] = {"pull_requests": prs, "conclusion": "success"}
    elif event_type == "check_run":
        payload["check_run"] = {"pull_requests": prs, "conclusion": "success"}
    return NormalizedEvent(
        source="github",
        event_type=event_type,
        action=action,
        repo_owner="test-org",
        repo_name="test-repo",
        payload=payload,
    )


def _make_review_event(
    review_state: str = "approved",
    pr_number: int = 42,
) -> NormalizedEvent:
    return NormalizedEvent(
        source="github",
        event_type="pull_request_review",
        action="submitted",
        repo_owner="test-org",
        repo_name="test-repo",
        payload={
            "review": {"state": review_state, "user": {"login": "reviewer1"}},
            "pull_request": {"number": pr_number},
        },
    )


# -----------------------------------------------------------------
# Tests: matching
# -----------------------------------------------------------------


class TestMatches:
    def test_matches_check_suite_completed(self) -> None:
        flow = MergeCleanupFlow()
        assert flow.matches(_make_check_event()) is True

    def test_matches_check_run_completed(self) -> None:
        flow = MergeCleanupFlow()
        assert flow.matches(_make_check_event(event_type="check_run")) is True

    def test_matches_approved_review(self) -> None:
        flow = MergeCleanupFlow()
        assert flow.matches(_make_review_event()) is True

    def test_does_not_match_changes_requested(self) -> None:
        flow = MergeCleanupFlow()
        assert flow.matches(_make_review_event(review_state="changes_requested")) is False

    def test_does_not_match_non_github(self) -> None:
        flow = MergeCleanupFlow()
        event = NormalizedEvent(
            source="slack", event_type="check_suite", action="completed"
        )
        assert flow.matches(event) is False


# -----------------------------------------------------------------
# Tests: execute
# -----------------------------------------------------------------


class TestExecute:
    @pytest.fixture()
    def github_mock(self) -> AsyncMock:
        client = AsyncMock()
        client.get_pr_status.return_value = {
            "state": "open",
            "head": {"ref": "neura/task-abc", "sha": "sha123"},
            "base": {"ref": "main"},
            "html_url": "https://github.com/test-org/test-repo/pull/42",
            "mergeable": True,
        }
        client.get_combined_status.return_value = {"state": "success"}
        client.get_pr_reviews.return_value = [
            {"state": "APPROVED", "user": {"login": "alice"}},
        ]
        client.merge_pull_request.return_value = {"merged": True, "sha": "def456"}
        return client

    @pytest.fixture()
    def slack_mock(self) -> AsyncMock:
        return AsyncMock()

    async def test_merges_approved_pr(
        self, github_mock: AsyncMock, slack_mock: AsyncMock
    ) -> None:
        flow = MergeCleanupFlow(
            github_client=github_mock, slack_client=slack_mock
        )
        event = _make_check_event()
        result = await flow.execute(event, {"slack_channel": "C123"})

        assert result.success is True
        assert "merged" in result.output.lower()
        github_mock.merge_pull_request.assert_awaited_once()

    async def test_skips_closed_pr(self, github_mock: AsyncMock) -> None:
        github_mock.get_pr_status.return_value["state"] = "closed"
        flow = MergeCleanupFlow(github_client=github_mock)
        event = _make_check_event()
        result = await flow.execute(event, {})

        assert result.success is True
        assert "not open" in result.output
        github_mock.merge_pull_request.assert_not_awaited()

    async def test_refuses_protected_branch(self, github_mock: AsyncMock) -> None:
        github_mock.get_pr_status.return_value["head"]["ref"] = "main"
        flow = MergeCleanupFlow(github_client=github_mock)
        event = _make_check_event()
        result = await flow.execute(event, {})

        assert result.success is False
        assert "protected" in (result.error or "")

    async def test_blocks_when_ci_failing(self, github_mock: AsyncMock) -> None:
        github_mock.get_combined_status.return_value = {"state": "failure"}
        flow = MergeCleanupFlow(github_client=github_mock)
        event = _make_check_event()
        result = await flow.execute(event, {})

        assert result.success is False
        assert "not passing" in (result.error or "")

    async def test_blocks_without_approval(self, github_mock: AsyncMock) -> None:
        github_mock.get_pr_reviews.return_value = [
            {"state": "COMMENTED", "user": {"login": "bob"}},
        ]
        flow = MergeCleanupFlow(github_client=github_mock)
        event = _make_check_event()
        result = await flow.execute(event, {})

        assert result.success is False
        assert "approved review" in (result.error or "")

    async def test_blocks_on_merge_conflict(self, github_mock: AsyncMock) -> None:
        github_mock.get_pr_status.return_value["mergeable"] = False
        flow = MergeCleanupFlow(github_client=github_mock)
        event = _make_check_event()
        result = await flow.execute(event, {})

        assert result.success is False
        assert "merge conflicts" in (result.error or "")

    async def test_posts_slack_notification(
        self, github_mock: AsyncMock, slack_mock: AsyncMock
    ) -> None:
        flow = MergeCleanupFlow(
            github_client=github_mock, slack_client=slack_mock
        )
        event = _make_check_event()
        await flow.execute(event, {"slack_channel": "C123"})

        slack_mock.post_message.assert_awaited_once()

    async def test_no_github_returns_error(self) -> None:
        flow = MergeCleanupFlow()
        event = _make_check_event()
        result = await flow.execute(event, {})

        assert result.success is False
        assert "GitHubClient" in (result.error or "")

    async def test_extract_pr_from_check_run(self) -> None:
        flow = MergeCleanupFlow(github_client=AsyncMock())
        event = _make_check_event(event_type="check_run")
        pr_number = flow._extract_pr_number(event)
        assert pr_number == 42
