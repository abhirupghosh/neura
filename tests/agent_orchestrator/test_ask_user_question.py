"""Tests for the ``ask_user_question`` + ``wait_for_answer`` MCP tools (NEU-5).

These tests run against the live test Postgres (gated by
:func:`conftest.requires_pg`) and inject a dummy ``ctx`` because
FastMCP only supplies a real :class:`Context` over an in-flight RPC.
The dummy mirrors the surface area used by the tools
(``report_progress``).
"""

from __future__ import annotations

import asyncio
import contextlib
import uuid
from collections.abc import AsyncIterator, Iterator
from typing import Any

import asyncpg
import pytest
import pytest_asyncio

from neura.agent_orchestrator import orchestrator_mcp, question_waiter
from neura.agent_orchestrator import pool as agent_workbench_pool
from neura.server import mcp_auth

from .conftest import requires_pg

pytestmark = requires_pg


_USER_A = str(uuid.UUID("44444444-4444-4444-4444-444444444444"))


@pytest.fixture()
def user_a_scope() -> Iterator[dict[str, Any]]:
    scope: dict[str, Any] = {
        mcp_auth.SCOPE_KEY_AUTH: {
            "kind": "user",
            "client_id": f"user:{_USER_A}",
            "user_id": _USER_A,
            "email": "ask-user@abhirupghosh.com",
        }
    }
    token = mcp_auth.current_scope_var.set(scope)
    yield scope
    with contextlib.suppress(ValueError):
        mcp_auth.current_scope_var.reset(token)


@pytest_asyncio.fixture()
async def patched_pool(
    monkeypatch: pytest.MonkeyPatch, pg_pool: asyncpg.Pool
) -> AsyncIterator[asyncpg.Pool]:
    async def _fake_get_pool() -> asyncpg.Pool:
        return pg_pool

    monkeypatch.setattr(orchestrator_mcp, "get_pool", _fake_get_pool)
    monkeypatch.setattr(agent_workbench_pool, "_pool", pg_pool)
    # Clear any leaked in-process waiter state between tests.
    question_waiter._reset_for_tests()
    # Disable Slack fan-out so the tools don't try to call out.
    monkeypatch.setattr(orchestrator_mcp, "_FANOUT_DEPS_OVERRIDE", orchestrator_mcp.FanoutDeps())
    # Force a short keep-alive interval so tests are fast.
    monkeypatch.setenv("MCP_KEEPALIVE_INTERVAL_SECONDS", "0.01")
    monkeypatch.delenv("MCP_LONG_POLL_DISABLED", raising=False)
    yield pg_pool
    question_waiter._reset_for_tests()


@pytest.fixture()
def mcp(patched_pool: Any) -> Any:
    return orchestrator_mcp._build_mcp()


def _get_tool_fn(mcp: Any, name: str) -> Any:
    for tool in mcp._tool_manager.list_tools():
        if tool.name == name:
            return tool.fn
    raise AssertionError(f"tool not registered: {name}")


class _StubContext:
    """Stand-in for FastMCP's Context with the surface area the tools use."""

    def __init__(self) -> None:
        self.progress_calls: list[float] = []

    async def report_progress(
        self, progress: float, total: float | None = None, message: str | None = None
    ) -> None:
        self.progress_calls.append(progress)

    @property
    def request_context(self) -> Any:
        return self


# ===========================================================================
# Registration / schema
# ===========================================================================


class TestToolRegistration:
    def test_ask_user_question_registered(self, mcp: Any) -> None:
        names = {t.name for t in mcp._tool_manager.list_tools()}
        assert "ask_user_question" in names
        assert "wait_for_answer" in names

    def test_instructions_mention_new_tools(self) -> None:
        instructions = orchestrator_mcp._INSTRUCTIONS
        assert "ask_user_question" in instructions
        assert "wait_for_answer" in instructions


# ===========================================================================
# Happy path: blocking tool → Slack endpoint resolves → tool returns
# ===========================================================================


class TestAskUserQuestionHappyPath:
    async def test_blocks_then_resolves(self, mcp: Any, user_a_scope: Any) -> None:
        """``ask_user_question`` blocks until the waiter event fires."""
        fn = _get_tool_fn(mcp, "ask_user_question")
        ctx = _StubContext()
        pool = await orchestrator_mcp.get_pool()

        async def _resolver_loop() -> None:
            await asyncio.sleep(0.05)
            async with pool.acquire() as conn:
                row = await conn.fetchrow(
                    "SELECT question_id FROM agent_orchestrator.ticket_question "
                    "WHERE linear_issue_id = $1",
                    "NEU-AUQ-1",
                )
            assert row is not None
            qid = str(row["question_id"])
            question_waiter.resolve(
                qid,
                {
                    "answer": "shipit",
                    "answered_at": "2026-05-26T00:00:00+00:00",
                    "answered_by": _USER_A,
                },
            )

        resolver = asyncio.create_task(_resolver_loop())
        result = await fn(
            linear_issue_id="NEU-AUQ-1",
            prompt="Should we ship?",
            ctx=ctx,
        )
        await resolver
        assert "error" not in result, result
        assert result["answer"] == "shipit"
        assert result["answered_by"] == _USER_A

    async def test_short_poll_fallback(
        self, mcp: Any, user_a_scope: Any, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """With MCP_LONG_POLL_DISABLED=true, tool returns question_id only."""
        monkeypatch.setenv("MCP_LONG_POLL_DISABLED", "true")
        fn = _get_tool_fn(mcp, "ask_user_question")
        result = await fn(
            linear_issue_id="NEU-AUQ-2",
            prompt="Need clarification",
            ctx=_StubContext(),
        )
        assert "error" not in result, result
        assert result["wait_with"] == "wait_for_answer"
        assert "question_id" in result


# ===========================================================================
# Client disconnect path
# ===========================================================================


class TestClientDisconnect:
    async def test_disconnect_releases_row(self, mcp: Any, user_a_scope: Any) -> None:
        """A client disconnect cancels the wait and marks the row released."""
        fn = _get_tool_fn(mcp, "ask_user_question")

        class _DisconnectingCtx(_StubContext):
            def __init__(self) -> None:
                super().__init__()
                self._ticks = 0

            async def report_progress(  # type: ignore[override]
                self,
                progress: float,
                total: float | None = None,
                message: str | None = None,
            ) -> None:
                self._ticks += 1

        ctx = _DisconnectingCtx()
        # Drive a disconnect by monkeypatching the helper's predicate.
        # The tool's internal ``_is_disconnected`` checks request_context;
        # we trigger a true disconnect by cancelling the task after a
        # short delay.
        task = asyncio.create_task(
            fn(linear_issue_id="NEU-AUQ-DISC", prompt="Will you abandon me?", ctx=ctx)
        )
        await asyncio.sleep(0.05)
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task

        # Look up the row to confirm it was released with the right reason.
        pool = await orchestrator_mcp.get_pool()
        async with pool.acquire() as conn:
            row = await conn.fetchrow(
                "SELECT released_reason FROM agent_orchestrator.ticket_question "
                "WHERE linear_issue_id = $1",
                "NEU-AUQ-DISC",
            )
        assert row is not None
        assert row["released_reason"] == "client_disconnect"


# ===========================================================================
# wait_for_answer
# ===========================================================================


class TestWaitForAnswer:
    async def test_idempotent_cached_answer(self, mcp: Any, user_a_scope: Any) -> None:
        """Re-calling wait_for_answer on an answered question returns cached."""
        ask = _get_tool_fn(mcp, "ask_user_question")
        wait = _get_tool_fn(mcp, "wait_for_answer")

        # Start ask_user_question and immediately resolve it.
        async def _resolve_first() -> None:
            await asyncio.sleep(0.02)
            pool = await orchestrator_mcp.get_pool()
            async with pool.acquire() as conn:
                row = await conn.fetchrow(
                    "SELECT question_id FROM agent_orchestrator.ticket_question "
                    "WHERE linear_issue_id = $1",
                    "NEU-WFA-1",
                )
            qid = str(row["question_id"])
            question_waiter.resolve(
                qid,
                {
                    "answer": "first-answer",
                    "answered_at": "2026-05-26T00:00:00+00:00",
                    "answered_by": _USER_A,
                },
            )
            # Also persist the answer to the DB so wait_for_answer's
            # idempotent path sees it.
            async with pool.acquire() as conn:
                await conn.execute(
                    "UPDATE agent_orchestrator.ticket_question "
                    "SET answer = $2, answered_at = now(), "
                    "answered_by_user_id = $3::uuid "
                    "WHERE question_id = $1::uuid",
                    qid,
                    "first-answer",
                    _USER_A,
                )

        resolver = asyncio.create_task(_resolve_first())
        result = await ask(
            linear_issue_id="NEU-WFA-1",
            prompt="What's the answer?",
            ctx=_StubContext(),
        )
        await resolver
        assert result["answer"] == "first-answer"

        # Find the question_id and call wait_for_answer.
        pool = await orchestrator_mcp.get_pool()
        async with pool.acquire() as conn:
            row = await conn.fetchrow(
                "SELECT question_id FROM agent_orchestrator.ticket_question "
                "WHERE linear_issue_id = $1",
                "NEU-WFA-1",
            )
        qid = str(row["question_id"])
        cached = await wait(question_id=qid, ctx=_StubContext(), max_wait_seconds=5)
        assert cached["answer"] == "first-answer"

    async def test_timeout_returns_status_timeout(self, mcp: Any, user_a_scope: Any) -> None:
        """wait_for_answer returns {'status': 'timeout'} when no answer arrives."""
        ask = _get_tool_fn(mcp, "ask_user_question")
        wait = _get_tool_fn(mcp, "wait_for_answer")

        # Kick off ask, then cancel so a question row exists unanswered.
        task = asyncio.create_task(
            ask(
                linear_issue_id="NEU-WFA-2",
                prompt="Will time out",
                ctx=_StubContext(),
            )
        )
        await asyncio.sleep(0.05)
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task

        # The cancel released the question — wait_for_answer should still
        # find the row but not the answer. Re-issue the question via the
        # repo to land an unanswered row instead.
        pool = await orchestrator_mcp.get_pool()
        new_qid = str(uuid.uuid4())
        async with pool.acquire() as conn:
            await conn.execute(
                "INSERT INTO agent_orchestrator.ticket_question "
                "(question_id, linear_issue_id, asker_user_id, prompt) "
                "VALUES ($1::uuid, $2, $3::uuid, $4)",
                new_qid,
                "NEU-WFA-2-FRESH",
                _USER_A,
                "Time-out me",
            )
        question_waiter._reset_for_tests()

        result = await wait(question_id=new_qid, ctx=_StubContext(), max_wait_seconds=1)
        assert result == {"status": "timeout"}

    async def test_unknown_question_id(self, mcp: Any, user_a_scope: Any) -> None:
        wait = _get_tool_fn(mcp, "wait_for_answer")
        ghost = str(uuid.uuid4())
        result = await wait(question_id=ghost, ctx=_StubContext(), max_wait_seconds=1)
        assert isinstance(result, dict)
        assert result.get("error", {}).get("code") == "not_found"
