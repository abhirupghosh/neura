"""Tests for PRTracker (NEURA-291)."""

from __future__ import annotations

from unittest.mock import AsyncMock

from neura.github.pr_tracker import PRState, PRTracker, TrackedPR

# -----------------------------------------------------------------
# Tests: track / untrack
# -----------------------------------------------------------------


class TestTrackPr:
    def test_track_creates_record(self) -> None:
        tracker = PRTracker()
        pr = tracker.track_pr("org", "repo", 1, "session-1")

        assert isinstance(pr, TrackedPR)
        assert pr.pr_key == "org/repo#1"
        assert pr.session_id == "session-1"
        assert pr.state == PRState.OPEN

    def test_get_tracked(self) -> None:
        tracker = PRTracker()
        tracker.track_pr("org", "repo", 1, "s1")

        result = tracker.get_tracked("org", "repo", 1)
        assert result is not None
        assert result.pr_number == 1

    def test_get_tracked_returns_none_for_untracked(self) -> None:
        tracker = PRTracker()
        assert tracker.get_tracked("org", "repo", 999) is None

    def test_list_tracked(self) -> None:
        tracker = PRTracker()
        tracker.track_pr("org", "repo", 1, "s1")
        tracker.track_pr("org", "repo", 2, "s2")

        assert len(tracker.list_tracked()) == 2

    def test_untrack(self) -> None:
        tracker = PRTracker()
        tracker.track_pr("org", "repo", 1, "s1")
        assert tracker.untrack("org", "repo", 1) is True
        assert tracker.get_tracked("org", "repo", 1) is None

    def test_untrack_nonexistent(self) -> None:
        tracker = PRTracker()
        assert tracker.untrack("org", "repo", 999) is False

    def test_get_tracked_by_session(self) -> None:
        tracker = PRTracker()
        tracker.track_pr("org", "repo", 1, "session-x")
        tracker.track_pr("org", "repo", 2, "session-x")
        tracker.track_pr("org", "repo", 3, "session-y")

        results = tracker.get_tracked_by_session("session-x")
        assert len(results) == 2


# -----------------------------------------------------------------
# Tests: on_check_update
# -----------------------------------------------------------------


class TestOnCheckUpdate:
    async def test_updates_ci_status_success(self) -> None:
        tracker = PRTracker()
        tracker.track_pr("org", "repo", 1, "s1")

        pr = await tracker.on_check_update("org", "repo", 1, "success")
        assert pr is not None
        assert pr.state == PRState.CI_PASSING
        assert pr.ci_status == "success"

    async def test_updates_ci_status_failure(self) -> None:
        tracker = PRTracker()
        tracker.track_pr("org", "repo", 1, "s1")

        pr = await tracker.on_check_update("org", "repo", 1, "failure")
        assert pr is not None
        assert pr.state == PRState.CI_FAILING

    async def test_updates_ci_status_pending(self) -> None:
        tracker = PRTracker()
        tracker.track_pr("org", "repo", 1, "s1")

        pr = await tracker.on_check_update("org", "repo", 1, "pending")
        assert pr is not None
        assert pr.state == PRState.CI_PENDING

    async def test_returns_none_for_untracked(self) -> None:
        tracker = PRTracker()
        result = await tracker.on_check_update("org", "repo", 999, "success")
        assert result is None

    async def test_notifies_slack_on_status_change(self) -> None:
        slack = AsyncMock()
        tracker = PRTracker(slack_client=slack)
        tracker.track_pr("org", "repo", 1, "s1")

        await tracker.on_check_update("org", "repo", 1, "success")
        slack.post_message.assert_awaited_once()


# -----------------------------------------------------------------
# Tests: on_review
# -----------------------------------------------------------------


class TestOnReview:
    async def test_approved_review(self) -> None:
        tracker = PRTracker()
        tracker.track_pr("org", "repo", 1, "s1")

        review = {"state": "APPROVED", "user": {"login": "alice"}}
        pr = await tracker.on_review("org", "repo", 1, review)

        assert pr is not None
        assert pr.state == PRState.APPROVED
        assert len(pr.reviews) == 1

    async def test_changes_requested(self) -> None:
        tracker = PRTracker()
        tracker.track_pr("org", "repo", 1, "s1")

        review = {"state": "CHANGES_REQUESTED", "user": {"login": "bob"}}
        pr = await tracker.on_review("org", "repo", 1, review)

        assert pr is not None
        assert pr.state == PRState.CHANGES_REQUESTED

    async def test_returns_none_for_untracked(self) -> None:
        tracker = PRTracker()
        review = {"state": "APPROVED", "user": {"login": "alice"}}
        result = await tracker.on_review("org", "repo", 999, review)
        assert result is None

    async def test_notifies_slack_on_review(self) -> None:
        slack = AsyncMock()
        tracker = PRTracker(slack_client=slack)
        tracker.track_pr("org", "repo", 1, "s1")

        review = {"state": "APPROVED", "user": {"login": "alice"}}
        await tracker.on_review("org", "repo", 1, review)
        slack.post_message.assert_awaited_once()


# -----------------------------------------------------------------
# Tests: notify_slack
# -----------------------------------------------------------------


class TestNotifySlack:
    async def test_posts_message(self) -> None:
        slack = AsyncMock()
        tracker = PRTracker(slack_client=slack)
        await tracker.notify_slack("C123", "Hello")
        slack.post_message.assert_awaited_once_with(channel="C123", text="Hello")

    async def test_handles_no_client(self) -> None:
        tracker = PRTracker()
        # Should not raise
        await tracker.notify_slack("C123", "Hello")

    async def test_handles_slack_error(self) -> None:
        slack = AsyncMock()
        slack.post_message.side_effect = RuntimeError("Slack down")
        tracker = PRTracker(slack_client=slack)
        # Should not raise
        await tracker.notify_slack("C123", "Hello")
