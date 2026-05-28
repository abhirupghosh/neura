"""Unit tests for :mod:`neura.agent_orchestrator.linear_writer`.

Covers the non-raising contract end-to-end: every failure mode collapses
to a :class:`CommentResult` with the right ``status`` / ``reason`` so the
fan-out coroutine in :mod:`neura.agent_orchestrator.orchestrator_mcp`
can persist the mirror state without ever crashing the tool call.

Per-user Linear OAuth was retired (migration
``046_drop_linear_oauth_surfaces``); the Linear write now authenticates
with the org-wide ``LINEAR_API_KEY`` read from settings, so these tests
stub :func:`neura.config.get_settings` instead of a ``TokenManager``.
"""

from __future__ import annotations

from typing import Any
from unittest.mock import AsyncMock

import httpx
import pytest
import respx

from neura.agent_orchestrator import linear_writer
from neura.agent_orchestrator.linear_writer import (
    CommentResult,
    format_claim_comment_body,
    format_progress_comment_body,
    format_release_comment_body,
    post_claim_comment,
)

# ---------------------------------------------------------------------------
# Token stubbing helpers
# ---------------------------------------------------------------------------


def _install_api_key(monkeypatch: pytest.MonkeyPatch, key: str | None = "lin_token_123") -> None:
    """Patch the workspace-token resolver to return ``key`` (or None)."""
    monkeypatch.setattr(linear_writer, "_resolve_workspace_token", lambda: key)


# ---------------------------------------------------------------------------
# Body formatters
# ---------------------------------------------------------------------------


class TestFormatters:
    def test_claim_body_contains_short_token_and_ttl(self) -> None:
        body = format_claim_comment_body(
            claim_token="abcdef12-3456-7890-abcd-ef1234567890",
            claimed_by_user="user-1",
            ttl_seconds=1800,
            agent_label="pepper",
        )
        assert "**Agent**" in body
        assert "pepper" in body
        assert "1800s" in body
        # Short hash is first 8 hex chars (no dashes)
        assert "abcdef12" in body
        # Footer pointer
        assert "ticket_claim" in body

    def test_release_body_includes_reason(self) -> None:
        body = format_release_comment_body(
            claim_token="11111111-2222-3333-4444-555555555555",
            reason="workflow_terminal",
        )
        assert "released claim" in body
        assert "workflow_terminal" in body
        assert "11111111" in body

    def test_progress_body_renders_evidence_refs(self) -> None:
        body = format_progress_comment_body(
            summary="Phase 3 wired",
            details="Linear + Slack fan-out.",
            evidence_refs=[
                {"kind": "pr_evidence", "id": "ev-1"},
                {"kind": "screenshot"},
            ],
            claim_token="aabbccdd-0000-0000-0000-000000000000",
        )
        assert "Phase 3 wired" in body
        assert "Linear + Slack fan-out." in body
        assert "**Evidence**" in body
        assert "pr_evidence" in body
        assert "ev-1" in body
        # Ref without an id renders the kind only — no trailing ``→``.
        assert "screenshot" in body
        assert "aabbccdd" in body

    def test_progress_body_unknown_token_when_missing(self) -> None:
        body = format_progress_comment_body(summary="x")
        assert "unknown" in body


# ---------------------------------------------------------------------------
# post_claim_comment — API key resolution
# ---------------------------------------------------------------------------


class TestTokenResolution:
    async def test_missing_api_key_skips(self, monkeypatch: pytest.MonkeyPatch) -> None:
        _install_api_key(monkeypatch, key=None)
        result = await post_claim_comment(
            linear_issue_id="NEU-1",
            body_md="hi",
            user_id="u-1",
        )
        assert result.status == "skipped"
        assert result.reason == "no_api_key"


# ---------------------------------------------------------------------------
# post_claim_comment — happy + failure paths against mocked GraphQL
# ---------------------------------------------------------------------------


class TestPostComment:
    @respx.mock
    async def test_happy_path(self, monkeypatch: pytest.MonkeyPatch) -> None:
        _install_api_key(monkeypatch)
        route = respx.post("https://api.linear.app/graphql").mock(
            return_value=httpx.Response(
                200,
                json={
                    "data": {
                        "commentCreate": {
                            "success": True,
                            "comment": {"id": "lc_abc123"},
                        }
                    }
                },
            )
        )
        result = await post_claim_comment(
            linear_issue_id="NEU-42",
            body_md="**Agent**: claim",
            user_id="u-1",
        )
        assert result.status == "ok"
        assert result.comment_id == "lc_abc123"
        assert route.called
        # Bearer auth flowed through from the org-wide key
        sent_auth = route.calls.last.request.headers["Authorization"]
        assert sent_auth == "Bearer lin_token_123"

    @respx.mock
    async def test_graphql_error_returns_failed(self, monkeypatch: pytest.MonkeyPatch) -> None:
        _install_api_key(monkeypatch)
        respx.post("https://api.linear.app/graphql").mock(
            return_value=httpx.Response(200, json={"errors": [{"message": "issue not found"}]})
        )
        result = await post_claim_comment(
            linear_issue_id="NEU-X",
            body_md="body",
            user_id="u-1",
        )
        assert result.status == "failed"
        assert result.reason == "api_error"

    @respx.mock
    async def test_auth_failure_returns_failed(self, monkeypatch: pytest.MonkeyPatch) -> None:
        _install_api_key(monkeypatch)
        respx.post("https://api.linear.app/graphql").mock(
            return_value=httpx.Response(401, text="bad token")
        )
        result = await post_claim_comment(
            linear_issue_id="NEU-X",
            body_md="body",
            user_id="u-1",
        )
        assert result.status == "failed"
        assert result.reason == "auth_error"

    async def test_missing_comment_id_returns_failed(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _install_api_key(monkeypatch)

        # Patch the client's create_comment to return a payload with no id.
        async def _no_id(*args: Any, **kwargs: Any) -> dict[str, Any]:
            return {"success": True, "comment": {}}

        monkeypatch.setattr(
            linear_writer.LinearGraphQLClient,
            "create_comment",
            _no_id,
        )
        result = await post_claim_comment(
            linear_issue_id="NEU-X",
            body_md="body",
            user_id="u-1",
        )
        assert result.status == "failed"
        assert result.reason == "no_comment_id"

    async def test_transport_exception_returns_failed(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _install_api_key(monkeypatch)

        async def _boom(*args: Any, **kwargs: Any) -> dict[str, Any]:
            raise RuntimeError("connection refused")

        monkeypatch.setattr(
            linear_writer.LinearGraphQLClient,
            "create_comment",
            _boom,
        )
        result = await post_claim_comment(
            linear_issue_id="NEU-X",
            body_md="body",
            user_id="u-1",
        )
        assert result.status == "failed"
        assert result.reason == "unexpected_error"


# ---------------------------------------------------------------------------
# CommentResult shape
# ---------------------------------------------------------------------------


def test_comment_result_default_shape() -> None:
    r = CommentResult(status="ok", comment_id="x")
    assert r.status == "ok"
    assert r.comment_id == "x"
    assert r.reason is None
    assert r.raw is None


# Suppress an unused-import lint when AsyncMock isn't referenced inline.
_ = AsyncMock
