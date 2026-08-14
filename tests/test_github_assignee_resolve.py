"""Tests for GitHub assignee → Neura email resolution (orchestrator fan-out)."""

from __future__ import annotations

from typing import Any
from unittest.mock import AsyncMock

import pytest

from neura.agent_orchestrator import fanout as orchestrator_mcp


class _FakeIssueRepo:
    def __init__(self, issue: dict[str, Any] | None) -> None:
        self._issue = issue

    async def get_by_repo_number(self, repo_full_name: str, issue_number: int) -> dict | None:
        assert repo_full_name == "abhirupghosh/neura"
        assert issue_number == 42
        return self._issue


@pytest.mark.asyncio
async def test_resolve_assignee_email_github_ticket(monkeypatch: pytest.MonkeyPatch) -> None:
    issue = {
        "repo_full_name": "abhirupghosh/neura",
        "issue_number": 42,
        "assignees_json": [{"login": "alice-gh"}],
    }
    monkeypatch.setattr(
        orchestrator_mcp,
        "_FANOUT_DEPS_OVERRIDE",
        orchestrator_mcp.FanoutDeps(github_issue_repo=_FakeIssueRepo(issue)),
    )

    class _Conn:
        async def fetchrow(self, *_a: Any, **_k: Any) -> dict[str, str]:
            return {"email": "alice@abhirupghosh.com"}

        async def __aenter__(self) -> _Conn:
            return self

        async def __aexit__(self, *args: object) -> None:
            return None

    class _Pool:
        def acquire(self) -> _Conn:
            return _Conn()

    monkeypatch.setattr(
        "neura.agent_orchestrator.pool.get_pool",
        AsyncMock(return_value=_Pool()),
    )

    email = await orchestrator_mcp._resolve_assignee_email("abhirupghosh/neura#42")
    assert email == "alice@abhirupghosh.com"


@pytest.mark.asyncio
async def test_resolve_assignee_email_skips_linear_shaped_id(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        orchestrator_mcp,
        "_FANOUT_DEPS_OVERRIDE",
        orchestrator_mcp.FanoutDeps(github_issue_repo=_FakeIssueRepo({"assignees_json": []})),
    )
    assert await orchestrator_mcp._resolve_assignee_email("NEURA-123") is None


@pytest.mark.asyncio
async def test_resolve_assignee_email_no_assignees(monkeypatch: pytest.MonkeyPatch) -> None:
    issue = {
        "repo_full_name": "abhirupghosh/neura",
        "issue_number": 42,
        "assignees_json": [],
    }
    monkeypatch.setattr(
        orchestrator_mcp,
        "_FANOUT_DEPS_OVERRIDE",
        orchestrator_mcp.FanoutDeps(github_issue_repo=_FakeIssueRepo(issue)),
    )
    assert await orchestrator_mcp._resolve_assignee_email("abhirupghosh/neura#42") is None


def test_first_github_assignee_login_from_json_string() -> None:
    login = orchestrator_mcp._first_github_assignee_login({"assignees_json": '[{"login": "bob"}]'})
    assert login == "bob"


def test_chat_system_prompt_uses_github_issues_not_linear() -> None:
    from neura.agents.chat_agent import NEURA_SYSTEM_PROMPT

    assert "GitHub Issues" in NEURA_SYSTEM_PROMPT
    assert "owner/repo#number" in NEURA_SYSTEM_PROMPT
    assert "Linear" not in NEURA_SYSTEM_PROMPT or "do not mention or query Linear" in (
        NEURA_SYSTEM_PROMPT
    )
    # Must not steer the model to call Linear tools as primary tracker.
    assert "query Linear directly" not in NEURA_SYSTEM_PROMPT
    assert "NEU-" not in NEURA_SYSTEM_PROMPT
