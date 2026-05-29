"""Tests for :class:`OrchestratorClient` (Project 015 P1).

The harness is a *client* of the unchanged ``agent-orchestrator`` MCP. These
tests drive the four lifecycle calls (claim / heartbeat / record_progress /
release) over a ``respx``-mocked Streamable-HTTP MCP endpoint and assert:

* the request hits ``{base_url}/mcp/agent-orchestrator`` as a JSON-RPC
  ``tools/call``;
* the canonical tool-name mapping is honored (``record_progress`` →
  ``post_progress``, ``release`` → ``release_ticket``);
* ``structuredContent`` is unwrapped from the FastMCP envelope;
* a tool-level ``isError`` and an HTTP error both raise
  :class:`OrchestratorClientError` with a ``code``;
* a claim conflict surfaces as an :class:`OrchestratorClientError`.

No real network: every request is mocked.
"""

from __future__ import annotations

from typing import Any

import httpx
import pytest
import respx

from neura.config import Settings
from neura.sandbox import OrchestratorClient, OrchestratorClientError

_BASE = "https://orch.test"
_ENDPOINT = f"{_BASE}/mcp/agent-orchestrator"


def _client() -> OrchestratorClient:
    settings = Settings(_env_file=None, GITHUB_WEBHOOK_SECRET="test-secret")
    return OrchestratorClient(base_url=_BASE, token="tok-abc", settings=settings)


def _mcp_result(structured: dict[str, Any]) -> dict[str, Any]:
    """Wrap a structured payload in a FastMCP ``tools/call`` JSON-RPC envelope."""
    return {
        "jsonrpc": "2.0",
        "id": 1,
        "result": {
            "content": [{"type": "text", "text": "ok"}],
            "structuredContent": structured,
            "isError": False,
        },
    }


def _last_call_body(route: Any) -> dict[str, Any]:
    import json

    return json.loads(route.calls.last.request.content)


class TestEndpoint:
    def test_endpoint_is_orchestrator_mount(self) -> None:
        assert _client().endpoint == _ENDPOINT


class TestClaim:
    @respx.mock
    async def test_claim_returns_token(self) -> None:
        route = respx.post(_ENDPOINT).mock(
            return_value=httpx.Response(200, json=_mcp_result({"claim_token": "ct-1"}))
        )
        token = await _client().claim_ticket("NEU-1", ttl_seconds=900)
        assert token == "ct-1"
        body = _last_call_body(route)
        assert body["method"] == "tools/call"
        assert body["params"]["name"] == "claim_ticket"
        assert body["params"]["arguments"] == {"linear_issue_id": "NEU-1", "ttl_seconds": 900}
        # Bearer token forwarded.
        assert route.calls.last.request.headers["authorization"] == "Bearer tok-abc"

    @respx.mock
    async def test_claim_conflict_raises_with_code(self) -> None:
        envelope = {
            "jsonrpc": "2.0",
            "id": 1,
            "result": {
                "content": [{"type": "text", "text": "already claimed"}],
                "isError": True,
            },
        }
        respx.post(_ENDPOINT).mock(return_value=httpx.Response(200, json=envelope))
        with pytest.raises(OrchestratorClientError) as exc:
            await _client().claim_ticket("NEU-1")
        assert exc.value.code == "tool_error"

    @respx.mock
    async def test_claim_missing_token_raises(self) -> None:
        respx.post(_ENDPOINT).mock(
            return_value=httpx.Response(200, json=_mcp_result({"not_a_token": 1}))
        )
        with pytest.raises(OrchestratorClientError) as exc:
            await _client().claim_ticket("NEU-1")
        assert exc.value.code == "claim:no_token"


class TestHeartbeat:
    @respx.mock
    async def test_heartbeat_calls_heartbeat_tool(self) -> None:
        route = respx.post(_ENDPOINT).mock(
            return_value=httpx.Response(200, json=_mcp_result({"ok": True}))
        )
        out = await _client().heartbeat("ct-1")
        assert out == {"ok": True}
        body = _last_call_body(route)
        assert body["params"]["name"] == "heartbeat"
        assert body["params"]["arguments"] == {"claim_token": "ct-1"}


class TestRecordProgress:
    @respx.mock
    async def test_record_progress_maps_to_post_progress(self) -> None:
        route = respx.post(_ENDPOINT).mock(
            return_value=httpx.Response(200, json=_mcp_result({"recorded": True}))
        )
        out = await _client().record_progress(
            "ct-1",
            "NEU-1",
            "PR opened",
            details="diff stat",
            evidence_refs=[{"type": "pr", "url": "https://pr"}],
        )
        assert out == {"recorded": True}
        body = _last_call_body(route)
        # Canonical tool-name isolation: record_progress → post_progress.
        assert body["params"]["name"] == "post_progress"
        args = body["params"]["arguments"]
        assert args["claim_token"] == "ct-1"
        assert args["linear_issue_id"] == "NEU-1"
        assert args["summary"] == "PR opened"
        assert args["details"] == "diff stat"
        assert args["evidence_refs"] == [{"type": "pr", "url": "https://pr"}]

    @respx.mock
    async def test_optional_args_omitted_when_none(self) -> None:
        route = respx.post(_ENDPOINT).mock(return_value=httpx.Response(200, json=_mcp_result({})))
        await _client().record_progress("ct-1", "NEU-1", "started")
        args = _last_call_body(route)["params"]["arguments"]
        assert "details" not in args
        assert "evidence_refs" not in args


class TestRelease:
    @respx.mock
    async def test_release_maps_to_release_ticket(self) -> None:
        route = respx.post(_ENDPOINT).mock(
            return_value=httpx.Response(200, json=_mcp_result({"released": True}))
        )
        out = await _client().release("ct-1", reason="in_review")
        assert out == {"released": True}
        body = _last_call_body(route)
        assert body["params"]["name"] == "release_ticket"
        assert body["params"]["arguments"] == {"claim_token": "ct-1", "reason": "in_review"}


class TestTransportErrors:
    @respx.mock
    async def test_http_error_raises_with_status_code(self) -> None:
        respx.post(_ENDPOINT).mock(return_value=httpx.Response(500, text="boom"))
        with pytest.raises(OrchestratorClientError) as exc:
            await _client().heartbeat("ct-1")
        assert exc.value.code == "500"

    @respx.mock
    async def test_jsonrpc_error_raises(self) -> None:
        envelope = {"jsonrpc": "2.0", "id": 1, "error": {"code": -32000, "message": "nope"}}
        respx.post(_ENDPOINT).mock(return_value=httpx.Response(200, json=envelope))
        with pytest.raises(OrchestratorClientError):
            await _client().heartbeat("ct-1")

    @respx.mock
    async def test_sse_event_stream_is_decoded(self) -> None:
        # FastMCP can answer Streamable HTTP with text/event-stream; the client
        # must parse the ``data:`` line.
        import json

        sse_body = "event: message\ndata: " + json.dumps(_mcp_result({"claim_token": "ct-9"}))
        respx.post(_ENDPOINT).mock(
            return_value=httpx.Response(
                200, text=sse_body, headers={"content-type": "text/event-stream"}
            )
        )
        token = await _client().claim_ticket("NEU-2")
        assert token == "ct-9"
