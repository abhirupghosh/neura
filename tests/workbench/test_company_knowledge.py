"""Unit tests for organizational-knowledge adapters (no live backends)."""

from __future__ import annotations

import hashlib
import json
from typing import Any

import httpx
import pytest
import respx

from neura.config import Settings
from neura.server.mcp_auth import MCPToolError, current_scope_var
from neura.workbench import workbench_mcp
from neura.workbench.company_knowledge import (
    CompanyAgentClient,
    KnowledgeStoreClient,
    extract_mcp_payload,
    inbound_bearer_digest,
    normalize_page,
    normalize_query_answer,
    normalize_search_results,
    raise_if_company_agent_loop,
)

_STORE = "https://api.abhirupghosh.com/knowledge"
_AGENT = "https://api.abhirupghosh.com/company-agent"


def _settings(**overrides: Any) -> Settings:
    values = {
        "GITHUB_WEBHOOK_SECRET": "test-secret",
        "NEURA_MEMORY_QUERY_ENABLED": True,
        "NEURA_MEMORY_MCP_URL": f"{_STORE}/mcp",
        "NEURA_MEMORY_MCP_TOKEN_URL": f"{_STORE}/token",
        "NEURA_MEMORY_MCP_CLIENT_ID": "memory-client",
        "NEURA_MEMORY_MCP_CLIENT_SECRET": "memory-secret",
        "COMPANY_AGENT_BASE_URL": _AGENT,
        "COMPANY_AGENT_API_KEY": "agent-key",
        "COMPANY_KNOWLEDGE_LOOP_TOKEN_HASH": "",
    }
    values.update(overrides)
    return Settings(_env_file=None, **values)


def _assert_error(exc: MCPToolError, *, category: str, code: str) -> None:
    assert exc.category == category
    assert exc.code == code


def test_workbench_registers_four_knowledge_tools() -> None:
    mcp = workbench_mcp._build_mcp()
    names = {tool.name for tool in mcp._tool_manager.list_tools()}
    assert {
        "ask_company_brain",
        "search_company_knowledge",
        "query_company_knowledge",
        "get_company_page",
    } <= names
    assert len(names) == 21


def test_extract_mcp_payload_parses_text_json_array() -> None:
    hits = [{"title": "Tenancy", "slug": "tenancy", "snippet": "RLS", "score": 0.9}]
    payload = extract_mcp_payload(
        {"content": [{"type": "text", "text": __import__("json").dumps(hits)}]}
    )
    assert payload == hits


def test_normalize_search_results_from_raw_array() -> None:
    out = normalize_search_results(
        [{"title": "Tenancy", "slug": "tenancy", "text": "RLS notes", "score": "1.2"}],
        limit=10,
    )
    assert out["ranked_by"] == "provider"
    assert out["results"][0]["snippet"] == "RLS notes"
    assert out["results"][0]["score"] == 1.2


def test_normalize_query_answer_from_search_array() -> None:
    out = normalize_query_answer([{"title": "Tenancy", "slug": "tenancy", "snippet": "RLS"}])
    assert "Tenancy" in out["answer"]
    assert out["citations"][0]["slug"] == "tenancy"


def test_inbound_bearer_digest_from_asgi_headers() -> None:
    token = "loop-token-value"
    scope = {"headers": [(b"authorization", f"Bearer {token}".encode())]}
    assert inbound_bearer_digest(scope) == hashlib.sha256(token.encode()).hexdigest()


def test_loop_blocked_when_hash_matches() -> None:
    token = "loop-token-value"
    digest = hashlib.sha256(token.encode()).hexdigest()
    scope = {"headers": [(b"authorization", f"Bearer {token}".encode())]}
    reset = current_scope_var.set(scope)
    try:
        with pytest.raises(MCPToolError) as exc:
            raise_if_company_agent_loop(_settings(COMPANY_KNOWLEDGE_LOOP_TOKEN_HASH=digest))
        _assert_error(exc.value, category="client", code="loop_blocked")
    finally:
        current_scope_var.reset(reset)


@pytest.mark.asyncio
async def test_ask_unavailable_without_api_key() -> None:
    client = CompanyAgentClient(_settings(COMPANY_AGENT_API_KEY=""))
    with pytest.raises(MCPToolError) as exc:
        await client.ask("What do we know about tenancy?")
    _assert_error(exc.value, category="external", code="provider_unavailable")


@pytest.mark.asyncio
async def test_search_unavailable_without_oauth() -> None:
    client = KnowledgeStoreClient(
        _settings(NEURA_MEMORY_MCP_CLIENT_ID="", NEURA_MEMORY_MCP_CLIENT_SECRET="")
    )
    with pytest.raises(MCPToolError) as exc:
        await client.search("tenancy")
    _assert_error(exc.value, category="external", code="provider_unavailable")


@pytest.mark.asyncio
async def test_search_unavailable_when_flag_off() -> None:
    client = KnowledgeStoreClient(_settings(NEURA_MEMORY_QUERY_ENABLED=False))
    with pytest.raises(MCPToolError) as exc:
        await client.search("tenancy")
    _assert_error(exc.value, category="external", code="provider_unavailable")


@pytest.mark.asyncio
async def test_empty_question_is_invalid() -> None:
    client = CompanyAgentClient(_settings())
    with pytest.raises(MCPToolError) as exc:
        await client.ask("   ")
    _assert_error(exc.value, category="client", code="invalid_input")


@pytest.mark.asyncio
@respx.mock
async def test_search_normalizes_text_content_array() -> None:
    respx.post(f"{_STORE}/token").mock(
        return_value=httpx.Response(200, json={"access_token": "tok", "token_type": "Bearer"})
    )
    hits = [{"title": "Tenancy", "slug": "tenancy", "snippet": "RLS", "score": 0.4}]
    respx.post(f"{_STORE}/mcp").mock(
        return_value=httpx.Response(
            200,
            json={
                "jsonrpc": "2.0",
                "id": 1,
                "result": {"content": [{"type": "text", "text": __import__("json").dumps(hits)}]},
            },
        )
    )
    out = await KnowledgeStoreClient(_settings()).search("tenancy", limit=5)
    assert out["results"][0]["slug"] == "tenancy"
    assert out["results"][0]["title"] == "Tenancy"


@pytest.mark.asyncio
@respx.mock
async def test_query_returns_answer_and_citations() -> None:
    respx.post(f"{_STORE}/token").mock(
        return_value=httpx.Response(200, json={"access_token": "tok", "token_type": "Bearer"})
    )
    respx.post(f"{_STORE}/mcp").mock(
        return_value=httpx.Response(
            200,
            json={
                "result": {
                    "content": [
                        {
                            "type": "text",
                            "text": __import__("json").dumps(
                                {
                                    "answer": "Use RLS.",
                                    "citations": [
                                        {
                                            "title": "Tenancy",
                                            "slug": "tenancy",
                                            "excerpt": "row level",
                                        }
                                    ],
                                }
                            ),
                        }
                    ]
                }
            },
        )
    )
    out = await KnowledgeStoreClient(_settings()).query("How is tenancy enforced?")
    assert out["answer"] == "Use RLS."
    assert out["citations"][0]["slug"] == "tenancy"


@pytest.mark.asyncio
@respx.mock
async def test_get_page_maps_slug_title_body() -> None:
    respx.post(f"{_STORE}/token").mock(
        return_value=httpx.Response(200, json={"access_token": "tok", "token_type": "Bearer"})
    )
    respx.post(f"{_STORE}/mcp").mock(
        return_value=httpx.Response(
            200,
            json={
                "result": {
                    "content": [
                        {
                            "type": "text",
                            "text": __import__("json").dumps(
                                {
                                    "slug": "tenancy",
                                    "title": "Tenancy",
                                    "body": "# RLS",
                                    "tags": ["db"],
                                    "updated_at": "2026-06-15",
                                }
                            ),
                        }
                    ]
                }
            },
        )
    )
    out = await KnowledgeStoreClient(_settings()).get_page("tenancy")
    assert out["slug"] == "tenancy"
    assert out["title"] == "Tenancy"
    assert out["body"] == "# RLS"
    assert out["tags"] == ["db"]


@pytest.mark.asyncio
@respx.mock
async def test_ask_reads_chat_completions() -> None:
    respx.post(f"{_AGENT}/v1/chat/completions").mock(
        return_value=httpx.Response(
            200,
            json={
                "id": "cmpl-1",
                "choices": [{"message": {"role": "assistant", "content": "Use tenant GUCs."}}],
            },
        )
    )
    out = await CompanyAgentClient(_settings()).ask("How do we isolate tenants?")
    assert out["answer"] == "Use tenant GUCs."
    assert out["session_id"] == "cmpl-1"


@pytest.mark.asyncio
@respx.mock
async def test_ask_timeout_is_unavailable() -> None:
    respx.post(f"{_AGENT}/v1/chat/completions").mock(side_effect=httpx.ReadTimeout("slow"))
    with pytest.raises(MCPToolError) as exc:
        await CompanyAgentClient(_settings()).ask("What shipped last week?")
    _assert_error(exc.value, category="external", code="provider_unavailable")
    assert exc.value.retry_after_s == 30


def test_extract_leaves_page_object_with_string_content() -> None:
    page = {"slug": "tenancy", "title": "Tenancy", "content": "# RLS"}
    assert extract_mcp_payload(page) == page


def test_normalize_page_accepts_markdown_string() -> None:
    out = normalize_page("# RLS notes", slug="tenancy")
    assert out["slug"] == "tenancy"
    assert out["body"] == "# RLS notes"


def test_loop_blocked_on_knowledge_hop_header() -> None:
    scope = {"headers": [(b"x-neura-knowledge-hop", b"1")]}
    reset = current_scope_var.set(scope)
    try:
        with pytest.raises(MCPToolError) as exc:
            raise_if_company_agent_loop(_settings(COMPANY_KNOWLEDGE_LOOP_TOKEN_HASH=""))
        _assert_error(exc.value, category="client", code="loop_blocked")
    finally:
        current_scope_var.reset(reset)


@pytest.mark.asyncio
async def test_ask_raises_loop_blocked_when_hash_matches() -> None:
    token = "loop-token-value"
    digest = hashlib.sha256(token.encode()).hexdigest()
    scope = {"headers": [(b"authorization", f"Bearer {token}".encode())]}
    reset = current_scope_var.set(scope)
    try:
        with pytest.raises(MCPToolError) as exc:
            await CompanyAgentClient(_settings(COMPANY_KNOWLEDGE_LOOP_TOKEN_HASH=digest)).ask(
                "recurse?"
            )
        _assert_error(exc.value, category="client", code="loop_blocked")
    finally:
        current_scope_var.reset(reset)


@pytest.mark.asyncio
@respx.mock
async def test_query_is_error_fails_closed() -> None:
    respx.post(f"{_STORE}/token").mock(
        return_value=httpx.Response(200, json={"access_token": "tok", "token_type": "Bearer"})
    )
    respx.post(f"{_STORE}/mcp").mock(
        return_value=httpx.Response(
            200,
            json={
                "result": {
                    "isError": True,
                    "content": [{"type": "text", "text": "internal boom at /data"}],
                }
            },
        )
    )
    with pytest.raises(MCPToolError) as exc:
        await KnowledgeStoreClient(_settings()).query("What broke?")
    _assert_error(exc.value, category="external", code="provider_unavailable")
    assert "internal boom" not in exc.value.message


@pytest.mark.asyncio
@respx.mock
async def test_search_sse_skips_progress_then_uses_result() -> None:
    respx.post(f"{_STORE}/token").mock(
        return_value=httpx.Response(200, json={"access_token": "tok", "token_type": "Bearer"})
    )
    hits = [{"title": "Tenancy", "slug": "tenancy", "snippet": "RLS"}]
    envelope = {
        "jsonrpc": "2.0",
        "id": 1,
        "result": {"content": [{"type": "text", "text": json.dumps(hits)}]},
    }
    body = (
        "event: message\n"
        'data: {"method":"notifications/progress","params":{"progress":1}}\n\n'
        "data: not-json\n\n"
        f"data: {json.dumps(envelope)}\n\n"
    )
    respx.post(f"{_STORE}/mcp").mock(
        return_value=httpx.Response(
            200,
            content=body,
            headers={"content-type": "text/event-stream"},
        )
    )
    out = await KnowledgeStoreClient(_settings()).search("tenancy")
    assert out["results"][0]["slug"] == "tenancy"


@pytest.mark.asyncio
@respx.mock
async def test_token_401_is_rejected_not_retried() -> None:
    respx.post(f"{_STORE}/token").mock(return_value=httpx.Response(401, json={"error": "no"}))
    with pytest.raises(MCPToolError) as exc:
        await KnowledgeStoreClient(_settings()).search("tenancy")
    _assert_error(exc.value, category="client", code="provider_rejected")


@pytest.mark.asyncio
@respx.mock
async def test_get_page_markdown_text_content() -> None:
    respx.post(f"{_STORE}/token").mock(
        return_value=httpx.Response(200, json={"access_token": "tok", "token_type": "Bearer"})
    )
    respx.post(f"{_STORE}/mcp").mock(
        return_value=httpx.Response(
            200,
            json={"result": {"content": [{"type": "text", "text": "# compiled truth"}]}},
        )
    )
    out = await KnowledgeStoreClient(_settings()).get_page("tenancy")
    assert out["body"] == "# compiled truth"
    assert out["slug"] == "tenancy"
