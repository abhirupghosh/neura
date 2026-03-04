"""Tests for Redis key pattern helpers (NEURA-270, NEURA-382)."""

from __future__ import annotations

from unittest.mock import patch

import pytest

from neura.redis_keys import (
    _prefix,
    _prefix_pattern,
    agent_mailbox_key,
    browser_test_run_key,
    browser_test_stream_key,
    dedup_key,
    flow_run_key,
    mcp_health_key,
    mcp_tools_key,
    memory_chat_key,
    memory_repo_key,
    memory_user_key,
    pr_lock_key,
    queue_dedup_key,
    queue_pr_lock_key,
    session_key,
    stream_key,
    taskboard_agent_key,
    taskboard_task_key,
    throttle_key,
    token_usage_key,
    tool_category_key,
    tool_loaded_key,
    tool_lru_key,
)


def _mock_settings(prefix: str = ""):
    from neura.config import Settings

    return Settings(
        _env_file=None,
        GITHUB_WEBHOOK_SECRET="test",
        REDIS_KEY_PREFIX=prefix,
    )


@pytest.fixture
def no_prefix():
    with patch("neura.redis_keys.get_settings", return_value=_mock_settings("")):
        yield


@pytest.fixture
def agent_prefix():
    with patch("neura.redis_keys.get_settings", return_value=_mock_settings("agent-1")):
        yield


class TestPrefixFunction:
    def test_no_prefix(self, no_prefix: None) -> None:
        assert _prefix("session:abc") == "session:abc"

    def test_with_prefix(self, agent_prefix: None) -> None:
        assert _prefix("session:abc") == "agent-1:session:abc"

    def test_empty_key(self, agent_prefix: None) -> None:
        assert _prefix("") == "agent-1:"

    def test_nested_colons(self, agent_prefix: None) -> None:
        assert _prefix("a:b:c") == "agent-1:a:b:c"


class TestPrefixPattern:
    def test_no_prefix(self, no_prefix: None) -> None:
        assert _prefix_pattern("session:*") == "session:*"

    def test_with_prefix(self, agent_prefix: None) -> None:
        assert _prefix_pattern("session:*") == "agent-1:session:*"


class TestSessionKey:
    def test_basic(self, no_prefix: None) -> None:
        assert session_key("abc123") == "session:abc123"

    def test_uuid(self, no_prefix: None) -> None:
        assert session_key("550e8400") == "session:550e8400"

    def test_different_ids(self, no_prefix: None) -> None:
        assert session_key("s1") != session_key("s2")


class TestStreamKey:
    def test_basic(self, no_prefix: None) -> None:
        assert stream_key("sess-001") == "stream:sess-001"


class TestPrLockKey:
    def test_basic(self, no_prefix: None) -> None:
        assert pr_lock_key("owner/repo", 42) == "pr_lock:owner/repo:42"


class TestDedupKey:
    def test_basic(self, no_prefix: None) -> None:
        assert dedup_key("pull_request", "o/r:42") == "dedup:pull_request:o/r:42"


class TestMcpHealthKey:
    def test_basic(self, no_prefix: None) -> None:
        assert mcp_health_key("github") == "mcp:github:health"


class TestMcpToolsKey:
    def test_basic(self, no_prefix: None) -> None:
        assert mcp_tools_key("github") == "mcp:github:tools"

    def test_different_from_health(self, no_prefix: None) -> None:
        assert mcp_tools_key("gh") != mcp_health_key("gh")


class TestToolLoadedKey:
    def test_basic(self, no_prefix: None) -> None:
        assert tool_loaded_key("s", "grep") == "tool:loaded:s:grep"


class TestToolLruKey:
    def test_basic(self, no_prefix: None) -> None:
        assert tool_lru_key("s") == "tool:lru:s"


class TestThrottleKey:
    def test_basic(self, no_prefix: None) -> None:
        assert throttle_key("llm", "u1") == "throttle:llm:u1"


class TestToolCategoryKey:
    def test_basic(self, no_prefix: None) -> None:
        assert tool_category_key("coding") == "tool:category:coding"


class TestTokenUsageKey:
    def test_basic(self, no_prefix: None) -> None:
        assert token_usage_key("s1") == "token:usage:s1"


class TestMemoryKeys:
    def test_chat(self, no_prefix: None) -> None:
        assert memory_chat_key("c1") == "memory:chat:c1"

    def test_user(self, no_prefix: None) -> None:
        assert memory_user_key("u1") == "memory:user:u1"

    def test_repo(self, no_prefix: None) -> None:
        assert memory_repo_key("o", "r") == "memory:repo:o/r"


class TestBrowserTestKeys:
    def test_run(self, no_prefix: None) -> None:
        assert browser_test_run_key("r1") == "browser_test:run:r1"

    def test_stream(self, no_prefix: None) -> None:
        assert browser_test_stream_key("r1") == "browser_test:stream:r1"


class TestCommsKeys:
    def test_mailbox(self, no_prefix: None) -> None:
        assert agent_mailbox_key("a1") == "agent:mailbox:a1"

    def test_task(self, no_prefix: None) -> None:
        assert taskboard_task_key("t1") == "taskboard:task:t1"

    def test_agent_tasks(self, no_prefix: None) -> None:
        assert taskboard_agent_key("a1") == "taskboard:agent:a1"

    def test_flow_run(self, no_prefix: None) -> None:
        assert flow_run_key("fr1") == "flow:run:fr1"


class TestQueueKeys:
    def test_dedup(self, no_prefix: None) -> None:
        assert queue_dedup_key("o/r", 42, "pr", "opened") == "dedup:o/r:42:pr:opened"

    def test_prlock(self, no_prefix: None) -> None:
        assert queue_pr_lock_key("o/r:42") == "prlock:o/r:42"


class TestAllKeysWithPrefix:
    def test_session(self, agent_prefix: None) -> None:
        assert session_key("abc") == "agent-1:session:abc"

    def test_stream(self, agent_prefix: None) -> None:
        assert stream_key("abc") == "agent-1:stream:abc"

    def test_pr_lock(self, agent_prefix: None) -> None:
        assert pr_lock_key("o/r", 42) == "agent-1:pr_lock:o/r:42"

    def test_dedup(self, agent_prefix: None) -> None:
        assert dedup_key("pr", "id") == "agent-1:dedup:pr:id"

    def test_mcp_health(self, agent_prefix: None) -> None:
        assert mcp_health_key("gh") == "agent-1:mcp:gh:health"

    def test_mcp_tools(self, agent_prefix: None) -> None:
        assert mcp_tools_key("gh") == "agent-1:mcp:gh:tools"

    def test_tool_loaded(self, agent_prefix: None) -> None:
        assert tool_loaded_key("s", "t") == "agent-1:tool:loaded:s:t"

    def test_tool_lru(self, agent_prefix: None) -> None:
        assert tool_lru_key("s") == "agent-1:tool:lru:s"

    def test_tool_category(self, agent_prefix: None) -> None:
        assert tool_category_key("c") == "agent-1:tool:category:c"

    def test_throttle(self, agent_prefix: None) -> None:
        assert throttle_key("s", "i") == "agent-1:throttle:s:i"

    def test_token_usage(self, agent_prefix: None) -> None:
        assert token_usage_key("s") == "agent-1:token:usage:s"

    def test_memory_chat(self, agent_prefix: None) -> None:
        assert memory_chat_key("c1") == "agent-1:memory:chat:c1"

    def test_memory_user(self, agent_prefix: None) -> None:
        assert memory_user_key("u1") == "agent-1:memory:user:u1"

    def test_memory_repo(self, agent_prefix: None) -> None:
        assert memory_repo_key("o", "r") == "agent-1:memory:repo:o/r"

    def test_browser_run(self, agent_prefix: None) -> None:
        assert browser_test_run_key("r") == "agent-1:browser_test:run:r"

    def test_browser_stream(self, agent_prefix: None) -> None:
        assert browser_test_stream_key("r") == "agent-1:browser_test:stream:r"

    def test_mailbox(self, agent_prefix: None) -> None:
        assert agent_mailbox_key("a") == "agent-1:agent:mailbox:a"

    def test_task(self, agent_prefix: None) -> None:
        assert taskboard_task_key("t") == "agent-1:taskboard:task:t"

    def test_agent_tasks(self, agent_prefix: None) -> None:
        assert taskboard_agent_key("a") == "agent-1:taskboard:agent:a"

    def test_flow(self, agent_prefix: None) -> None:
        assert flow_run_key("f") == "agent-1:flow:run:f"

    def test_queue_dedup(self, agent_prefix: None) -> None:
        assert queue_dedup_key("o/r", 1, "pr", "o") == "agent-1:dedup:o/r:1:pr:o"

    def test_queue_prlock(self, agent_prefix: None) -> None:
        assert queue_pr_lock_key("k") == "agent-1:prlock:k"


class TestIsolation:
    def test_different_prefixes(self) -> None:
        sa = _mock_settings("test-a")
        sb = _mock_settings("test-b")
        with patch("neura.redis_keys.get_settings", return_value=sa):
            ka = session_key("123")
        with patch("neura.redis_keys.get_settings", return_value=sb):
            kb = session_key("123")
        assert ka == "test-a:session:123"
        assert kb == "test-b:session:123"
        assert ka != kb

    def test_prefixed_vs_unprefixed(self) -> None:
        sp = _mock_settings("")
        sa = _mock_settings("agent-1")
        with patch("neura.redis_keys.get_settings", return_value=sp):
            kp = session_key("123")
        with patch("neura.redis_keys.get_settings", return_value=sa):
            ka = session_key("123")
        assert kp == "session:123"
        assert ka == "agent-1:session:123"
        assert kp != ka
