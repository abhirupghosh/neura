"""Tests for the Linear webhook → flow dispatch seam (Project 015 P1, NEURA-638).

These cover the *activation wiring* added on top of :class:`CodingSessionFlow`:
``neura.server.app._dispatch_linear_flow`` resolves a matching flow via the app
context's ``event_router`` and executes it with a ``flow_context`` carrying
``code_session_repo`` + ``queue_manager``.

The seam is exercised against a *real* ``EventRouter`` / ``FlowRegistry`` holding
a real ``CodingSessionFlow`` (so matching is genuine), with the repo + queue
mocked so no DB / Redis is touched. The two key assertions:

* with ``CODING_HARNESS_ENABLED`` on and an issue assigned to the agent, the
  event routes to ``CodingSessionFlow`` → a pending ``code_sessions`` row is
  created and ``process_coding_session`` is enqueued;
* with the flag off, nothing routes and neither the repo nor the queue is hit.
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock

import pytest

from neura.config import Settings
from neura.events.normalized import NormalizedEvent
from neura.flows import CodingSessionFlow
from neura.router.registry import FlowRegistry
from neura.router.router import EventRouter
from neura.server.app import _dispatch_linear_flow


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


def _ctx(settings: Settings, repo: Any, queue: Any) -> SimpleNamespace:
    """Build a minimal app context with a real router around CodingSessionFlow."""
    registry = FlowRegistry()
    registry.register(CodingSessionFlow(settings=settings))
    return SimpleNamespace(
        event_router=EventRouter(registry=registry),
        code_session_repo=repo,
        queue_manager=queue,
    )


def _issue_event(action: str = "update", **payload: Any) -> NormalizedEvent:
    return NormalizedEvent(
        source="linear",
        event_type="issue",
        action=action,
        issue_id=payload.get("id"),
        payload=payload,
    )


@pytest.fixture
def repo() -> AsyncMock:
    repo = AsyncMock()
    repo.create_session = AsyncMock(return_value={"id": "cs-123"})
    # Phase C: dedup uses get_by_ticket (get_by_linear_issue remains as alias).
    repo.get_by_ticket = AsyncMock(return_value=None)
    repo.get_by_linear_issue = AsyncMock(return_value=None)
    return repo


@pytest.fixture
def queue() -> AsyncMock:
    q = AsyncMock()
    q.enqueue_job = AsyncMock()
    return q


class TestDispatch:
    async def test_assigned_issue_dispatches_coding_session(
        self, repo: AsyncMock, queue: AsyncMock
    ) -> None:
        settings = _settings()
        ctx = _ctx(settings, repo, queue)
        event = _issue_event(
            id="NEU-1",
            title="Add a widget",
            description="Make it blue",
            url="https://linear.app/x/NEU-1",
            assignee={"id": "agent-linear-id"},
        )

        await _dispatch_linear_flow(ctx, event)

        repo.create_session.assert_awaited_once()
        kwargs = repo.create_session.await_args.kwargs
        assert kwargs["trigger_source"] == "linear"
        assert kwargs["status"] == "pending"
        assert kwargs["ticket_id"] == "NEU-1"
        queue.enqueue_job.assert_awaited_once_with(
            "process_coding_session", code_session_id="cs-123"
        )

    async def test_trigger_label_dispatches_coding_session(
        self, repo: AsyncMock, queue: AsyncMock
    ) -> None:
        settings = _settings()
        ctx = _ctx(settings, repo, queue)
        event = _issue_event(id="NEU-2", labels=[{"name": "Neura-Code"}])

        await _dispatch_linear_flow(ctx, event)

        repo.create_session.assert_awaited_once()
        queue.enqueue_job.assert_awaited_once()

    async def test_flag_off_nothing_routes(self, repo: AsyncMock, queue: AsyncMock) -> None:
        settings = _settings(CODING_HARNESS_ENABLED=False)
        ctx = _ctx(settings, repo, queue)
        event = _issue_event(id="NEU-3", assignee={"id": "agent-linear-id"})

        await _dispatch_linear_flow(ctx, event)

        repo.create_session.assert_not_awaited()
        queue.enqueue_job.assert_not_awaited()

    async def test_unrelated_issue_does_not_dispatch(
        self, repo: AsyncMock, queue: AsyncMock
    ) -> None:
        settings = _settings()
        ctx = _ctx(settings, repo, queue)
        event = _issue_event(id="NEU-4", assignee={"id": "someone-else"}, labels=[{"name": "bug"}])

        await _dispatch_linear_flow(ctx, event)

        repo.create_session.assert_not_awaited()
        queue.enqueue_job.assert_not_awaited()

    async def test_missing_ctx_is_noop(self) -> None:
        # Must not raise — the webhook response has already been returned.
        await _dispatch_linear_flow(None, _issue_event(id="NEU-5"))

    async def test_missing_dependencies_is_noop(self, repo: AsyncMock) -> None:
        # Router matches the flow but the queue_manager is absent: skip cleanly.
        settings = _settings()
        registry = FlowRegistry()
        registry.register(CodingSessionFlow(settings=settings))
        ctx = SimpleNamespace(
            event_router=EventRouter(registry=registry),
            code_session_repo=repo,
            queue_manager=None,
        )
        event = _issue_event(id="NEU-6", assignee={"id": "agent-linear-id"})

        await _dispatch_linear_flow(ctx, event)

        repo.create_session.assert_not_awaited()
