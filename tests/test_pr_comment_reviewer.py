"""Tests for the PR Comment Reviewer flow."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, patch

import pytest

from neura.agents.base import AgentResult
from neura.flows.base import NormalizedEvent
from neura.flows.pr_comment_reviewer import (
    PRCommentReviewerFlow,
    _build_prompt,
)

# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

FIXTURES_DIR = Path(__file__).parent / "fixtures"


@pytest.fixture
def pr_comment_payload() -> dict[str, Any]:
    """Load the sample issue_comment webhook payload."""
    with (FIXTURES_DIR / "github_pr_comment.json").open() as f:
        return json.load(f)


@pytest.fixture
def review_comment_payload() -> dict[str, Any]:
    """Build a sample pull_request_review_comment payload."""
    return {
        "action": "created",
        "comment": {
            "id": 99999,
            "body": "What about edge cases here?",
            "user": {"login": "reviewer"},
        },
        "pull_request": {
            "number": 7,
            "title": "Fix edge cases",
            "head": {"ref": "fix/edge-cases"},
            "user": {"login": "author"},
        },
        "repository": {
            "full_name": "test-owner/test-repo",
            "name": "test-repo",
            "owner": {"login": "test-owner"},
        },
        "sender": {"login": "reviewer"},
    }


def _make_event(
    event_type: str = "issue_comment",
    action: str = "created",
    payload: dict[str, Any] | None = None,
    source: str = "github",
) -> NormalizedEvent:
    return NormalizedEvent(
        source=source,
        event_type=event_type,
        action=action,
        repo_owner="test-owner",
        repo_name="test-repo",
        payload=payload or {},
    )


def _make_agent_result(
    success: bool = True,
    output: str = "Looks good, minor nit on line 42.",
    error: str | None = None,
) -> AgentResult:
    return AgentResult(
        output=output,
        exit_code=0 if success else 1,
        duration_seconds=2.5,
        backend="claude-cli",
        error=error,
    )


@pytest.fixture
def mock_github() -> AsyncMock:
    """Mock GitHubClient."""
    client = AsyncMock()
    client.get_pr_diff = AsyncMock(return_value="diff --git a/foo.py b/foo.py\n+added line")
    client.get_pr_files = AsyncMock(return_value=[{"filename": "foo.py", "status": "modified"}])
    client.post_issue_comment = AsyncMock(return_value={"id": 1})
    return client


@pytest.fixture
def mock_queue() -> AsyncMock:
    """Mock QueueManager."""
    q = AsyncMock()
    q.acquire_pr_lock = AsyncMock(return_value=True)
    q.release_pr_lock = AsyncMock()
    return q


@pytest.fixture
def mock_lifecycle() -> AsyncMock:
    """Mock AgentLifecycleManager."""
    lm = AsyncMock()
    lm.spawn = AsyncMock(return_value=("agent-abc123", _make_agent_result()))
    return lm


@pytest.fixture
def flow(
    mock_github: AsyncMock, mock_queue: AsyncMock, mock_lifecycle: AsyncMock
) -> PRCommentReviewerFlow:
    """Create a PRCommentReviewerFlow with mocked dependencies."""
    return PRCommentReviewerFlow(
        github_client=mock_github,
        queue_manager=mock_queue,
        lifecycle_manager=mock_lifecycle,
    )


# ---------------------------------------------------------------------------
# matches()
# ---------------------------------------------------------------------------


class TestMatches:
    def test_matches_issue_comment_on_pr(self, pr_comment_payload: dict) -> None:
        flow = PRCommentReviewerFlow()
        event = _make_event(
            event_type="issue_comment",
            action="created",
            payload=pr_comment_payload,
        )
        assert flow.matches(event) is True

    def test_matches_review_comment(self, review_comment_payload: dict) -> None:
        flow = PRCommentReviewerFlow()
        event = _make_event(
            event_type="pull_request_review_comment",
            action="created",
            payload=review_comment_payload,
        )
        assert flow.matches(event) is True

    def test_no_match_issue_comment_not_on_pr(self) -> None:
        flow = PRCommentReviewerFlow()
        # issue_comment without pull_request key in issue
        payload = {
            "action": "created",
            "comment": {"body": "hello"},
            "issue": {"number": 10},
        }
        event = _make_event(event_type="issue_comment", action="created", payload=payload)
        assert flow.matches(event) is False

    def test_no_match_non_created_action(self, pr_comment_payload: dict) -> None:
        flow = PRCommentReviewerFlow()
        event = _make_event(
            event_type="issue_comment",
            action="deleted",
            payload=pr_comment_payload,
        )
        assert flow.matches(event) is False

    def test_no_match_pull_request_event(self) -> None:
        flow = PRCommentReviewerFlow()
        event = _make_event(event_type="pull_request", action="opened")
        assert flow.matches(event) is False

    def test_no_match_push_event(self) -> None:
        flow = PRCommentReviewerFlow()
        event = _make_event(event_type="push", action="created")
        assert flow.matches(event) is False

    def test_no_match_non_github_source(self, pr_comment_payload: dict) -> None:
        flow = PRCommentReviewerFlow()
        event = _make_event(
            event_type="issue_comment",
            action="created",
            payload=pr_comment_payload,
            source="linear",
        )
        assert flow.matches(event) is False

    def test_no_match_review_comment_edited(self, review_comment_payload: dict) -> None:
        flow = PRCommentReviewerFlow()
        event = _make_event(
            event_type="pull_request_review_comment",
            action="edited",
            payload=review_comment_payload,
        )
        assert flow.matches(event) is False


# ---------------------------------------------------------------------------
# execute() — happy path
# ---------------------------------------------------------------------------


class TestExecuteHappyPath:
    async def test_happy_path_posts_comment(
        self,
        flow: PRCommentReviewerFlow,
        mock_github: AsyncMock,
        mock_queue: AsyncMock,
        mock_lifecycle: AsyncMock,
        pr_comment_payload: dict,
    ) -> None:
        event = _make_event(
            event_type="issue_comment",
            action="created",
            payload=pr_comment_payload,
        )
        result = await flow.execute(event, {"working_dir": Path("/tmp/work")})

        assert result.success is True
        assert result.error is None
        mock_github.get_pr_diff.assert_called_once_with("test-owner", "test-repo", 42)
        mock_github.get_pr_files.assert_called_once_with("test-owner", "test-repo", 42)
        mock_github.post_issue_comment.assert_called_once()
        mock_queue.acquire_pr_lock.assert_called_once()
        mock_queue.release_pr_lock.assert_called_once()
        mock_lifecycle.spawn.assert_called_once()

    async def test_happy_path_with_review_comment(
        self,
        flow: PRCommentReviewerFlow,
        mock_github: AsyncMock,
        review_comment_payload: dict,
    ) -> None:
        event = _make_event(
            event_type="pull_request_review_comment",
            action="created",
            payload=review_comment_payload,
        )
        result = await flow.execute(event, {"working_dir": Path("/tmp/work")})

        assert result.success is True
        mock_github.get_pr_diff.assert_called_once_with("test-owner", "test-repo", 7)

    async def test_result_includes_formatted_output(
        self,
        flow: PRCommentReviewerFlow,
        pr_comment_payload: dict,
    ) -> None:
        event = _make_event(
            event_type="issue_comment",
            action="created",
            payload=pr_comment_payload,
        )
        result = await flow.execute(event, {"working_dir": Path("/tmp/work")})

        assert "Code Review" in result.output
        assert result.duration_seconds > 0


# ---------------------------------------------------------------------------
# execute() — agent failure
# ---------------------------------------------------------------------------


class TestExecuteAgentFailure:
    async def test_agent_failure_posts_error_comment(
        self,
        mock_github: AsyncMock,
        mock_queue: AsyncMock,
        pr_comment_payload: dict,
    ) -> None:
        mock_lifecycle = AsyncMock()
        mock_lifecycle.spawn = AsyncMock(
            return_value=("agent-fail", _make_agent_result(success=False, error="Agent crashed"))
        )
        flow = PRCommentReviewerFlow(
            github_client=mock_github,
            queue_manager=mock_queue,
            lifecycle_manager=mock_lifecycle,
        )
        event = _make_event(
            event_type="issue_comment",
            action="created",
            payload=pr_comment_payload,
        )
        result = await flow.execute(event, {"working_dir": Path("/tmp/work")})

        assert result.success is False
        assert result.error == "Agent crashed"
        # Error comment should still be posted
        mock_github.post_issue_comment.assert_called_once()
        posted_body = mock_github.post_issue_comment.call_args[0][3]
        assert "Error" in posted_body


# ---------------------------------------------------------------------------
# execute() — error handling and cleanup
# ---------------------------------------------------------------------------


class TestExecuteErrorHandling:
    async def test_cleans_up_worktree_on_error(
        self,
        mock_github: AsyncMock,
        mock_queue: AsyncMock,
        pr_comment_payload: dict,
    ) -> None:
        """When the agent spawn raises, the worktree should still be cleaned up."""
        mock_lifecycle = AsyncMock()
        mock_lifecycle.spawn = AsyncMock(side_effect=RuntimeError("spawn explosion"))

        mock_repo_mgr = AsyncMock()
        bare_path = Path("/tmp/bare/test-repo.git")
        mock_repo_mgr.ensure_clone = AsyncMock(return_value=bare_path)
        mock_repo_mgr.fetch_latest = AsyncMock()

        mock_wt_path = Path("/tmp/worktrees/pr-42-abc12345")

        flow = PRCommentReviewerFlow(
            github_client=mock_github,
            queue_manager=mock_queue,
            repo_manager=mock_repo_mgr,
            lifecycle_manager=mock_lifecycle,
        )

        with patch("neura.flows.pr_comment_reviewer.WorktreeManager") as mock_wt_cls:
            mock_wt = AsyncMock()
            mock_wt.create_worktree = AsyncMock(
                return_value={
                    "worktree_path": mock_wt_path,
                    "branch": "fix/pr-42",
                    "base_commit": "abc123",
                    "base_branch": "main",
                }
            )
            mock_wt.remove_worktree = AsyncMock()
            mock_wt_cls.return_value = mock_wt

            event = _make_event(
                event_type="issue_comment",
                action="created",
                payload=pr_comment_payload,
            )
            result = await flow.execute(event, {})

        assert result.success is False
        assert "spawn explosion" in result.error
        mock_wt.remove_worktree.assert_called_once_with(mock_wt_path)

    async def test_posts_error_comment_on_exception(
        self,
        mock_github: AsyncMock,
        mock_queue: AsyncMock,
        pr_comment_payload: dict,
    ) -> None:
        mock_github.get_pr_diff = AsyncMock(side_effect=RuntimeError("API down"))
        flow = PRCommentReviewerFlow(
            github_client=mock_github,
            queue_manager=mock_queue,
        )
        event = _make_event(
            event_type="issue_comment",
            action="created",
            payload=pr_comment_payload,
        )
        result = await flow.execute(event, {})

        assert result.success is False
        assert "API down" in result.error
        # Error comment should be posted
        mock_github.post_issue_comment.assert_called_once()

    async def test_pr_lock_released_on_error(
        self,
        mock_github: AsyncMock,
        mock_queue: AsyncMock,
        pr_comment_payload: dict,
    ) -> None:
        mock_github.get_pr_diff = AsyncMock(side_effect=RuntimeError("boom"))
        flow = PRCommentReviewerFlow(
            github_client=mock_github,
            queue_manager=mock_queue,
        )
        event = _make_event(
            event_type="issue_comment",
            action="created",
            payload=pr_comment_payload,
        )
        await flow.execute(event, {})

        mock_queue.acquire_pr_lock.assert_called_once()
        mock_queue.release_pr_lock.assert_called_once()

    async def test_pr_lock_released_on_success(
        self,
        flow: PRCommentReviewerFlow,
        mock_queue: AsyncMock,
        pr_comment_payload: dict,
    ) -> None:
        event = _make_event(
            event_type="issue_comment",
            action="created",
            payload=pr_comment_payload,
        )
        await flow.execute(event, {"working_dir": Path("/tmp/work")})

        mock_queue.acquire_pr_lock.assert_called_once_with("test-owner/test-repo#42")
        mock_queue.release_pr_lock.assert_called_once_with("test-owner/test-repo#42")

    async def test_lock_busy_returns_error(
        self,
        mock_github: AsyncMock,
        pr_comment_payload: dict,
    ) -> None:
        mock_queue = AsyncMock()
        mock_queue.acquire_pr_lock = AsyncMock(return_value=False)
        flow = PRCommentReviewerFlow(
            github_client=mock_github,
            queue_manager=mock_queue,
        )
        event = _make_event(
            event_type="issue_comment",
            action="created",
            payload=pr_comment_payload,
        )
        result = await flow.execute(event, {})

        assert result.success is False
        assert "already being processed" in result.error
        # Lock should not be released since we never acquired it
        mock_queue.release_pr_lock.assert_not_called()

    async def test_no_pr_number_returns_error(self) -> None:
        flow = PRCommentReviewerFlow(github_client=AsyncMock())
        event = _make_event(
            event_type="issue_comment",
            action="created",
            payload={"comment": {"body": "hi"}, "issue": {"pull_request": {}}},
        )
        result = await flow.execute(event, {})

        assert result.success is False
        assert "PR number" in result.error


# ---------------------------------------------------------------------------
# execute() — no lifecycle manager
# ---------------------------------------------------------------------------


class TestExecuteNoLifecycle:
    async def test_works_without_lifecycle_manager(
        self,
        mock_github: AsyncMock,
        mock_queue: AsyncMock,
        pr_comment_payload: dict,
    ) -> None:
        flow = PRCommentReviewerFlow(
            github_client=mock_github,
            queue_manager=mock_queue,
        )
        event = _make_event(
            event_type="issue_comment",
            action="created",
            payload=pr_comment_payload,
        )
        result = await flow.execute(event, {})

        assert result.success is True
        mock_github.post_issue_comment.assert_called_once()


# ---------------------------------------------------------------------------
# _build_prompt
# ---------------------------------------------------------------------------


class TestBuildPrompt:
    def test_includes_comment_and_diff(self) -> None:
        prompt = _build_prompt(
            comment_body="Please review this",
            diff="+ new line",
            changed_files=[{"filename": "app.py"}],
        )
        assert "Please review this" in prompt
        assert "+ new line" in prompt
        assert "app.py" in prompt

    def test_empty_files_list(self) -> None:
        prompt = _build_prompt("review", "diff", [])
        assert "## Changed Files" in prompt


# ---------------------------------------------------------------------------
# Flow properties
# ---------------------------------------------------------------------------


class TestFlowProperties:
    def test_name(self) -> None:
        assert PRCommentReviewerFlow().name == "pr-comment-reviewer"

    def test_description(self) -> None:
        assert "PR" in PRCommentReviewerFlow().description
