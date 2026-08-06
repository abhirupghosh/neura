"""Tests for :class:`CodingSessionFlow` (Project 015 P1 dispatch).

Phase D: Linear matching removed — only GitHub Issues triggers.
"""

from __future__ import annotations

from typing import Any
from unittest.mock import AsyncMock

import pytest

from neura.config import Settings
from neura.events.normalized import NormalizedEvent
from neura.flows import CodingSessionFlow


def _settings(**overrides: Any) -> Settings:
    base: dict[str, Any] = {
        "_env_file": None,
        "GITHUB_WEBHOOK_SECRET": "test-secret",
        "CODING_HARNESS_ENABLED": True,
        "CODING_AGENT_TRIGGER_LABEL": "neura-code",
        "CODING_AGENT_GITHUB_LOGIN": "neura-bot",
        "CODING_HARNESS_DEFAULT_REPO": "abhirupghosh/neura",
    }
    base.update(overrides)
    return Settings(**base)


def _github_issue_event(
    action: str = "labeled",
    *,
    labels: list[Any] | None = None,
    assignees: list[Any] | None = None,
    number: int = 42,
    pr_shaped: bool = False,
) -> NormalizedEvent:
    issue: dict[str, Any] = {
        "number": number,
        "title": "Fix me",
        "body": "details",
        "labels": labels or [],
        "assignees": assignees or [],
        "html_url": f"https://github.com/abhirupghosh/neura/issues/{number}",
    }
    if pr_shaped:
        issue["pull_request"] = {"url": "https://api.github.com/..."}
    payload: dict[str, Any] = {"issue": issue}
    if labels:
        first = labels[0]
        if isinstance(first, dict):
            payload["label"] = first
    return NormalizedEvent(
        source="github",
        event_type="issues",
        action=action,
        repo_owner="abhirupghosh",
        repo_name="neura",
        issue_id=str(number),
        payload=payload,
    )


class TestMatches:
    def test_matches_github_issues_with_label(self) -> None:
        flow = CodingSessionFlow(settings=_settings())
        event = _github_issue_event(labels=[{"name": "neura-code"}])
        assert flow.matches(event) is True

    def test_matches_github_assigned_to_agent(self) -> None:
        flow = CodingSessionFlow(settings=_settings())
        event = _github_issue_event(
            action="assigned",
            assignees=[{"login": "neura-bot"}],
        )
        assert flow.matches(event) is True

    def test_no_match_when_flag_disabled(self) -> None:
        flow = CodingSessionFlow(settings=_settings(CODING_HARNESS_ENABLED=False))
        event = _github_issue_event(labels=[{"name": "neura-code"}])
        assert flow.matches(event) is False

    def test_no_match_for_linear_source(self) -> None:
        flow = CodingSessionFlow(settings=_settings())
        event = NormalizedEvent(
            source="linear",
            event_type="issue",
            action="update",
            payload={"assignee": {"id": "agent-linear-id"}, "labels": [{"name": "neura-code"}]},
        )
        assert flow.matches(event) is False

    def test_no_match_github_pr_shaped_issue(self) -> None:
        flow = CodingSessionFlow(settings=_settings())
        event = _github_issue_event(labels=[{"name": "neura-code"}], pr_shaped=True)
        assert flow.matches(event) is False

    def test_no_match_when_neither_signal_present(self) -> None:
        flow = CodingSessionFlow(settings=_settings())
        event = _github_issue_event(
            assignees=[{"login": "someone-else"}],
            labels=[{"name": "bug"}],
        )
        assert flow.matches(event) is False


class TestExecute:
    @pytest.fixture
    def repo(self) -> AsyncMock:
        repo = AsyncMock()
        repo.create_session = AsyncMock(return_value={"id": "cs-123"})
        repo.get_by_ticket = AsyncMock(return_value=None)
        return repo

    @pytest.fixture
    def queue(self) -> AsyncMock:
        q = AsyncMock()
        q.enqueue_job = AsyncMock()
        return q

    @pytest.mark.asyncio
    async def test_execute_creates_session_and_enqueues(
        self, repo: AsyncMock, queue: AsyncMock
    ) -> None:
        flow = CodingSessionFlow(settings=_settings())
        event = _github_issue_event(labels=[{"name": "neura-code"}])
        result = await flow.execute(
            event,
            {"code_session_repo": repo, "queue_manager": queue},
        )
        assert result.success is True
        repo.create_session.assert_awaited_once()
        kwargs = repo.create_session.await_args.kwargs
        assert kwargs["ticket_id"] == "abhirupghosh/neura#42"
        assert kwargs["trigger_source"] == "github"
        queue.enqueue_job.assert_awaited_once()
        assert queue.enqueue_job.await_args.args[0] == "process_coding_session"
