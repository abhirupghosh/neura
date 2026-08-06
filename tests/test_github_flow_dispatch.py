"""Tests for GitHub Issues → EventRouter / CodingSessionFlow dispatch.

Phase D removed Linear webhooks; assign/label hand-off must run from
``POST /webhook/github`` via ``_dispatch_github_flow``.
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest

from neura.events.normalized import NormalizedEvent
from neura.server.app import _dispatch_github_flow


def _issues_event(
    *,
    action: str = "labeled",
    labels: list[dict[str, str]] | None = None,
    assignees: list[dict[str, str]] | None = None,
) -> NormalizedEvent:
    issue: dict[str, Any] = {
        "number": 42,
        "title": "Fix me",
        "body": "details",
        "labels": labels or [],
        "assignees": assignees or [],
        "html_url": "https://github.com/abhirupghosh/neura/issues/42",
    }
    payload: dict[str, Any] = {"issue": issue}
    if labels:
        payload["label"] = labels[0]
    return NormalizedEvent(
        source="github",
        event_type="issues",
        action=action,
        repo_owner="abhirupghosh",
        repo_name="neura",
        issue_id="42",
        payload=payload,
    )


@pytest.mark.asyncio
async def test_dispatch_github_flow_executes_matching_flow() -> None:
    flow = MagicMock()
    flow.name = "coding-session"
    flow.execute = AsyncMock(
        return_value=SimpleNamespace(success=True, duration_seconds=0.01, error=None)
    )
    router = MagicMock()
    router.route = MagicMock(return_value=flow)

    code_session_repo = object()
    queue_manager = object()
    ctx = SimpleNamespace(
        event_router=router,
        code_session_repo=code_session_repo,
        queue_manager=queue_manager,
        project_repo=None,
        project_integration_repo=None,
    )
    event = _issues_event(labels=[{"name": "neura-code"}])

    await _dispatch_github_flow(ctx, event)

    router.route.assert_called_once_with(event)
    flow.execute.assert_awaited_once()
    args, _kwargs = flow.execute.await_args
    assert args[0] is event
    assert args[1]["code_session_repo"] is code_session_repo
    assert args[1]["queue_manager"] is queue_manager


@pytest.mark.asyncio
async def test_dispatch_github_flow_no_match_is_noop() -> None:
    router = MagicMock()
    router.route = MagicMock(return_value=None)
    ctx = SimpleNamespace(
        event_router=router,
        code_session_repo=object(),
        queue_manager=object(),
    )
    await _dispatch_github_flow(ctx, _issues_event())
    router.route.assert_called_once()


@pytest.mark.asyncio
async def test_dispatch_github_flow_missing_deps_skips_execute() -> None:
    flow = MagicMock()
    flow.name = "coding-session"
    flow.execute = AsyncMock()
    router = MagicMock()
    router.route = MagicMock(return_value=flow)
    ctx = SimpleNamespace(
        event_router=router,
        code_session_repo=None,
        queue_manager=None,
    )
    await _dispatch_github_flow(ctx, _issues_event())
    flow.execute.assert_not_called()


@pytest.mark.asyncio
async def test_dispatch_github_flow_none_ctx_is_noop() -> None:
    await _dispatch_github_flow(None, _issues_event())
