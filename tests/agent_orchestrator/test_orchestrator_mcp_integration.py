"""HTTP-level integration tests for ``/mcp/agent-orchestrator`` (NEU-3).

Mirrors ``tests/agent_workbench/test_auth.py``: spin up a FastAPI app
with the orchestrator MCP server mounted, exercise the mount with a
:class:`fastapi.testclient.TestClient`, and assert on the auth gate +
the setup-doc routes. The end-to-end lifecycle path (link_repo → claim
→ heartbeat → post_progress → record_ticket_learning →
search_ticket_learnings → release_ticket) runs against the live
Postgres pool via the tool functions directly, with the auth context
shimmed onto each call — this avoids needing a full FastMCP JSON-RPC
client in-process while still validating the cross-tool wiring.
"""

from __future__ import annotations

import contextlib
import uuid
from collections.abc import AsyncIterator, Iterator
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock

import asyncpg
import pytest
import pytest_asyncio
from fastapi import FastAPI
from fastapi.testclient import TestClient

from neura.agent_orchestrator import orchestrator_mcp
from neura.agent_orchestrator import pool as agent_workbench_pool
from neura.server import mcp_auth

from .conftest import requires_pg

pytestmark = requires_pg


_USER_ID = str(uuid.UUID("33333333-3333-3333-3333-333333333333"))


# ---------------------------------------------------------------------------
# App-level fixtures (HTTP scope — auth gate + setup-doc routes)
# ---------------------------------------------------------------------------


@pytest.fixture(autouse=True)
def _env_isolation(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """Pin API_AUTH_TOKEN so the auth middleware accepts the shared token."""
    monkeypatch.setenv("API_AUTH_TOKEN", "test-shared-token")
    monkeypatch.setenv("GITHUB_WEBHOOK_SECRET", "ci-test-secret")
    # Clear the cached settings the auth path consults.
    from neura.config import get_settings

    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


@pytest.fixture()
def app_with_mcp(monkeypatch: pytest.MonkeyPatch) -> FastAPI:
    """A minimal FastAPI app with only the orchestrator MCP server mounted."""
    app = FastAPI()

    # Bootstrap context — present so the per-user lookup has a pool slot
    # (we never trigger the lookup in these tests, but the shape matches
    # the production app).
    class _Ctx:
        db_pool = object()

    app.state.ctx = _Ctx()

    # Stub the workbench pool so /health doesn't dial a real DB.
    fake_pool = SimpleNamespace(
        is_closing=lambda: False,
        fetchval=AsyncMock(return_value=1),
        _closed=False,
        get_size=lambda: 1,
        get_idle_size=lambda: 1,
    )

    async def _fake_get_pool() -> Any:
        return fake_pool

    monkeypatch.setattr(orchestrator_mcp, "get_pool", _fake_get_pool)
    monkeypatch.setattr(agent_workbench_pool, "_pool", fake_pool)

    orchestrator_mcp.register_agent_orchestrator_mcp(app)
    return app


@pytest.fixture()
def client(app_with_mcp: FastAPI) -> TestClient:
    return TestClient(app_with_mcp)


# ---------------------------------------------------------------------------
# HTTP auth gate
# ---------------------------------------------------------------------------


class TestHTTPAuthGate:
    def test_health_401_without_bearer(self, client: TestClient) -> None:
        resp = client.get("/mcp/agent-orchestrator/health")
        assert resp.status_code == 401
        body = resp.json()
        assert body["error"]["code"] == "unauthorized"
        assert "Bearer" in resp.headers.get("WWW-Authenticate", "")

    def test_health_200_with_shared_token(self, client: TestClient) -> None:
        resp = client.get(
            "/mcp/agent-orchestrator/health",
            headers={"Authorization": "Bearer test-shared-token"},
        )
        assert resp.status_code == 200
        body = resp.json()
        assert body["status"] == "healthy"
        assert body["transport"] == "streamable_http"
        # 11 tools — NEU-3's 9 (claim_ticket, release_ticket, heartbeat,
        # post_progress, get_ticket_context, record_ticket_learning,
        # search_ticket_learnings, link_repo, list_repos) plus NEU-5's
        # two long-running additions (ask_user_question, wait_for_answer).
        assert body["tool_count"] == 11

    def test_health_401_with_wrong_token(self, client: TestClient) -> None:
        resp = client.get(
            "/mcp/agent-orchestrator/health",
            headers={"Authorization": "Bearer wrong-token"},
        )
        assert resp.status_code == 401

    def test_mount_401_without_bearer(self, client: TestClient) -> None:
        resp = client.post("/mcp/agent-orchestrator/", json={})
        assert resp.status_code == 401

    def test_ready_with_shared_token(self, client: TestClient) -> None:
        resp = client.get(
            "/mcp/agent-orchestrator/ready",
            headers={"Authorization": "Bearer test-shared-token"},
        )
        assert resp.status_code == 200
        assert resp.json()["status"] == "healthy"


class TestPublicRoutes:
    def test_setup_public(self, client: TestClient) -> None:
        resp = client.get("/mcp/agent-orchestrator/setup")
        # 200 if the on-disk doc is present; 503 if it isn't. Either way
        # the auth gate does NOT fire.
        assert resp.status_code in (200, 503)

    def test_well_known_public(self, client: TestClient) -> None:
        resp = client.get("/.well-known/mcp/agent-orchestrator")
        assert resp.status_code in (200, 503)

    def test_setup_body_mentions_contract(self, client: TestClient) -> None:
        """The setup guide must surface the ask_user_question contract."""
        resp = client.get("/mcp/agent-orchestrator/setup")
        if resp.status_code != 200:
            pytest.skip(f"setup doc not on disk in this env (status={resp.status_code})")
        assert "ask_user_question" in resp.text


# ---------------------------------------------------------------------------
# End-to-end lifecycle (live Postgres, in-process tool invocation)
# ---------------------------------------------------------------------------


@pytest_asyncio.fixture()
async def patched_pool_live(
    monkeypatch: pytest.MonkeyPatch, pg_pool: asyncpg.Pool
) -> AsyncIterator[asyncpg.Pool]:
    """Wire ``orchestrator_mcp.get_pool`` to the live test pool."""

    async def _fake_get_pool() -> asyncpg.Pool:
        return pg_pool

    monkeypatch.setattr(orchestrator_mcp, "get_pool", _fake_get_pool)
    monkeypatch.setattr(agent_workbench_pool, "_pool", pg_pool)
    yield pg_pool


def _get_tool_fn(mcp: Any, name: str) -> Any:
    for tool in mcp._tool_manager.list_tools():
        if tool.name == name:
            return tool.fn
    raise AssertionError(f"tool not registered: {name}")


@contextlib.contextmanager
def _user_scope() -> Iterator[None]:
    """Install a per-user auth scope for the duration of the block."""
    scope: dict[str, Any] = {
        mcp_auth.SCOPE_KEY_AUTH: {
            "kind": "user",
            "client_id": f"user:{_USER_ID}",
            "user_id": _USER_ID,
            "email": "lifecycle-tester@abhirupghosh.com",
        }
    }
    token = mcp_auth.current_scope_var.set(scope)
    try:
        yield
    finally:
        with contextlib.suppress(ValueError):
            mcp_auth.current_scope_var.reset(token)


@contextlib.contextmanager
def _shared_scope() -> Iterator[None]:
    scope: dict[str, Any] = {
        mcp_auth.SCOPE_KEY_AUTH: {
            "kind": "shared",
            "client_id": "tok:shared-test",
        }
    }
    token = mcp_auth.current_scope_var.set(scope)
    try:
        yield
    finally:
        with contextlib.suppress(ValueError):
            mcp_auth.current_scope_var.reset(token)


class TestEndToEndLifecycle:
    """One ticket walked from link_repo all the way through release_ticket."""

    async def test_full_lifecycle(self, patched_pool_live: Any) -> None:
        mcp = orchestrator_mcp._build_mcp()
        issue = "NEU-TEST-lifecycle"

        with _user_scope():
            # 1. Link a repo first (no claim required for link_repo).
            link = await _get_tool_fn(mcp, "link_repo")(
                linear_issue_id=issue,
                repo_full_name="abhirupghosh/neura",
            )
            assert "error" not in link

            # 2. Claim the ticket.
            claim = await _get_tool_fn(mcp, "claim_ticket")(linear_issue_id=issue, ttl_seconds=1800)
            assert "error" not in claim
            claim_token = claim["claim_token"]

            # 3. Heartbeat.
            hb = await _get_tool_fn(mcp, "heartbeat")(claim_token=claim_token)
            assert "error" not in hb
            assert "last_heartbeat_at" in hb

            # 4. Post progress (under the claim).
            progress = await _get_tool_fn(mcp, "post_progress")(
                linear_issue_id=issue,
                claim_token=claim_token,
                summary="phase 2 wired",
                details="9 tools registered; tests green.",
                evidence_refs=[{"kind": "pr_evidence", "id": "ev-test"}],
            )
            assert "error" not in progress

            # 5. Record a learning.
            learning = await _get_tool_fn(mcp, "record_ticket_learning")(
                linear_issue_id=issue,
                kind="decision",
                body=(
                    "We share the agent_workbench pool rather than minting a "
                    "second one — same Postgres, different schema."
                ),
                title="pool reuse decision",
                severity="info",
                tags=["pool", "decision"],
            )
            assert "error" not in learning

        # 6. Search learnings via the shared bearer (reads are permitted).
        with _shared_scope():
            search = await _get_tool_fn(mcp, "search_ticket_learnings")(
                query="pool", linear_issue_id=issue
            )
            assert search["ranked_by"] == "ts_rank"
            assert len(search["learnings"]) == 1
            assert search["learnings"][0]["title"] == "pool reuse decision"

            # 7. Read the bundle.
            bundle = await _get_tool_fn(mcp, "get_ticket_context")(linear_issue_id=issue)
            assert bundle["claim"] is not None
            assert bundle["claim"]["linear_issue_id"] == issue
            assert len(bundle["repos"]) == 1
            assert len(bundle["recent_progress"]) == 1
            assert len(bundle["recent_learnings"]) == 1

        # 8. Release.
        with _user_scope():
            released = await _get_tool_fn(mcp, "release_ticket")(
                claim_token=claim_token, reason="workflow_terminal"
            )
            assert "error" not in released
            assert released["released_at"] is not None
            assert released["released_reason"] == "workflow_terminal"

        # 9. Bundle now shows claim=None (active claim filter).
        with _shared_scope():
            bundle_after = await _get_tool_fn(mcp, "get_ticket_context")(linear_issue_id=issue)
            assert bundle_after["claim"] is None
            # But progress + learnings + repos all survive the release.
            assert len(bundle_after["repos"]) == 1
            assert len(bundle_after["recent_progress"]) == 1
            assert len(bundle_after["recent_learnings"]) == 1


class TestAuthorizationBoundaries:
    """Shared token can read; cannot write."""

    async def test_shared_can_read(self, patched_pool_live: Any) -> None:
        mcp = orchestrator_mcp._build_mcp()
        issue = "NEU-TEST-shared-read"
        with _user_scope():
            await _get_tool_fn(mcp, "link_repo")(
                linear_issue_id=issue,
                repo_full_name="abhirupghosh/neura",
            )
        with _shared_scope():
            result = await _get_tool_fn(mcp, "list_repos")(linear_issue_id=issue)
            assert "error" not in result
            assert len(result["repos"]) == 1
            ctx = await _get_tool_fn(mcp, "get_ticket_context")(linear_issue_id=issue)
            assert "error" not in ctx

    async def test_shared_cannot_write(self, patched_pool_live: Any) -> None:
        mcp = orchestrator_mcp._build_mcp()
        with _shared_scope():
            for tool_name, kwargs in [
                ("claim_ticket", {"linear_issue_id": "NEU-T"}),
                ("heartbeat", {"claim_token": str(uuid.uuid4())}),
                (
                    "release_ticket",
                    {"claim_token": str(uuid.uuid4()), "reason": "manual_release"},
                ),
                (
                    "post_progress",
                    {"linear_issue_id": "NEU-T", "summary": "x"},
                ),
                (
                    "record_ticket_learning",
                    {"linear_issue_id": "NEU-T", "kind": "reference", "body": "x"},
                ),
                (
                    "link_repo",
                    {"linear_issue_id": "NEU-T", "repo_full_name": "a/b"},
                ),
            ]:
                result = await _get_tool_fn(mcp, tool_name)(**kwargs)
                assert isinstance(result, dict)
                assert "error" in result, f"{tool_name} should require user token"
                assert result["error"]["code"] == "write_requires_user_token", (
                    f"{tool_name} returned {result['error']}"
                )


# ---------------------------------------------------------------------------
# NEU-4 — Linear + Slack fan-out wiring (post_progress)
# ---------------------------------------------------------------------------


class TestPostProgressFanout:
    """``post_progress`` schedules a fire-and-forget fan-out task.

    The fan-out writes ``mirrored_to_linear`` / ``mirrored_to_slack`` /
    ``linear_comment_id`` / ``slack_thread_ts`` back onto the freshly
    inserted ``ticket_progress`` row. We stub both mirror sides via
    monkeypatch so the test runs in-process without any HTTP.
    """

    async def test_post_progress_fans_out_to_linear_and_slack(
        self,
        patched_pool_live: Any,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        import asyncio as _asyncio

        from neura.agent_orchestrator import linear_writer as _lw
        from neura.agent_orchestrator import slack_notifier as _sn

        # Stub the Linear mirror with a passing result.
        async def _ok_linear(**_kwargs: Any) -> Any:
            return _lw.CommentResult(status="ok", comment_id="lc_NEU4")

        # Stub the Slack mirror with a passing result + a thread ts.
        async def _ok_slack(**_kwargs: Any) -> Any:
            return _sn.SlackDmResult(
                status="ok",
                channel="D_test",
                thread_ts="1700000000.001",
            )

        monkeypatch.setattr(orchestrator_mcp.linear_writer, "post_claim_comment", _ok_linear)
        monkeypatch.setattr(orchestrator_mcp.slack_notifier, "post_progress_dm", _ok_slack)

        mcp = orchestrator_mcp._build_mcp()
        issue = "NEU-TEST-fanout-progress"

        with _user_scope():
            await _get_tool_fn(mcp, "link_repo")(
                linear_issue_id=issue,
                repo_full_name="abhirupghosh/neura",
            )
            claim = await _get_tool_fn(mcp, "claim_ticket")(linear_issue_id=issue, ttl_seconds=1800)
            claim_token = claim["claim_token"]

            progress = await _get_tool_fn(mcp, "post_progress")(
                linear_issue_id=issue,
                claim_token=claim_token,
                summary="phase 3 wired",
                details="fan-out lands here",
            )
            assert "error" not in progress
            progress_id = progress["progress_id"]

        # Drain the fan-out task. _schedule_fanout fires-and-forgets via
        # ``asyncio.create_task``; we poll the row up to ~3s waiting for
        # the writeback to land.
        async def _poll_until_mirrored() -> dict[str, Any] | None:
            for _ in range(60):  # ~3s at 0.05s/poll
                async with patched_pool_live.acquire() as conn:
                    row = await conn.fetchrow(
                        "SELECT mirrored_to_linear, mirrored_to_slack, "
                        "linear_comment_id, slack_thread_ts, slack_channel "
                        "FROM agent_orchestrator.ticket_progress "
                        "WHERE id = $1::uuid",
                        progress_id,
                    )
                if row and (row["mirrored_to_linear"] or row["mirrored_to_slack"]):
                    return dict(row)
                await _asyncio.sleep(0.05)
            return None

        final = await _poll_until_mirrored()
        assert final is not None, "fan-out writeback never landed"
        assert final["mirrored_to_linear"] is True
        assert final["mirrored_to_slack"] is True
        assert final["linear_comment_id"] == "lc_NEU4"
        assert final["slack_thread_ts"] == "1700000000.001"
        assert final["slack_channel"] == "D_test"

    async def test_post_progress_returns_immediately_even_if_fanout_fails(
        self,
        patched_pool_live: Any,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """A mirror failure must not propagate into the tool response."""
        from neura.agent_orchestrator import linear_writer as _lw
        from neura.agent_orchestrator import slack_notifier as _sn

        async def _fail_linear(**_kwargs: Any) -> Any:
            return _lw.CommentResult(status="failed", reason="api_error")

        async def _fail_slack(**_kwargs: Any) -> Any:
            return _sn.SlackDmResult(status="failed", reason="post_failed")

        monkeypatch.setattr(orchestrator_mcp.linear_writer, "post_claim_comment", _fail_linear)
        monkeypatch.setattr(orchestrator_mcp.slack_notifier, "post_progress_dm", _fail_slack)

        mcp = orchestrator_mcp._build_mcp()
        issue = "NEU-TEST-fanout-fail"

        with _user_scope():
            progress = await _get_tool_fn(mcp, "post_progress")(
                linear_issue_id=issue,
                summary="x",
            )
            assert "error" not in progress, "Mirror failure must not surface as a tool error."
            assert "progress_id" in progress
