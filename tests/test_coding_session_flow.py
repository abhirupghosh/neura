"""Tests for :class:`CodingSessionFlow` (Project 015 P1 dispatch).

Covers the trigger gate (``matches``) and the dispatch path (``execute``):

* ``matches`` is closed by default (flag off) and opens only for a Linear
  ``issue`` create/update that is assigned to the configured agent **or**
  carries the configured trigger label (case-insensitive).
* ``execute`` persists a ``status='pending'`` ``code_sessions`` row via the
  injected repo and enqueues ``process_coding_session`` with the new id; missing
  context deps fail gracefully.

The repo + queue are mocked (``AsyncMock``) so no DB / Redis is touched.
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
        "CODING_AGENT_LINEAR_USER_ID": "agent-linear-id",
        "CODING_AGENT_TRIGGER_LABEL": "neura-code",
        "CODING_HARNESS_DEFAULT_REPO": "abhirupghosh/neura",
    }
    base.update(overrides)
    return Settings(**base)


def _issue_event(action: str = "update", **payload: Any) -> NormalizedEvent:
    return NormalizedEvent(
        source="linear",
        event_type="issue",
        action=action,
        issue_id=payload.get("id"),
        payload=payload,
    )


class TestMatches:
    def test_matches_when_assigned_to_agent(self) -> None:
        flow = CodingSessionFlow(settings=_settings())
        event = _issue_event(id="NEU-1", assignee={"id": "agent-linear-id"})
        assert flow.matches(event) is True

    def test_matches_on_trigger_label_case_insensitive(self) -> None:
        flow = CodingSessionFlow(settings=_settings())
        event = _issue_event(id="NEU-1", labels=[{"name": "Neura-Code"}])
        assert flow.matches(event) is True

    def test_matches_on_create_action(self) -> None:
        flow = CodingSessionFlow(settings=_settings())
        event = _issue_event(action="create", id="NEU-1", assignee={"id": "agent-linear-id"})
        assert flow.matches(event) is True

    def test_no_match_when_flag_disabled(self) -> None:
        flow = CodingSessionFlow(settings=_settings(CODING_HARNESS_ENABLED=False))
        event = _issue_event(id="NEU-1", assignee={"id": "agent-linear-id"})
        assert flow.matches(event) is False

    def test_no_match_for_non_linear_source(self) -> None:
        flow = CodingSessionFlow(settings=_settings())
        event = NormalizedEvent(
            source="github",
            event_type="issue",
            action="update",
            payload={"assignee": {"id": "agent-linear-id"}},
        )
        assert flow.matches(event) is False

    def test_no_match_for_unhandled_action(self) -> None:
        flow = CodingSessionFlow(settings=_settings())
        event = _issue_event(action="remove", id="NEU-1", assignee={"id": "agent-linear-id"})
        assert flow.matches(event) is False

    def test_no_match_when_neither_signal_present(self) -> None:
        flow = CodingSessionFlow(settings=_settings())
        event = _issue_event(id="NEU-1", assignee={"id": "someone-else"}, labels=[{"name": "bug"}])
        assert flow.matches(event) is False

    def test_no_match_when_agent_id_unconfigured_and_label_absent(self) -> None:
        flow = CodingSessionFlow(settings=_settings(CODING_AGENT_LINEAR_USER_ID=""))
        event = _issue_event(id="NEU-1", assignee={"id": "agent-linear-id"})
        assert flow.matches(event) is False




    def test_matches_github_issues_with_label(self) -> None:
        flow = CodingSessionFlow(
            settings=_settings(
                CODING_HARNESS_ENABLED=True,
                CODING_AGENT_TRIGGER_LABEL="neura-code",
            )
        )
        event = NormalizedEvent(
            source="github",
            event_type="issues",
            action="labeled",
            repo_owner="abhirupghosh",
            repo_name="neura",
            issue_id="42",
            payload={
                "issue": {
                    "number": 42,
                    "title": "Fix me",
                    "body": "details",
                    "labels": [{"name": "neura-code"}],
                    "html_url": "https://github.com/abhirupghosh/neura/issues/42",
                },
                "label": {"name": "neura-code"},
            },
        )
        assert flow.matches(event) is True

    def test_no_match_github_pr_shaped_issue(self) -> None:
        flow = CodingSessionFlow(
            settings=_settings(
                CODING_HARNESS_ENABLED=True,
                CODING_AGENT_TRIGGER_LABEL="neura-code",
            )
        )
        event = NormalizedEvent(
            source="github",
            event_type="issues",
            action="labeled",
            repo_owner="abhirupghosh",
            repo_name="neura",
            payload={
                "issue": {
                    "number": 9,
                    "pull_request": {"url": "https://api.github.com/..."},
                    "labels": [{"name": "neura-code"}],
                }
            },
        )
        assert flow.matches(event) is False


class TestExecute:
    @pytest.fixture
    def repo(self) -> AsyncMock:
        repo = AsyncMock()
        repo.create_session = AsyncMock(return_value={"id": "cs-123"})
        # No prior session for the issue → dedup does not short-circuit.
        repo.get_by_ticket = AsyncMock(return_value=None)
        return repo

    @pytest.fixture
    def queue(self) -> AsyncMock:
        q = AsyncMock()
        q.enqueue_job = AsyncMock()
        return q

    async def test_execute_creates_pending_session_and_enqueues(
        self, repo: AsyncMock, queue: AsyncMock
    ) -> None:
        flow = CodingSessionFlow(settings=_settings())
        event = _issue_event(
            id="NEU-1",
            title="Add a widget",
            description="Make it blue",
            url="https://linear.app/x/NEU-1",
            assignee={"id": "agent-linear-id"},
        )
        result = await flow.execute(event, {"code_session_repo": repo, "queue_manager": queue})

        assert result.success is True
        assert "cs-123" in result.output

        # Session created as pending, linear-sourced, with the default repo + prompt.
        repo.create_session.assert_awaited_once()
        kwargs = repo.create_session.await_args.kwargs
        assert kwargs["trigger_source"] == "linear"
        assert kwargs["status"] == "pending"
        assert kwargs["repo_full_name"] == "abhirupghosh/neura"
        assert kwargs["ticket_id"] == "NEU-1"
        assert "Add a widget" in kwargs["model_config"]["prompt"]
        assert kwargs["model_config"]["issue_url"] == "https://linear.app/x/NEU-1"

        # Job enqueued with the new session id.
        queue.enqueue_job.assert_awaited_once_with(
            "process_coding_session", code_session_id="cs-123"
        )

    async def test_execute_without_repo_fails(self, queue: AsyncMock) -> None:
        flow = CodingSessionFlow(settings=_settings())
        event = _issue_event(id="NEU-1", assignee={"id": "agent-linear-id"})
        result = await flow.execute(event, {"queue_manager": queue})
        assert result.success is False
        assert "not available" in (result.error or "")
        queue.enqueue_job.assert_not_awaited()

    async def test_execute_without_queue_fails(self, repo: AsyncMock) -> None:
        flow = CodingSessionFlow(settings=_settings())
        event = _issue_event(id="NEU-1", assignee={"id": "agent-linear-id"})
        result = await flow.execute(event, {"code_session_repo": repo})
        assert result.success is False
        repo.create_session.assert_not_awaited()

    async def test_execute_fails_when_create_returns_no_id(self, queue: AsyncMock) -> None:
        repo = AsyncMock()
        repo.create_session = AsyncMock(return_value={})
        repo.get_by_ticket = AsyncMock(return_value=None)
        flow = CodingSessionFlow(settings=_settings())
        event = _issue_event(id="NEU-1", assignee={"id": "agent-linear-id"})
        result = await flow.execute(event, {"code_session_repo": repo, "queue_manager": queue})
        assert result.success is False
        assert "no id" in (result.error or "")
        queue.enqueue_job.assert_not_awaited()

    async def test_execute_dedupes_when_active_session_exists(
        self, repo: AsyncMock, queue: AsyncMock
    ) -> None:
        # An in-flight session for the same issue → skip re-dispatch entirely.
        repo.get_by_ticket = AsyncMock(return_value={"id": "cs-old", "status": "running"})
        flow = CodingSessionFlow(settings=_settings())
        event = _issue_event(id="NEU-1", assignee={"id": "agent-linear-id"})
        result = await flow.execute(event, {"code_session_repo": repo, "queue_manager": queue})
        assert result.success is True
        assert "skipping re-dispatch" in result.output
        repo.create_session.assert_not_awaited()
        queue.enqueue_job.assert_not_awaited()

    async def test_execute_redispatches_when_prior_session_terminal(
        self, repo: AsyncMock, queue: AsyncMock
    ) -> None:
        # A released/failed prior session must NOT block a fresh dispatch.
        repo.get_by_ticket = AsyncMock(return_value={"id": "cs-old", "status": "released"})
        flow = CodingSessionFlow(settings=_settings())
        event = _issue_event(id="NEU-1", assignee={"id": "agent-linear-id"})
        result = await flow.execute(event, {"code_session_repo": repo, "queue_manager": queue})
        assert result.success is True
        repo.create_session.assert_awaited_once()
        queue.enqueue_job.assert_awaited_once()



    async def test_execute_github_stores_canonical_ticket_id(
        self, repo: AsyncMock, queue: AsyncMock
    ) -> None:
        flow = CodingSessionFlow(
            settings=_settings(
                CODING_HARNESS_ENABLED=True,
                CODING_AGENT_TRIGGER_LABEL="neura-code",
            )
        )
        event = NormalizedEvent(
            source="github",
            event_type="issues",
            action="labeled",
            repo_owner="abhirupghosh",
            repo_name="neura",
            sender="octocat",
            issue_id="42",
            payload={
                "issue": {
                    "number": 42,
                    "title": "Fix me",
                    "body": "details",
                    "labels": [{"name": "neura-code"}],
                    "html_url": "https://github.com/abhirupghosh/neura/issues/42",
                }
            },
        )
        result = await flow.execute(
            event, {"code_session_repo": repo, "queue_manager": queue}
        )
        assert result.success is True
        kwargs = repo.create_session.await_args.kwargs
        assert kwargs["ticket_id"] == "abhirupghosh/neura#42"
        assert kwargs["trigger_source"] == "github"
        assert kwargs["repo_full_name"] == "abhirupghosh/neura"


class TestProperties:
    def test_name_and_description(self) -> None:
        flow = CodingSessionFlow(settings=_settings())
        assert flow.name == "coding-session"
        assert "sandbox" in flow.description.lower() or "coding" in flow.description.lower()


class _FakeIntRepoForDispatch:
    """In-memory integration repo for repo-selection tests."""

    def __init__(self, github_repos: list[str], linear_project_id: str = "lp1") -> None:
        self._github_repos = github_repos
        self._linear_project_id = linear_project_id

    async def list_by_type(self, project_id: str, integration_type: str) -> list[dict[str, Any]]:
        import json

        if integration_type != "github":
            return []
        return [
            {
                "id": f"g{i}",
                "project_id": project_id,
                "integration_type": "github",
                "config": json.dumps({"type": "github", "repo_full_name": name, "repo_id": i + 1}),
            }
            for i, name in enumerate(self._github_repos)
        ]

    async def _execute(self, sql: str, params: tuple[Any, ...]) -> list[dict[str, Any]]:
        # Map a linear project id back to its neura project.
        if "config->>'linear_project_id'" in sql and params[1] == self._linear_project_id:
            return [{"project_id": "p1"}]
        return []


class TestRepoSelection:
    """Multi-binding (ADR 0026): which repo a dispatch targets."""

    @pytest.fixture
    def repo(self) -> AsyncMock:
        r = AsyncMock()
        r.create_session = AsyncMock(return_value={"id": "cs-1"})
        r.get_by_ticket = AsyncMock(return_value=None)
        return r

    @pytest.fixture
    def queue(self) -> AsyncMock:
        q = AsyncMock()
        q.enqueue_job = AsyncMock()
        return q

    async def test_explicit_repo_wins(self, repo: AsyncMock, queue: AsyncMock) -> None:
        flow = CodingSessionFlow(settings=_settings())
        event = _issue_event(id="NEU-1", assignee={"id": "agent-linear-id"})
        ctx = {
            "code_session_repo": repo,
            "queue_manager": queue,
            "repo_full_name": "explicit/repo",
        }
        result = await flow.execute(event, ctx)
        assert result.success is True
        assert repo.create_session.await_args.kwargs["repo_full_name"] == "explicit/repo"

    async def test_single_bound_repo_is_used(self, repo: AsyncMock, queue: AsyncMock) -> None:
        flow = CodingSessionFlow(settings=_settings())
        int_repo = _FakeIntRepoForDispatch(["owner/only"])
        event = _issue_event(
            id="NEU-1",
            assignee={"id": "agent-linear-id"},
            project={"id": "lp1"},
        )
        ctx = {
            "code_session_repo": repo,
            "queue_manager": queue,
            "project_repo": AsyncMock(),
            "project_integration_repo": int_repo,
        }
        result = await flow.execute(event, ctx)
        assert result.success is True
        assert repo.create_session.await_args.kwargs["repo_full_name"] == "owner/only"

    async def test_multiple_bound_repos_is_ambiguous(
        self, repo: AsyncMock, queue: AsyncMock
    ) -> None:
        flow = CodingSessionFlow(settings=_settings())
        int_repo = _FakeIntRepoForDispatch(["owner/a", "owner/b"])
        event = _issue_event(
            id="NEU-1",
            assignee={"id": "agent-linear-id"},
            project={"id": "lp1"},
        )
        ctx = {
            "code_session_repo": repo,
            "queue_manager": queue,
            "project_repo": AsyncMock(),
            "project_integration_repo": int_repo,
        }
        result = await flow.execute(event, ctx)
        assert result.success is False
        assert "repo_full_name" in (result.error or "")
        repo.create_session.assert_not_awaited()
        queue.enqueue_job.assert_not_awaited()

    async def test_falls_back_to_default_when_no_project(
        self, repo: AsyncMock, queue: AsyncMock
    ) -> None:
        flow = CodingSessionFlow(settings=_settings())
        # No project on the issue → cannot resolve bindings → default repo.
        event = _issue_event(id="NEU-1", assignee={"id": "agent-linear-id"})
        ctx = {
            "code_session_repo": repo,
            "queue_manager": queue,
            "project_repo": AsyncMock(),
            "project_integration_repo": _FakeIntRepoForDispatch([]),
        }
        result = await flow.execute(event, ctx)
        assert result.success is True
        assert (
            repo.create_session.await_args.kwargs["repo_full_name"] == "abhirupghosh/neura"
        )
