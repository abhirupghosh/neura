"""Tests for ReviewResponseFlow (NEURA-288, NEURA-289)."""

from __future__ import annotations

from unittest.mock import AsyncMock

import pytest

from neura.flows.base import NormalizedEvent
from neura.flows.review_response import (
    ReviewResponseFlow,
    parse_review_intent,
)


def _make_review_event(
    event_type: str = "pull_request_review_comment",
    action: str = "created",
    comment_body: str = "Please fix the naming",
    review_state: str = "",
    comment_id: int = 100,
    file_path: str = "src/main.py",
    diff_hunk: str = "@@ -1,5 +1,5 @@\n-old\n+new",
    pr_number: int = 42,
) -> NormalizedEvent:
    payload: dict = {
        "pull_request": {
            "number": pr_number,
            "head": {"ref": "feature/test", "sha": "abc123"},
        },
        "comment": {
            "id": comment_id,
            "body": comment_body,
            "path": file_path,
            "diff_hunk": diff_hunk,
        },
    }
    if event_type == "pull_request_review":
        payload["review"] = {
            "body": comment_body,
            "state": review_state,
            "user": {"login": "reviewer1"},
        }
    return NormalizedEvent(
        source="github",
        event_type=event_type,
        action=action,
        repo_owner="test-org",
        repo_name="test-repo",
        payload=payload,
    )


# -----------------------------------------------------------------
# Tests: parse_review_intent
# -----------------------------------------------------------------


class TestParseReviewIntent:
    def test_approved_state(self) -> None:
        assert parse_review_intent("LGTM", "approved") == "approve"

    def test_changes_requested_state(self) -> None:
        assert parse_review_intent("Fix this", "changes_requested") == "fix"

    def test_lgtm_body(self) -> None:
        assert parse_review_intent("LGTM, ship it") == "approve"

    def test_fix_body(self) -> None:
        assert parse_review_intent("Please fix the indentation") == "fix"

    def test_nit_body(self) -> None:
        assert parse_review_intent("nit: use snake_case here") == "fix"

    def test_question_body(self) -> None:
        assert parse_review_intent("Why did you choose this approach?") == "question"

    def test_empty_body(self) -> None:
        assert parse_review_intent("") == "acknowledge"

    def test_generic_comment(self) -> None:
        assert parse_review_intent("Interesting approach") == "acknowledge"


# -----------------------------------------------------------------
# Tests: matching
# -----------------------------------------------------------------


class TestMatches:
    def test_matches_review_comment_created(self) -> None:
        flow = ReviewResponseFlow()
        event = _make_review_event()
        assert flow.matches(event) is True

    def test_matches_review_submitted(self) -> None:
        flow = ReviewResponseFlow()
        event = _make_review_event(
            event_type="pull_request_review", action="submitted"
        )
        assert flow.matches(event) is True

    def test_does_not_match_non_github(self) -> None:
        flow = ReviewResponseFlow()
        event = NormalizedEvent(
            source="slack",
            event_type="pull_request_review_comment",
            action="created",
        )
        assert flow.matches(event) is False

    def test_does_not_match_wrong_action(self) -> None:
        flow = ReviewResponseFlow()
        event = _make_review_event(action="deleted")
        assert flow.matches(event) is False


# -----------------------------------------------------------------
# Tests: execute
# -----------------------------------------------------------------


class TestExecute:
    @pytest.fixture()
    def github_mock(self) -> AsyncMock:
        client = AsyncMock()
        client.reply_to_review_comment.return_value = {"id": 200}
        client.post_issue_comment.return_value = {"id": 1}
        return client

    @pytest.fixture()
    def slack_mock(self) -> AsyncMock:
        return AsyncMock()

    async def test_fix_intent_posts_reply(
        self, github_mock: AsyncMock, slack_mock: AsyncMock
    ) -> None:
        flow = ReviewResponseFlow(
            github_client=github_mock,
            slack_client=slack_mock,
        )
        event = _make_review_event(comment_body="Please fix the naming")
        result = await flow.execute(event, {"slack_channel": "C123"})

        assert result.success is True
        github_mock.reply_to_review_comment.assert_awaited_once()
        assert flow.get_review_round("test-org/test-repo#42") == 1

    async def test_approve_intent_acknowledged(
        self, github_mock: AsyncMock, slack_mock: AsyncMock
    ) -> None:
        flow = ReviewResponseFlow(
            github_client=github_mock,
            slack_client=slack_mock,
        )
        event = _make_review_event(
            event_type="pull_request_review",
            action="submitted",
            review_state="approved",
            comment_body="LGTM",
        )
        result = await flow.execute(event, {"slack_channel": "C123"})

        assert result.success is True
        assert "approved" in result.output.lower()

    async def test_question_intent_replies(self, github_mock: AsyncMock) -> None:
        flow = ReviewResponseFlow(github_client=github_mock)
        event = _make_review_event(comment_body="Why this approach?")
        result = await flow.execute(event, {})

        assert result.success is True
        github_mock.reply_to_review_comment.assert_awaited_once()

    async def test_multiple_review_rounds(
        self, github_mock: AsyncMock
    ) -> None:
        flow = ReviewResponseFlow(github_client=github_mock)

        # Round 1
        event1 = _make_review_event(comment_body="Please fix this")
        await flow.execute(event1, {})
        assert flow.get_review_round("test-org/test-repo#42") == 1

        # Round 2
        event2 = _make_review_event(comment_body="Can you also fix that")
        await flow.execute(event2, {})
        assert flow.get_review_round("test-org/test-repo#42") == 2

    async def test_returns_error_when_no_github(self) -> None:
        flow = ReviewResponseFlow()
        event = _make_review_event(comment_body="Please fix")
        result = await flow.execute(event, {})

        assert result.success is False
        assert "GitHubClient" in (result.error or "")

    async def test_no_pr_number_returns_error(self) -> None:
        flow = ReviewResponseFlow(github_client=AsyncMock())
        event = NormalizedEvent(
            source="github",
            event_type="pull_request_review_comment",
            action="created",
            repo_owner="o",
            repo_name="r",
            payload={"comment": {"body": "fix"}, "pull_request": {}},
        )
        result = await flow.execute(event, {})
        assert result.success is False
        assert "PR number" in (result.error or "")
