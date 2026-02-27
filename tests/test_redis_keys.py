"""Tests for Redis key pattern helpers (NEURA-270)."""

from __future__ import annotations

from neura.redis_keys import (
    dedup_key,
    mcp_health_key,
    mcp_tools_key,
    pr_lock_key,
    session_key,
    stream_key,
    throttle_key,
    tool_loaded_key,
    tool_lru_key,
)


class TestSessionKey:
    def test_basic(self) -> None:
        assert session_key("abc123") == "session:abc123"

    def test_with_uuid(self) -> None:
        result = session_key("550e8400-e29b-41d4-a716-446655440000")
        assert result == "session:550e8400-e29b-41d4-a716-446655440000"

    def test_starts_with_prefix(self) -> None:
        assert session_key("any").startswith("session:")

    def test_contains_session_id(self) -> None:
        sid = "my-session-id"
        assert sid in session_key(sid)

    def test_different_ids_produce_different_keys(self) -> None:
        assert session_key("s1") != session_key("s2")


class TestStreamKey:
    def test_basic(self) -> None:
        assert stream_key("sess-001") == "stream:sess-001"

    def test_starts_with_prefix(self) -> None:
        assert stream_key("any").startswith("stream:")

    def test_contains_session_id(self) -> None:
        sid = "stream-session"
        assert sid in stream_key(sid)

    def test_different_ids_produce_different_keys(self) -> None:
        assert stream_key("s1") != stream_key("s2")


class TestPrLockKey:
    def test_basic(self) -> None:
        assert pr_lock_key("owner/repo", 42) == "pr_lock:owner/repo:42"

    def test_with_different_repo(self) -> None:
        result = pr_lock_key("acme/myapp", 7)
        assert result == "pr_lock:acme/myapp:7"

    def test_starts_with_prefix(self) -> None:
        assert pr_lock_key("o/r", 1).startswith("pr_lock:")

    def test_contains_repo(self) -> None:
        assert "owner/repo" in pr_lock_key("owner/repo", 1)

    def test_contains_pr_number(self) -> None:
        assert "99" in pr_lock_key("o/r", 99)

    def test_different_repos_produce_different_keys(self) -> None:
        assert pr_lock_key("a/b", 1) != pr_lock_key("c/d", 1)

    def test_different_pr_numbers_produce_different_keys(self) -> None:
        assert pr_lock_key("o/r", 1) != pr_lock_key("o/r", 2)


class TestDedupKey:
    def test_basic(self) -> None:
        assert dedup_key("pull_request", "owner/repo:42") == "dedup:pull_request:owner/repo:42"

    def test_starts_with_prefix(self) -> None:
        assert dedup_key("event", "id").startswith("dedup:")

    def test_contains_event_type(self) -> None:
        assert "pull_request" in dedup_key("pull_request", "anything")

    def test_contains_source_id(self) -> None:
        assert "my-source-id" in dedup_key("type", "my-source-id")

    def test_different_event_types_produce_different_keys(self) -> None:
        assert dedup_key("pull_request", "id") != dedup_key("issue_comment", "id")

    def test_different_source_ids_produce_different_keys(self) -> None:
        assert dedup_key("type", "id1") != dedup_key("type", "id2")


class TestMcpHealthKey:
    def test_basic(self) -> None:
        assert mcp_health_key("github") == "mcp:github:health"

    def test_starts_with_mcp_prefix(self) -> None:
        assert mcp_health_key("any").startswith("mcp:")

    def test_ends_with_health(self) -> None:
        assert mcp_health_key("sentry").endswith(":health")

    def test_contains_server_name(self) -> None:
        assert "linear" in mcp_health_key("linear")

    def test_different_servers_produce_different_keys(self) -> None:
        assert mcp_health_key("github") != mcp_health_key("sentry")


class TestMcpToolsKey:
    def test_basic(self) -> None:
        assert mcp_tools_key("github") == "mcp:github:tools"

    def test_starts_with_mcp_prefix(self) -> None:
        assert mcp_tools_key("any").startswith("mcp:")

    def test_ends_with_tools(self) -> None:
        assert mcp_tools_key("sentry").endswith(":tools")

    def test_contains_server_name(self) -> None:
        assert "linear" in mcp_tools_key("linear")

    def test_different_from_health_key(self) -> None:
        assert mcp_tools_key("github") != mcp_health_key("github")


class TestToolLoadedKey:
    def test_basic(self) -> None:
        assert tool_loaded_key("sess-001", "grep") == "tool:loaded:sess-001:grep"

    def test_starts_with_prefix(self) -> None:
        assert tool_loaded_key("s", "t").startswith("tool:loaded:")

    def test_contains_session_id(self) -> None:
        assert "my-session" in tool_loaded_key("my-session", "tool")

    def test_contains_tool_name(self) -> None:
        assert "bash" in tool_loaded_key("sess", "bash")

    def test_different_sessions_produce_different_keys(self) -> None:
        assert tool_loaded_key("s1", "t") != tool_loaded_key("s2", "t")

    def test_different_tools_produce_different_keys(self) -> None:
        assert tool_loaded_key("s", "t1") != tool_loaded_key("s", "t2")


class TestToolLruKey:
    def test_basic(self) -> None:
        assert tool_lru_key("sess-001") == "tool:lru:sess-001"

    def test_starts_with_prefix(self) -> None:
        assert tool_lru_key("any").startswith("tool:lru:")

    def test_contains_session_id(self) -> None:
        assert "my-session" in tool_lru_key("my-session")

    def test_different_sessions_produce_different_keys(self) -> None:
        assert tool_lru_key("s1") != tool_lru_key("s2")


class TestThrottleKey:
    def test_basic(self) -> None:
        assert throttle_key("llm_call", "user-123") == "throttle:llm_call:user-123"

    def test_starts_with_prefix(self) -> None:
        assert throttle_key("scope", "id").startswith("throttle:")

    def test_contains_scope(self) -> None:
        assert "webhook" in throttle_key("webhook", "ip")

    def test_contains_identifier(self) -> None:
        assert "192.168.1.1" in throttle_key("ip", "192.168.1.1")

    def test_different_scopes_produce_different_keys(self) -> None:
        assert throttle_key("s1", "id") != throttle_key("s2", "id")

    def test_different_identifiers_produce_different_keys(self) -> None:
        assert throttle_key("scope", "id1") != throttle_key("scope", "id2")
