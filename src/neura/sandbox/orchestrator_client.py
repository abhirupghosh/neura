"""``OrchestratorClient`` — sandbox-side client of the agent-orchestrator MCP.

The background coding sandbox is a **new MCP client** of Neura's *unchanged*
``agent-orchestrator`` MCP
([ADR-0022](../../../docs/decisions/0022-modal-sandbox-coding-harness.md) §3).
This module is the single seam that knows the wire protocol (MCP Streamable
HTTP, JSON-RPC ``tools/call``) and the canonical tool names. It wraps the four
lifecycle calls the harness needs:

    claim_ticket → heartbeat → record_progress → release

and nothing else, so the rest of the harness depends on the *contract*, not the
MCP internals (spec §Risks: "wrap MCP calls behind one client module").

Tool-name isolation
--------------------
The orchestrator tool the harness calls "record_progress" is named
``post_progress`` on today's server, and "release" is ``release_ticket``. Those
canonical names are pinned in :data:`_TOOL_NAMES` below. When NEURA-619 /
[ADR-0021](../../../docs/decisions/0021-agent-workbench-mcp-consolidation.md)
lands the consolidated ``/mcp/agent-workbench`` surface, the migration is a
one-line edit to :data:`_MOUNT_PATH` (and, if renamed, :data:`_TOOL_NAMES`) —
no caller changes.
"""

from __future__ import annotations

import contextlib
import json
from typing import Any

import httpx
import structlog

from neura.config import Settings, get_settings

log = structlog.get_logger(__name__)

_MCP_PROTOCOL_VERSION = "2024-11-05"

# CANONICAL MCP SURFACE — isolated here on purpose. The NEURA-619 rename to
# ``/mcp/agent-workbench`` is a one-line change to this constant.
_MOUNT_PATH = "/mcp/agent-orchestrator"

# CANONICAL TOOL NAMES — isolated here on purpose. The harness speaks
# claim/heartbeat/record_progress/release; the server names some differently
# today (``post_progress``, ``release_ticket``). One place to retarget on the
# NEURA-619 consolidation.
_TOOL_NAMES: dict[str, str] = {
    "claim": "claim_ticket",
    "heartbeat": "heartbeat",
    "record_progress": "post_progress",
    "release": "release_ticket",
}

_DEFAULT_TTL_SECONDS = 1800


class OrchestratorClientError(Exception):
    """Raised when an orchestrator MCP tool call fails (transport or tool error)."""

    def __init__(self, message: str, *, code: str | None = None) -> None:
        super().__init__(message)
        self.code = code


class OrchestratorClient:
    """Async MCP client for ticket claim/heartbeat/progress/release.

    One client targets one orchestrator MCP endpoint
    (``{base_url}{_MOUNT_PATH}``) with one bearer token. The write tools
    (claim/heartbeat/progress/release) require a per-user token; the shared
    ``API_AUTH_TOKEN`` only authorizes reads. Pass a shared ``httpx.AsyncClient``
    to reuse connections, or let the client create one per call.
    """

    def __init__(
        self,
        *,
        base_url: str | None = None,
        token: str | None = None,
        settings: Settings | None = None,
        http_client: httpx.AsyncClient | None = None,
        timeout: float = 30.0,
    ) -> None:
        resolved = settings or get_settings()
        self._base_url = (base_url or resolved.ORCHESTRATOR_MCP_BASE_URL).rstrip("/")
        self._token = token or resolved.orchestrator_mcp_token
        self._external_client = http_client
        self._timeout = timeout
        self._request_id = 0

    @property
    def endpoint(self) -> str:
        """Fully-qualified MCP endpoint URL the client posts to."""
        return f"{self._base_url}{_MOUNT_PATH}"

    def _headers(self) -> dict[str, str]:
        headers = {
            "Accept": "application/json, text/event-stream",
            "Content-Type": "application/json",
            "MCP-Protocol-Version": _MCP_PROTOCOL_VERSION,
        }
        if self._token:
            headers["Authorization"] = f"Bearer {self._token}"
        return headers

    async def _call_tool(self, tool_key: str, arguments: dict[str, Any]) -> dict[str, Any]:
        """Issue one JSON-RPC ``tools/call`` and return the tool's result dict."""
        tool_name = _TOOL_NAMES[tool_key]
        self._request_id += 1
        request = {
            "jsonrpc": "2.0",
            "id": self._request_id,
            "method": "tools/call",
            "params": {"name": tool_name, "arguments": arguments},
        }
        client = self._external_client or httpx.AsyncClient(timeout=self._timeout)
        try:
            response = await client.post(self.endpoint, json=request, headers=self._headers())
        except httpx.HTTPError as exc:
            raise OrchestratorClientError(
                f"orchestrator MCP transport error calling {tool_name!r}: {exc}"
            ) from exc
        finally:
            if self._external_client is None:
                await client.aclose()

        if response.status_code >= 400:
            raise OrchestratorClientError(
                f"orchestrator MCP {tool_name!r} HTTP {response.status_code}: "
                f"{response.text[:500]}",
                code=str(response.status_code),
            )

        envelope = self._decode(response)
        if "error" in envelope:
            err = envelope["error"]
            raise OrchestratorClientError(
                f"orchestrator MCP {tool_name!r} error: {err}",
                code=str(err.get("code")) if isinstance(err, dict) else None,
            )
        return self._extract_result(tool_name, envelope.get("result", {}))

    @staticmethod
    def _decode(response: httpx.Response) -> dict[str, Any]:
        """Decode a JSON or SSE (``text/event-stream``) MCP response envelope."""
        content_type = response.headers.get("content-type", "")
        if "text/event-stream" not in content_type:
            data = response.json()
            return data if isinstance(data, dict) else {"result": data}
        for line in response.text.splitlines():
            if not line.startswith("data:"):
                continue
            payload = line.removeprefix("data:").strip()
            if not payload:
                continue
            data = json.loads(payload)
            return data if isinstance(data, dict) else {"result": data}
        raise OrchestratorClientError("no JSON data event in MCP event-stream response")

    @staticmethod
    def _extract_result(tool_name: str, result: Any) -> dict[str, Any]:
        """Pull the structured payload out of a FastMCP ``tools/call`` result.

        FastMCP returns ``{content: [...], structuredContent: {...},
        isError: bool}``. Prefer ``structuredContent``; fall back to parsing the
        first text content block. A tool-level ``isError`` is surfaced as an
        :class:`OrchestratorClientError`.
        """
        if not isinstance(result, dict):
            return {"value": result}
        if result.get("isError"):
            # Preserve a structured business code (e.g. ``claim:conflict``) so the
            # caller can branch on it instead of treating every tool error alike.
            code = "tool_error"
            structured = result.get("structuredContent")
            if isinstance(structured, dict):
                err = structured.get("error")
                if isinstance(err, dict) and err.get("code"):
                    code = str(err["code"])
                elif structured.get("code"):
                    code = str(structured["code"])
            message = _first_text(result) or f"{tool_name} returned isError"
            raise OrchestratorClientError(message, code=code)
        structured = result.get("structuredContent")
        if isinstance(structured, dict):
            return structured
        text = _first_text(result)
        if text:
            with contextlib.suppress(json.JSONDecodeError):
                parsed = json.loads(text)
                if isinstance(parsed, dict):
                    return parsed
        return result

    # ------------------------------------------------------------------
    # Lifecycle — the four calls the harness needs.
    # ------------------------------------------------------------------

    async def claim_ticket(
        self,
        ticket_id: str | None = None,
        ttl_seconds: int = _DEFAULT_TTL_SECONDS,
        *,
        linear_issue_id: str | None = None,
    ) -> str:
        """Atomically claim a ticket; return the ``claim_token`` UUID.

        Raises :class:`OrchestratorClientError` on conflict
        (``code='claim:conflict'``) — the caller decides whether to back off.
        Accepts legacy ``linear_issue_id`` as an alias for ``ticket_id``.
        """
        tid = ticket_id if ticket_id is not None else linear_issue_id
        if not tid:
            raise OrchestratorClientError("ticket_id is required", code="claim:missing_ticket")
        result = await self._call_tool(
            "claim", {"ticket_id": tid, "ttl_seconds": ttl_seconds}
        )
        token = result.get("claim_token")
        if not token:
            raise OrchestratorClientError(
                f"claim_ticket returned no claim_token: {result}", code="claim:no_token"
            )
        return str(token)

    async def heartbeat(self, claim_token: str) -> dict[str, Any]:
        """Touch ``last_heartbeat_at`` on the active claim. Call every ttl/3."""
        return await self._call_tool("heartbeat", {"claim_token": claim_token})

    async def record_progress(
        self,
        claim_token: str,
        ticket_id: str | None = None,
        summary: str = "",
        details: str | None = None,
        evidence_refs: list[dict[str, Any]] | None = None,
        *,
        linear_issue_id: str | None = None,
    ) -> dict[str, Any]:
        """Append a structured progress update to the ticket under the claim."""
        tid = ticket_id if ticket_id is not None else linear_issue_id
        if not tid:
            raise OrchestratorClientError("ticket_id is required", code="progress:missing_ticket")
        arguments: dict[str, Any] = {
            "claim_token": claim_token,
            "ticket_id": tid,
            "summary": summary,
        }
        if details is not None:
            arguments["details"] = details
        if evidence_refs is not None:
            arguments["evidence_refs"] = evidence_refs
        return await self._call_tool("record_progress", arguments)

    async def release(self, claim_token: str, reason: str = "manual_release") -> dict[str, Any]:
        """Soft-release the claim. Idempotent on an already-released claim."""
        return await self._call_tool("release", {"claim_token": claim_token, "reason": reason})


def _first_text(result: dict[str, Any]) -> str | None:
    """Return the first ``text`` field from an MCP content-block list, if any."""
    content = result.get("content")
    if not isinstance(content, list):
        return None
    for block in content:
        if isinstance(block, dict) and block.get("type") == "text" and block.get("text"):
            return str(block["text"])
    return None


__all__ = ["OrchestratorClient", "OrchestratorClientError"]
