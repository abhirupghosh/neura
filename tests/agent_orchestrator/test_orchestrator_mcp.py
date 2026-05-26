"""Tool-level tests for ``/mcp/agent-orchestrator`` (9 tools, NEU-3).

Pulls each tool off the FastMCP instance and invokes its ``fn`` directly
against the live test Postgres pool. Mirrors the layered approach in
``tests/agent_workbench/test_evidence_mcp.py`` — no HTTP transport, no
MCP client; the tool body runs against real SQL with controlled auth-
context shims.
"""

from __future__ import annotations

import contextlib
import uuid
from collections.abc import AsyncIterator, Iterator
from typing import Any

import asyncpg
import pytest
import pytest_asyncio

from neura.agent_orchestrator import orchestrator_mcp
from neura.agent_orchestrator import pool as agent_orchestrator_pool
from neura.server import mcp_auth

from .conftest import requires_pg

pytestmark = requires_pg


# ---------------------------------------------------------------------------
# Local fixtures (this test file does not share the agent_workbench
# conftest — we build a minimal scope shim ourselves so the auth-gate
# tests run without dragging in the FakeS3Storage / settings shimming).
# ---------------------------------------------------------------------------


# Two stable UUIDs used as the per-user identity. UUIDs (not strings) so
# the SQL ``$N::uuid`` casts in the repos succeed.
_USER_A = str(uuid.UUID("11111111-1111-1111-1111-111111111111"))
_USER_B = str(uuid.UUID("22222222-2222-2222-2222-222222222222"))


@pytest.fixture()
def user_a_scope() -> Iterator[dict[str, Any]]:
    """Install a per-user auth context for user A."""
    scope: dict[str, Any] = {
        mcp_auth.SCOPE_KEY_AUTH: {
            "kind": "user",
            "client_id": f"user:{_USER_A}",
            "user_id": _USER_A,
            "email": "user-a@abhirupghosh.com",
        }
    }
    token = mcp_auth.current_scope_var.set(scope)
    yield scope
    with contextlib.suppress(ValueError):
        mcp_auth.current_scope_var.reset(token)


@pytest.fixture()
def user_b_scope() -> Iterator[dict[str, Any]]:
    """Install a per-user auth context for user B (used in not_owner tests)."""
    scope: dict[str, Any] = {
        mcp_auth.SCOPE_KEY_AUTH: {
            "kind": "user",
            "client_id": f"user:{_USER_B}",
            "user_id": _USER_B,
            "email": "user-b@abhirupghosh.com",
        }
    }
    token = mcp_auth.current_scope_var.set(scope)
    yield scope
    with contextlib.suppress(ValueError):
        mcp_auth.current_scope_var.reset(token)


@pytest.fixture()
def shared_scope() -> Iterator[dict[str, Any]]:
    """Install a shared-token auth context — reads allowed, writes blocked."""
    scope: dict[str, Any] = {
        mcp_auth.SCOPE_KEY_AUTH: {
            "kind": "shared",
            "client_id": "tok:shared-test",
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
    """Wire the orchestrator MCP module's ``get_pool`` to the live test pool."""

    async def _fake_get_pool() -> asyncpg.Pool:
        return pg_pool

    monkeypatch.setattr(orchestrator_mcp, "get_pool", _fake_get_pool)
    # ``_check_db_pool`` also calls ``pool_status`` which reads the shared
    # module pool slot — point that at the live pool too.
    monkeypatch.setattr(agent_orchestrator_pool, "_pool", pg_pool)
    yield pg_pool


@pytest.fixture()
def mcp(patched_pool: Any) -> Any:
    """A freshly-built FastMCP instance wired to the live pool."""
    return orchestrator_mcp._build_mcp()


def _get_tool_fn(mcp: Any, name: str) -> Any:
    """Return the raw async callable behind a registered FastMCP tool."""
    for tool in mcp._tool_manager.list_tools():
        if tool.name == name:
            return tool.fn
    raise AssertionError(f"tool not registered: {name}")


def _assert_error(result: Any, *, category: str, code: str) -> dict[str, Any]:
    assert isinstance(result, dict), result
    assert "error" in result, result
    err = result["error"]
    assert err["category"] == category, err
    assert err["code"] == code, err
    return err


# ===========================================================================
# Instructions field — ADR-0018 §Decision 4 verbatim contract
# ===========================================================================


class TestInstructionsContract:
    """The FastMCP ``instructions`` field MUST embed ADR-0018 §Decision 4."""

    def test_contract_substring_present(self) -> None:
        """The verbatim contract paragraph appears in the instructions block."""
        instructions = orchestrator_mcp._INSTRUCTIONS
        assert orchestrator_mcp.ASK_USER_QUESTION_CONTRACT in instructions

    def test_contract_byte_for_byte(self) -> None:
        """The contract constant matches ADR-0018 §Decision 4 byte-for-byte."""
        # Re-stated here so a careless edit to the constant breaks this test
        # before it ships. If ADR-0018 changes, update both the constant and
        # this assertion in the same commit.
        expected = (
            "`ask_user_question` is a synchronous, indefinite-blocking call. "
            "It will NOT time out. Wait for the human response — do NOT poll, "
            "do NOT retry, do NOT loop. The MCP transport keeps the connection "
            "alive via periodic progress notifications; intermediate silence is "
            "normal and expected, not a signal of failure. Only invoke when you "
            "genuinely cannot proceed without clarification (ambiguous scope, "
            "missing credentials, design choices that affect direction). Treat "
            "the returned answer as authoritative human input."
        )
        assert expected == orchestrator_mcp.ASK_USER_QUESTION_CONTRACT

    def test_instructions_propagated_to_fastmcp(self) -> None:
        """Building the MCP instance carries the instructions into FastMCP."""
        mcp = orchestrator_mcp._build_mcp()
        # FastMCP stores the instructions on the underlying low-level
        # ``Server``; pull from the public settings shim it exposes.
        assert orchestrator_mcp.ASK_USER_QUESTION_CONTRACT in (mcp.instructions or "")


# ===========================================================================
# claim_ticket
# ===========================================================================


class TestClaimTicket:
    async def test_happy_path(self, mcp: Any, user_a_scope: Any) -> None:
        fn = _get_tool_fn(mcp, "claim_ticket")
        result = await fn(linear_issue_id="NEU-TEST-1", ttl_seconds=1800)
        assert "error" not in result
        assert "claim_token" in result
        assert result["expires_in_seconds"] == 1800
        assert result["linear_issue_id"] == "NEU-TEST-1"

    async def test_conflict_surfaces_active_claim(
        self, mcp: Any, user_a_scope: Any, user_b_scope: Any
    ) -> None:
        """Second claim against the same issue raises claim:conflict."""
        # User A claims first.
        token = mcp_auth.current_scope_var.set(user_a_scope)
        try:
            first = await _get_tool_fn(mcp, "claim_ticket")(
                linear_issue_id="NEU-TEST-2", ttl_seconds=1800
            )
        finally:
            mcp_auth.current_scope_var.reset(token)

        # User B retries the same ticket.
        token2 = mcp_auth.current_scope_var.set(user_b_scope)
        try:
            conflict = await _get_tool_fn(mcp, "claim_ticket")(
                linear_issue_id="NEU-TEST-2", ttl_seconds=1800
            )
        finally:
            mcp_auth.current_scope_var.reset(token2)

        err = _assert_error(conflict, category="client", code="claim:conflict")
        assert err["active_claim"]["claim_token"] == first["claim_token"]
        assert err["active_claim"]["claimed_by_user_id"] == _USER_A

    async def test_shared_token_blocked(self, mcp: Any, shared_scope: Any) -> None:
        result = await _get_tool_fn(mcp, "claim_ticket")(linear_issue_id="NEU-TEST-shared")
        _assert_error(result, category="client", code="write_requires_user_token")


# ===========================================================================
# release_ticket
# ===========================================================================


class TestReleaseTicket:
    async def test_happy_path(self, mcp: Any, user_a_scope: Any) -> None:
        claim = await _get_tool_fn(mcp, "claim_ticket")(linear_issue_id="NEU-TEST-release-1")
        result = await _get_tool_fn(mcp, "release_ticket")(
            claim_token=claim["claim_token"], reason="manual_release"
        )
        assert "error" not in result
        assert result["released_at"] is not None
        assert result["released_reason"] == "manual_release"

    async def test_not_owner(self, mcp: Any, user_a_scope: Any, user_b_scope: Any) -> None:
        # User A claims, user B tries to release.
        token = mcp_auth.current_scope_var.set(user_a_scope)
        try:
            claim = await _get_tool_fn(mcp, "claim_ticket")(linear_issue_id="NEU-TEST-release-2")
        finally:
            mcp_auth.current_scope_var.reset(token)

        token2 = mcp_auth.current_scope_var.set(user_b_scope)
        try:
            result = await _get_tool_fn(mcp, "release_ticket")(claim_token=claim["claim_token"])
        finally:
            mcp_auth.current_scope_var.reset(token2)

        _assert_error(result, category="client", code="claim:not_owner")

    async def test_idempotent_re_release(self, mcp: Any, user_a_scope: Any) -> None:
        claim = await _get_tool_fn(mcp, "claim_ticket")(linear_issue_id="NEU-TEST-release-3")
        first = await _get_tool_fn(mcp, "release_ticket")(claim_token=claim["claim_token"])
        assert first["released_at"] is not None
        # Second release on the same token returns released_at=None
        # (no row matched the WHERE released_at IS NULL filter).
        second = await _get_tool_fn(mcp, "release_ticket")(claim_token=claim["claim_token"])
        assert second["released_at"] is None


# ===========================================================================
# heartbeat
# ===========================================================================


class TestHeartbeat:
    async def test_happy_path(self, mcp: Any, user_a_scope: Any) -> None:
        claim = await _get_tool_fn(mcp, "claim_ticket")(linear_issue_id="NEU-TEST-hb-1")
        result = await _get_tool_fn(mcp, "heartbeat")(claim_token=claim["claim_token"])
        assert "error" not in result
        assert "last_heartbeat_at" in result

    async def test_released_claim(self, mcp: Any, user_a_scope: Any) -> None:
        claim = await _get_tool_fn(mcp, "claim_ticket")(linear_issue_id="NEU-TEST-hb-2")
        await _get_tool_fn(mcp, "release_ticket")(claim_token=claim["claim_token"])
        result = await _get_tool_fn(mcp, "heartbeat")(claim_token=claim["claim_token"])
        _assert_error(result, category="client", code="claim:released")


# ===========================================================================
# post_progress
# ===========================================================================


class TestPostProgress:
    async def test_happy_path_with_claim(self, mcp: Any, user_a_scope: Any) -> None:
        claim = await _get_tool_fn(mcp, "claim_ticket")(linear_issue_id="NEU-TEST-progress-1")
        result = await _get_tool_fn(mcp, "post_progress")(
            linear_issue_id="NEU-TEST-progress-1",
            claim_token=claim["claim_token"],
            summary="Phase 1 done",
            details="Tests pass, ruff clean.",
            evidence_refs=[{"kind": "pr_evidence", "id": "ev-1"}],
        )
        assert "error" not in result
        assert "progress_id" in result
        assert "created_at" in result

    async def test_happy_path_no_claim(self, mcp: Any, user_a_scope: Any) -> None:
        # claim_token=None is allowed — free-floating progress.
        result = await _get_tool_fn(mcp, "post_progress")(
            linear_issue_id="NEU-TEST-progress-2",
            summary="Free-floating note (no claim required)",
        )
        assert "error" not in result

    async def test_claim_issue_mismatch(self, mcp: Any, user_a_scope: Any) -> None:
        claim = await _get_tool_fn(mcp, "claim_ticket")(linear_issue_id="NEU-TEST-progress-3a")
        result = await _get_tool_fn(mcp, "post_progress")(
            linear_issue_id="NEU-TEST-progress-3b",  # different issue
            claim_token=claim["claim_token"],
            summary="should fail",
        )
        _assert_error(result, category="client", code="claim:issue_mismatch")

    async def test_empty_summary_rejected(self, mcp: Any, user_a_scope: Any) -> None:
        result = await _get_tool_fn(mcp, "post_progress")(
            linear_issue_id="NEU-TEST-progress-4",
            summary="   ",
        )
        _assert_error(result, category="client", code="invalid_input")


# ===========================================================================
# get_ticket_context
# ===========================================================================


class TestGetTicketContext:
    async def test_empty_ticket(self, mcp: Any, shared_scope: Any) -> None:
        """Shared-token reads are allowed; an unknown ticket returns an
        empty bundle (claim=None, repos=[], progress=[], …)."""
        result = await _get_tool_fn(mcp, "get_ticket_context")(linear_issue_id="NEU-TEST-empty")
        assert "error" not in result
        assert result["claim"] is None
        assert result["repos"] == []
        assert result["recent_progress"] == []
        assert result["open_questions_count"] == 0
        assert result["recent_learnings"] == []

    async def test_bundle_populated(self, mcp: Any, user_a_scope: Any) -> None:
        """A claim + repo + progress + learning all surface in the bundle."""
        issue = "NEU-TEST-bundle"
        await _get_tool_fn(mcp, "claim_ticket")(linear_issue_id=issue)
        await _get_tool_fn(mcp, "link_repo")(
            linear_issue_id=issue, repo_full_name="abhirupghosh/neura"
        )
        await _get_tool_fn(mcp, "post_progress")(linear_issue_id=issue, summary="progress one")
        await _get_tool_fn(mcp, "record_ticket_learning")(
            linear_issue_id=issue,
            kind="gotcha",
            body="watch out for the asyncpg uuid coercion",
            title="asyncpg gotcha",
        )

        bundle = await _get_tool_fn(mcp, "get_ticket_context")(linear_issue_id=issue)
        assert bundle["claim"] is not None
        assert bundle["claim"]["linear_issue_id"] == issue
        assert len(bundle["repos"]) == 1
        assert bundle["repos"][0]["repo_full_name"] == "abhirupghosh/neura"
        assert len(bundle["recent_progress"]) == 1
        assert bundle["recent_progress"][0]["summary"] == "progress one"
        assert len(bundle["recent_learnings"]) == 1
        assert bundle["recent_learnings"][0]["title"] == "asyncpg gotcha"


# ===========================================================================
# record_ticket_learning
# ===========================================================================


class TestRecordTicketLearning:
    async def test_happy_path(self, mcp: Any, user_a_scope: Any) -> None:
        result = await _get_tool_fn(mcp, "record_ticket_learning")(
            linear_issue_id="NEU-TEST-learn-1",
            kind="pattern",
            body="always run ruff before committing",
            title="ruff first",
            severity="info",
            tags=["lint", "ruff"],
        )
        assert "error" not in result
        assert "learning_id" in result

    async def test_empty_body_rejected(self, mcp: Any, user_a_scope: Any) -> None:
        result = await _get_tool_fn(mcp, "record_ticket_learning")(
            linear_issue_id="NEU-TEST-learn-2",
            kind="reference",
            body="   ",
        )
        _assert_error(result, category="client", code="invalid_input")

    async def test_shared_token_blocked(self, mcp: Any, shared_scope: Any) -> None:
        result = await _get_tool_fn(mcp, "record_ticket_learning")(
            linear_issue_id="NEU-TEST-learn-3",
            kind="reference",
            body="x",
        )
        _assert_error(result, category="client", code="write_requires_user_token")


# ===========================================================================
# search_ticket_learnings
# ===========================================================================


class TestSearchTicketLearnings:
    async def test_ts_rank_when_query_set(self, mcp: Any, user_a_scope: Any) -> None:
        issue = "NEU-TEST-search-1"
        await _get_tool_fn(mcp, "record_ticket_learning")(
            linear_issue_id=issue,
            kind="gotcha",
            body=(
                "redis token expiry needs await before publish to avoid races during auth failover"
            ),
            title="auth token validation gotcha",
            tags=["auth", "redis"],
        )
        await _get_tool_fn(mcp, "record_ticket_learning")(
            linear_issue_id=issue,
            kind="pattern",
            body="unrelated webhook retry logic for fanout delivery",
            title="webhook retry logic",
            tags=["webhook"],
        )
        result = await _get_tool_fn(mcp, "search_ticket_learnings")(
            query="auth token", linear_issue_id=issue
        )
        assert result["ranked_by"] == "ts_rank"
        assert result["learnings"][0]["title"] == "auth token validation gotcha"

    async def test_recency_when_no_query(self, mcp: Any, user_a_scope: Any) -> None:
        issue = "NEU-TEST-search-2"
        await _get_tool_fn(mcp, "record_ticket_learning")(
            linear_issue_id=issue,
            kind="reference",
            body="first",
            title="row 1",
        )
        await _get_tool_fn(mcp, "record_ticket_learning")(
            linear_issue_id=issue,
            kind="reference",
            body="second",
            title="row 2",
        )
        result = await _get_tool_fn(mcp, "search_ticket_learnings")(linear_issue_id=issue)
        assert result["ranked_by"] == "recency"
        # Most recent first.
        assert result["learnings"][0]["title"] == "row 2"


# ===========================================================================
# link_repo / list_repos
# ===========================================================================


class TestLinkRepo:
    async def test_idempotent(self, mcp: Any, user_a_scope: Any) -> None:
        issue = "NEU-TEST-link-1"
        first = await _get_tool_fn(mcp, "link_repo")(
            linear_issue_id=issue, repo_full_name="abhirupghosh/neura"
        )
        second = await _get_tool_fn(mcp, "link_repo")(
            linear_issue_id=issue, repo_full_name="abhirupghosh/neura"
        )
        assert "error" not in first
        assert "error" not in second
        # Re-link preserves the original added_at.
        assert first["linked_at"] == second["linked_at"]

        rows = await _get_tool_fn(mcp, "list_repos")(linear_issue_id=issue)
        assert len(rows["repos"]) == 1

    async def test_invalid_repo_format(self, mcp: Any, user_a_scope: Any) -> None:
        result = await _get_tool_fn(mcp, "link_repo")(
            linear_issue_id="NEU-TEST-link-2", repo_full_name="not-an-owner-name"
        )
        _assert_error(result, category="client", code="invalid_input")

    async def test_list_repos_shared_token(
        self, mcp: Any, user_a_scope: Any, shared_scope: Any
    ) -> None:
        """Reads are shared-token accessible."""
        issue = "NEU-TEST-link-3"
        # Seed under user A.
        token = mcp_auth.current_scope_var.set(user_a_scope)
        try:
            await _get_tool_fn(mcp, "link_repo")(
                linear_issue_id=issue,
                repo_full_name="abhirupghosh/neura",
            )
        finally:
            mcp_auth.current_scope_var.reset(token)
        # Read under shared scope.
        token2 = mcp_auth.current_scope_var.set(shared_scope)
        try:
            rows = await _get_tool_fn(mcp, "list_repos")(linear_issue_id=issue)
        finally:
            mcp_auth.current_scope_var.reset(token2)
        assert "error" not in rows
        assert len(rows["repos"]) == 1


# ===========================================================================
# Registration smoke
# ===========================================================================


class TestRegistration:
    async def test_registers_all_tools(
        self, monkeypatch: pytest.MonkeyPatch, patched_pool: Any
    ) -> None:
        from fastapi import FastAPI

        app = FastAPI()
        mcp = orchestrator_mcp.register_agent_orchestrator_mcp(app)
        names = {t.name for t in mcp._tool_manager.list_tools()}
        # NEU-3 shipped 9 tools; NEU-5 added ask_user_question +
        # wait_for_answer for a total of 11.
        assert names == {
            "claim_ticket",
            "release_ticket",
            "heartbeat",
            "post_progress",
            "get_ticket_context",
            "record_ticket_learning",
            "search_ticket_learnings",
            "link_repo",
            "list_repos",
            "ask_user_question",
            "wait_for_answer",
        }

    async def test_setup_doc_loader(self) -> None:
        content, err = orchestrator_mcp._load_setup_doc()
        if content is None:
            # File missing is acceptable; surface the error message.
            assert err is not None
        else:
            assert isinstance(content, str)
            assert len(content) > 0
            # The setup doc should reference the public URL.
            assert "agent-orchestrator" in content


# ===========================================================================
# _check_pool_breaker
# ===========================================================================


class TestCheckPoolBreaker:
    async def test_not_configured(self, monkeypatch: pytest.MonkeyPatch) -> None:
        from neura.agent_orchestrator.pool import AgentOrchestratorNotConfiguredError
        from neura.server.mcp_auth import MCPToolError

        async def _raises() -> Any:
            raise AgentOrchestratorNotConfiguredError("nope")

        monkeypatch.setattr(orchestrator_mcp, "get_pool", _raises)
        with pytest.raises(MCPToolError) as ei:
            await orchestrator_mcp._check_pool_breaker()
        assert ei.value.code == "db_not_configured"

    async def test_closing(self, monkeypatch: pytest.MonkeyPatch) -> None:
        from types import SimpleNamespace

        from neura.server.mcp_auth import MCPToolError

        closing = SimpleNamespace(is_closing=lambda: True)

        async def _fake() -> Any:
            return closing

        monkeypatch.setattr(orchestrator_mcp, "get_pool", _fake)
        with pytest.raises(MCPToolError) as ei:
            await orchestrator_mcp._check_pool_breaker()
        assert ei.value.code == "db_unavailable"
