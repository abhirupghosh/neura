"""Tests for Claude CLI command builder and message parser."""

from __future__ import annotations

from neura.agents.cli.claude_cli import (
    ClaudeAssistantMessage,
    ClaudeInitMessage,
    ClaudeResultMessage,
    ClaudeSpawnConfig,
    ClaudeUserMessage,
    PermissionMode,
    build_claude_args,
    compose_system_prompt,
    parse_claude_message,
)


class TestPermissionMode:
    def test_values(self):
        assert PermissionMode.DEFAULT == "default"
        assert PermissionMode.PLAN == "plan"
        assert PermissionMode.DANGEROUSLY_SKIP == "dangerously-skip-permissions"

    def test_is_str_enum(self):
        assert isinstance(PermissionMode.DEFAULT, str)


class TestClaudeSpawnConfig:
    def test_defaults(self):
        config = ClaudeSpawnConfig(prompt="hello", cwd="/tmp")
        assert config.prompt == "hello"
        assert config.cwd == "/tmp"
        assert config.model is None
        assert config.permission_mode == PermissionMode.DANGEROUSLY_SKIP
        assert config.system_prompt_append is None
        assert config.resume_session_id is None
        assert config.mcp_config_path is None
        assert config.max_turns is None

    def test_custom_values(self):
        config = ClaudeSpawnConfig(
            prompt="test",
            cwd="/work",
            model="opus",
            permission_mode=PermissionMode.PLAN,
            max_turns=5,
        )
        assert config.model == "opus"
        assert config.permission_mode == PermissionMode.PLAN
        assert config.max_turns == 5


class TestBuildClaudeArgs:
    def test_basic_args(self):
        config = ClaudeSpawnConfig(prompt="hello", cwd="/tmp")
        args = build_claude_args(config)
        assert args[:4] == ["claude", "--verbose", "--output-format", "stream-json"]
        assert "-p" in args
        assert "hello" in args

    def test_prompt_is_last(self):
        config = ClaudeSpawnConfig(prompt="my prompt", cwd="/tmp")
        args = build_claude_args(config)
        assert args[-1] == "my prompt"
        assert args[-2] == "-p"

    def test_with_model(self):
        config = ClaudeSpawnConfig(prompt="test", cwd="/tmp", model="opus")
        args = build_claude_args(config)
        assert "--model" in args
        idx = args.index("--model")
        assert args[idx + 1] == "opus"

    def test_dangerously_skip_permissions(self):
        config = ClaudeSpawnConfig(
            prompt="test",
            cwd="/tmp",
            permission_mode=PermissionMode.DANGEROUSLY_SKIP,
        )
        args = build_claude_args(config)
        assert "--dangerously-skip-permissions" in args

    def test_default_permission_mode_no_skip(self):
        config = ClaudeSpawnConfig(
            prompt="test",
            cwd="/tmp",
            permission_mode=PermissionMode.DEFAULT,
        )
        args = build_claude_args(config)
        assert "--dangerously-skip-permissions" not in args

    def test_plan_permission_mode(self):
        config = ClaudeSpawnConfig(
            prompt="test",
            cwd="/tmp",
            permission_mode=PermissionMode.PLAN,
        )
        args = build_claude_args(config)
        assert "--dangerously-skip-permissions" not in args

    def test_resume_session(self):
        config = ClaudeSpawnConfig(
            prompt="test",
            cwd="/tmp",
            resume_session_id="abc-123",
        )
        args = build_claude_args(config)
        assert "--resume" in args
        idx = args.index("--resume")
        assert args[idx + 1] == "abc-123"

    def test_system_prompt_not_added_on_resume(self):
        config = ClaudeSpawnConfig(
            prompt="test",
            cwd="/tmp",
            resume_session_id="abc-123",
            system_prompt_append="extra context",
        )
        args = build_claude_args(config)
        assert "--append-system-prompt" not in args

    def test_system_prompt_added_on_fresh(self):
        config = ClaudeSpawnConfig(
            prompt="test",
            cwd="/tmp",
            system_prompt_append="extra context",
        )
        args = build_claude_args(config)
        assert "--append-system-prompt" in args
        idx = args.index("--append-system-prompt")
        assert args[idx + 1] == "extra context"

    def test_mcp_config(self):
        config = ClaudeSpawnConfig(
            prompt="test",
            cwd="/tmp",
            mcp_config_path="/tmp/mcp.json",
        )
        args = build_claude_args(config)
        assert "--mcp-config" in args
        idx = args.index("--mcp-config")
        assert args[idx + 1] == "/tmp/mcp.json"

    def test_max_turns(self):
        config = ClaudeSpawnConfig(prompt="test", cwd="/tmp", max_turns=10)
        args = build_claude_args(config)
        assert "--max-turns" in args
        idx = args.index("--max-turns")
        assert args[idx + 1] == "10"

    def test_no_max_turns_by_default(self):
        config = ClaudeSpawnConfig(prompt="test", cwd="/tmp")
        args = build_claude_args(config)
        assert "--max-turns" not in args

    def test_all_options_combined(self):
        config = ClaudeSpawnConfig(
            prompt="do something",
            cwd="/work",
            model="sonnet",
            permission_mode=PermissionMode.DANGEROUSLY_SKIP,
            system_prompt_append="be careful",
            mcp_config_path="/tmp/mcp.json",
            max_turns=3,
        )
        args = build_claude_args(config)
        assert "--model" in args
        assert "--dangerously-skip-permissions" in args
        assert "--append-system-prompt" in args
        assert "--mcp-config" in args
        assert "--max-turns" in args
        assert args[-1] == "do something"


class TestComposeSystemPrompt:
    def test_basic_prompt(self):
        result = compose_system_prompt("owner/repo", "Fix the bug")
        assert "owner/repo" in result
        assert "Fix the bug" in result

    def test_with_extra_context(self):
        result = compose_system_prompt("owner/repo", "Fix bug", "PR #42")
        assert "PR #42" in result
        assert "owner/repo" in result

    def test_without_extra_context(self):
        result = compose_system_prompt("org/project", "Add tests")
        assert "org/project" in result
        assert "Add tests" in result
        assert "Context:" not in result


class TestClaudeInitMessage:
    def test_defaults(self):
        msg = ClaudeInitMessage(session_id="s1")
        assert msg.session_id == "s1"
        assert msg.tools == []
        assert msg.model == ""

    def test_with_tools(self):
        msg = ClaudeInitMessage(
            session_id="s2",
            tools=[{"name": "bash"}],
            model="claude-opus",
        )
        assert len(msg.tools) == 1
        assert msg.model == "claude-opus"


class TestClaudeResultMessage:
    def test_defaults(self):
        msg = ClaudeResultMessage()
        assert msg.result == ""
        assert msg.is_error is False
        assert msg.duration_ms == 0
        assert msg.cost_usd == 0.0
        assert msg.session_id == ""


class TestParseClaudeMessage:
    def test_init_message(self):
        data = {
            "type": "system",
            "subtype": "init",
            "session_id": "sess-123",
            "tools": [{"name": "bash"}],
            "model": "claude-opus",
        }
        result = parse_claude_message(data)
        assert isinstance(result, ClaudeInitMessage)
        assert result.session_id == "sess-123"
        assert result.model == "claude-opus"
        assert len(result.tools) == 1

    def test_system_non_init(self):
        """system messages with subtype != init should be assistant."""
        data = {"type": "system", "subtype": "other"}
        result = parse_claude_message(data)
        assert isinstance(result, ClaudeAssistantMessage)

    def test_assistant_message(self):
        data = {
            "type": "assistant",
            "message": {
                "content": [{"type": "text", "text": "Hello"}],
            },
        }
        result = parse_claude_message(data)
        assert isinstance(result, ClaudeAssistantMessage)
        assert len(result.content) == 1
        assert result.content[0]["text"] == "Hello"

    def test_assistant_message_multiple_blocks(self):
        data = {
            "type": "assistant",
            "message": {
                "content": [
                    {"type": "text", "text": "Part 1"},
                    {"type": "tool_use", "name": "bash"},
                ],
            },
        }
        result = parse_claude_message(data)
        assert isinstance(result, ClaudeAssistantMessage)
        assert len(result.content) == 2

    def test_user_message(self):
        data = {
            "type": "user",
            "message": {
                "content": [{"type": "tool_result", "content": "OK"}],
            },
        }
        result = parse_claude_message(data)
        assert isinstance(result, ClaudeUserMessage)
        assert len(result.content) == 1

    def test_result_message(self):
        data = {
            "type": "result",
            "result": "Done",
            "is_error": False,
            "duration_ms": 5000,
            "cost_usd": 0.05,
            "session_id": "sess-123",
        }
        result = parse_claude_message(data)
        assert isinstance(result, ClaudeResultMessage)
        assert result.result == "Done"
        assert result.is_error is False
        assert result.cost_usd == 0.05
        assert result.duration_ms == 5000
        assert result.session_id == "sess-123"

    def test_error_result_message(self):
        data = {
            "type": "result",
            "result": "Error occurred",
            "is_error": True,
        }
        result = parse_claude_message(data)
        assert isinstance(result, ClaudeResultMessage)
        assert result.is_error is True
        assert result.result == "Error occurred"

    def test_result_message_defaults(self):
        data = {"type": "result"}
        result = parse_claude_message(data)
        assert isinstance(result, ClaudeResultMessage)
        assert result.result == ""
        assert result.is_error is False
        assert result.duration_ms == 0
        assert result.cost_usd == 0.0

    def test_unknown_message_type(self):
        data = {"type": "unknown_type", "data": "something"}
        result = parse_claude_message(data)
        assert isinstance(result, ClaudeAssistantMessage)
        assert result.content == []

    def test_empty_data(self):
        data = {}
        result = parse_claude_message(data)
        assert isinstance(result, ClaudeAssistantMessage)

    def test_assistant_missing_message_key(self):
        data = {"type": "assistant"}
        result = parse_claude_message(data)
        assert isinstance(result, ClaudeAssistantMessage)
        assert result.content == []

    def test_user_missing_message_key(self):
        data = {"type": "user"}
        result = parse_claude_message(data)
        assert isinstance(result, ClaudeUserMessage)
        assert result.content == []
