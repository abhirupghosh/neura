"""Unit tests for organizational-knowledge adapters (no live backends)."""

from __future__ import annotations

import hashlib
import inspect
import json
from datetime import UTC, datetime
from typing import Any
from unittest.mock import AsyncMock

import httpx
import pytest
import respx

from neura.config import Settings
from neura.server.mcp_auth import MCP_MAX_REQUEST_BODY_SIZE, MCPToolError, current_scope_var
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
from neura.workbench.models import Learning, Link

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


@pytest.mark.asyncio
async def test_workbench_speaks_both_mcp_protocol_eras() -> None:
    from mcp import Client

    mcp = workbench_mcp._build_mcp()
    async with Client(mcp) as modern:
        assert modern.protocol_version == "2026-07-28"
        listed = await modern.list_tools()
        names = {t.name for t in listed.tools}
        assert "ask_neura_agent" in names
        assert "claim_ticket" in names
    async with Client(mcp, mode="legacy") as legacy:
        assert str(legacy.protocol_version).startswith("2025")


def test_workbench_registers_four_knowledge_tools() -> None:
    mcp = workbench_mcp._build_mcp()
    names = {tool.name for tool in mcp._tool_manager.list_tools()}
    assert {
        "ask_neura_agent",
        "search_company_knowledge",
        "query_neura_context",
        "get_neura_page",
    } <= names
    assert names == {
        "claim_ticket",
        "heartbeat",
        "release_ticket",
        "record_progress",
        "get_context",
        "link_ticket",
        "record_learning",
        "search_learnings",
        "upload_evidence",
        "create_evidence_upload",
        "complete_evidence_upload",
        "list_evidence",
        "list_agent_sessions",
        "send_agent_message",
        "read_agent_messages",
        "get_evidence",
        "ask_user",
        "wait_for_answer",
        "ask_neura_agent",
        "search_company_knowledge",
        "query_neura_context",
        "get_neura_page",
        "publish_artifact",
        "list_artifacts",
        "get_artifact",
        "search_transcripts",
        "get_session_digest",
        "list_native_sessions",
        "get_native_session",
        "publish_native_snapshot",
        "pull_native_session",
        "prepare_native_session",
    }


def test_tools_use_spec_annotations_not_capability_bags() -> None:
    mcp = workbench_mcp._build_mcp()
    reads = {
        "get_context",
        "search_learnings",
        "list_evidence",
        "list_agent_sessions",
        "read_agent_messages",
        "get_evidence",
        "search_company_knowledge",
        "query_neura_context",
        "get_neura_page",
        "ask_neura_agent",
        "list_artifacts",
        "get_artifact",
        "search_transcripts",
        "get_session_digest",
        "list_native_sessions",
        "get_native_session",
    }
    for tool in mcp._tool_manager.list_tools():
        ann = tool.annotations
        assert ann is not None, tool.name
        assert getattr(ann, "read_only_hint", None) is (tool.name in reads)
        extra = getattr(ann, "model_extra", None) or {}
        assert "capabilities" not in extra
        assert tool.title


def test_parse_since_accepts_iso_and_rejects_junk() -> None:
    parsed = workbench_mcp._parse_since("2026-01-01T00:00:00Z")
    assert parsed is not None
    assert parsed.year == 2026
    with pytest.raises(MCPToolError) as exc:
        workbench_mcp._parse_since("last week")
    assert exc.value.code == "invalid_input"


def test_mcp_ticket_id_requires_github_form_on_writes() -> None:
    with pytest.raises(MCPToolError) as exc:
        workbench_mcp._mcp_ticket_id("NEURA-1")
    assert exc.value.code == "invalid_input"
    assert "owner/repo#number" in exc.value.message
    assert (
        workbench_mcp._mcp_ticket_id("abhirupghosh/neura#42")
        == "abhirupghosh/neura#42"
    )
    assert workbench_mcp._mcp_ticket_id(None, "abhirupghosh/neura#7") == (
        "abhirupghosh/neura#7"
    )
    assert workbench_mcp._mcp_ticket_id("abhirupghosh/neura#042") == (
        "abhirupghosh/neura#42"
    )


def test_get_context_and_search_learnings_do_not_accept_sai() -> None:
    """Reads used require_github=False; NEURA-* must now fail like writes."""
    source = inspect.getsource(workbench_mcp._build_mcp)
    assert "require_github=False" not in source
    with pytest.raises(MCPToolError) as exc:
        workbench_mcp._mcp_ticket_id("NEURA-123")
    assert exc.value.code == "invalid_input"


def test_pr_link_ticket_id_skips_unmapped_linear_ids() -> None:
    assert workbench_mcp._github_ticket_from_link("NEURA-9409") is None
    assert workbench_mcp._github_ticket_from_link(None) is None
    assert (
        workbench_mcp._github_ticket_from_link("abhirupghosh/neura#42")
        == "abhirupghosh/neura#42"
    )


def test_wait_for_answer_clamps_to_proxy_budget() -> None:
    assert workbench_mcp._clamp_answer_wait(5) == 5
    assert workbench_mcp._clamp_answer_wait(1800) == workbench_mcp._MAX_ANSWER_POLL_SECONDS
    assert workbench_mcp._MAX_ANSWER_POLL_SECONDS <= 25
    with pytest.raises(MCPToolError) as exc:
        workbench_mcp._clamp_answer_wait(0)
    assert exc.value.code == "invalid_input"


def test_live_mcp_mounts_raise_sdk_body_limit() -> None:
    from neura.documents import mcp as docs_mcp
    from neura.todo import todo_mcp

    assert MCP_MAX_REQUEST_BODY_SIZE >= 25 * 1024 * 1024 * 4 // 3
    for fn in (
        workbench_mcp.register_agent_workbench_mcp,
        todo_mcp.register_todo_mcp,
        docs_mcp.register_docs_mcp,
    ):
        assert "max_request_body_size=MCP_MAX_REQUEST_BODY_SIZE" in inspect.getsource(fn)


def test_learning_and_link_dumps_expose_ticket_id() -> None:
    now = datetime(2026, 8, 14, tzinfo=UTC)
    learning = Learning(
        id="l1",
        linear_issue_id="abhirupghosh/neura#42",
        agent_id="agent",
        kind="gotcha",
        body="do not store NEURA-* on writes",
        created_at=now,
        updated_at=now,
    )
    dumped = learning.model_dump(mode="json")
    assert dumped["ticket_id"] == "abhirupghosh/neura#42"
    assert dumped["linear_issue_id"] == dumped["ticket_id"]
    link = Link(
        id="k1",
        linear_issue_id="abhirupghosh/neura#42",
        repo="abhirupghosh/neura",
        created_at=now,
        updated_at=now,
    )
    link_dump = link.model_dump(mode="json")
    assert link_dump["ticket_id"] == "abhirupghosh/neura#42"


def test_resolve_agent_id_prefers_explicit_then_email() -> None:
    ctx = {"email": "tester@abhirupghosh.com", "user_id": "u-1"}
    assert workbench_mcp._resolve_agent_id("codex", ctx) == "codex"
    assert workbench_mcp._resolve_agent_id(None, ctx) == "tester@abhirupghosh.com"
    assert workbench_mcp._resolve_agent_id(None, {"user_id": "u-1"}) == "u-1"


def test_loop_blocked_message_names_live_tools() -> None:
    token = "loop-token-value"
    digest = hashlib.sha256(token.encode()).hexdigest()
    scope = {"headers": [(b"authorization", f"Bearer {token}".encode())]}
    reset = current_scope_var.set(scope)
    try:
        with pytest.raises(MCPToolError) as exc:
            raise_if_company_agent_loop(_settings(COMPANY_KNOWLEDGE_LOOP_TOKEN_HASH=digest))
        assert "ask_neura_agent" in exc.value.message
        assert "query_neura_context" in exc.value.message
        assert "get_neura_page" in exc.value.message
        assert "ask_company_brain" not in exc.value.message
        assert "query_company_knowledge" not in exc.value.message
        assert "get_company_page" not in exc.value.message
    finally:
        current_scope_var.reset(reset)


@pytest.mark.asyncio
async def test_poll_returns_answer_written_mid_wait() -> None:
    from datetime import UTC, datetime
    from types import SimpleNamespace

    calls = {"n": 0}

    class _Repo:
        async def get(self, _qid: str) -> Any:
            calls["n"] += 1
            if calls["n"] < 2:
                return SimpleNamespace(answered_at=None, answer=None, answered_by_user_id=None)
            return SimpleNamespace(
                answered_at=datetime(2026, 8, 14, tzinfo=UTC),
                answer="ship it",
                answered_by_user_id="u-9",
            )

    out = await workbench_mcp._poll_question_answer(
        _Repo(),  # type: ignore[arg-type]
        "qid",
        max_wait_seconds=1,
        poll_seconds=0.01,
    )
    assert out["answer"] == "ship it"
    assert out["answered_by"] == "u-9"
    assert calls["n"] >= 2


@pytest.mark.asyncio
async def test_poll_timeout_rereads_then_returns_status() -> None:
    from types import SimpleNamespace

    class _Repo:
        async def get(self, _qid: str) -> Any:
            return SimpleNamespace(answered_at=None, answer=None, answered_by_user_id=None)

    out = await workbench_mcp._poll_question_answer(
        _Repo(),  # type: ignore[arg-type]
        "qid",
        max_wait_seconds=0,
        poll_seconds=0.01,
    )
    assert out == {"status": "timeout"}


@pytest.mark.asyncio
async def test_poll_unknown_question_404s() -> None:
    class _Repo:
        async def get(self, _qid: str) -> Any:
            return None

    with pytest.raises(MCPToolError) as exc:
        await workbench_mcp._poll_question_answer(
            _Repo(),  # type: ignore[arg-type]
            "missing",
            max_wait_seconds=1,
        )
    assert exc.value.code == "not_found"


@pytest.mark.asyncio
async def test_ask_user_posts_slack_when_client_present(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from neura.agent_orchestrator import fanout as legacy_orch
    from neura.server import mcp_auth

    posted: dict[str, Any] = {}

    class _Repo:
        async def create(self, **kwargs: Any) -> None:
            posted["create"] = kwargs

        async def set_slack_message_ts(self, question_id: str, ts: str) -> None:
            posted["ts"] = (question_id, ts)

    class _Deps:
        slack_client = object()

    async def _post(**kwargs: Any) -> str:
        posted["slack"] = kwargs
        return "123.456"

    scope = {
        mcp_auth.SCOPE_KEY_AUTH: {
            "kind": "user",
            "client_id": "user:u-1",
            "user_id": "u-1",
            "email": "tester@abhirupghosh.com",
        }
    }
    token = mcp_auth.current_scope_var.set(scope)
    try:
        monkeypatch.setattr(
            workbench_mcp,
            "_check_orchestrator_pool",
            AsyncMock(return_value=object()),
        )
        monkeypatch.setattr(workbench_mcp, "TicketQuestionRepository", lambda _pool: _Repo())
        monkeypatch.setattr(legacy_orch, "_resolve_assignee_email", AsyncMock(return_value=None))
        monkeypatch.setattr(legacy_orch, "_get_fanout_deps", lambda: _Deps())
        monkeypatch.setattr(legacy_orch, "_post_question_to_slack", _post)
        mcp = workbench_mcp._build_mcp()
        fn = next(t.fn for t in mcp._tool_manager.list_tools() if t.name == "ask_user")
        out = await fn(
            ticket_id="abhirupghosh/neura#1",
            prompt="Which option?",
            slack_user_email="owner@abhirupghosh.com",
        )
    finally:
        mcp_auth.current_scope_var.reset(token)

    assert out["wait_with"] == "wait_for_answer"
    assert out["question_id"]
    assert posted["slack"]["assignee_email"] == "owner@abhirupghosh.com"
    assert posted["ts"][1] == "123.456"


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
