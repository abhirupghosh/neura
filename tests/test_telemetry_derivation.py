"""Pure-Python unit tests for the EventDerivationService (NEURA-647).

Exercises :func:`neura.telemetry.derivation.derive` against
representative payload shapes for the core daemon event types × both
providers. Every fixture is anonymised from a real sample observed
against the prod telemetry DB (queries documented in the PR body):
agent identifiers, file paths, branch names, and UUIDs are replaced
with deterministic stand-ins so the tests run hermetically.

No DB I/O. ``derive`` is a pure function — these tests live alongside
the existing ``tests/test_telemetry_helpers.py`` unit suite, not the
integration suite.

Coverage matrix (per ADR-0023 column contract):

* **Claude** — assistant_message (tokens + tool_use Bash + Read +
  Skill + TaskCreate subagent), user_message (slash command, tool_result
  error), system_message (api_error, preload skill detection), hook_event
  (blocking + non-blocking), tool_call (fallback flat shape), plan_update,
  interruption, tool_denial, agent_question, subagent_spawn,
  permission_mode_change.
* **Codex** — tool_call (exec_command shell + file_path via view_image),
  tool_result (shell_nonzero_exit, error string match), user_message
  (slash command), assistant_message (operation_name only — tokens
  null per MVP), interruption.

Each test sets only the fields it cares about; the rest of the
``FactEvent`` is allowed to be at defaults.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

import pytest

from neura.telemetry.derivation import (
    FactEvent,
    TaxonomyEntry,
    carry_usage_model,
    dedupe_usage,
    derive,
)

# ---------------------------------------------------------------------------
# Test fixtures — taxonomy + canonical IDs
# ---------------------------------------------------------------------------


@pytest.fixture
def taxonomy() -> dict[tuple[str, str], TaxonomyEntry]:
    """Subset of the migration-003 seed sufficient for these tests."""
    return {
        ("claude", "Bash"): TaxonomyEntry("shell", "shell"),
        ("claude", "Read"): TaxonomyEntry("file_read", "filesystem"),
        ("claude", "Edit"): TaxonomyEntry("file_edit", "filesystem"),
        ("claude", "Write"): TaxonomyEntry("file_write", "filesystem"),
        ("claude", "Glob"): TaxonomyEntry("search", "search"),
        ("claude", "TaskCreate"): TaxonomyEntry("subagent_spawn", "agent"),
        ("claude", "Skill"): TaxonomyEntry("skill_invoke", "agent"),
        ("claude", "WebFetch"): TaxonomyEntry("web_fetch", "network"),
        ("codex", "exec_command"): TaxonomyEntry("shell", "shell"),
        ("codex", "spawn_agent"): TaxonomyEntry("subagent_spawn", "agent"),
        ("codex", "view_image"): TaxonomyEntry("file_read", "filesystem"),
        ("grok", "read_file"): TaxonomyEntry("file_read", "filesystem"),
    }


_VALID_UUID = "0ba78b8a-35d0-4c97-84a8-3dd05d68f3a8"
_PARENT_UUID = "4760be90-3eb2-4f49-8264-0e1e5082e208"
_SESSION_UUID = "00000000-0000-0000-0000-000000000aaa"
_EVENT_UUID = "00000000-0000-0000-0000-000000000bbb"


def _derive(
    *,
    event_type: str,
    provider: str,
    payload: dict[str, Any],
    taxonomy: dict[tuple[str, str], TaxonomyEntry],
    repo_name: str | None = "neura",
    branch: str | None = "feat/x",
) -> FactEvent:
    """Thin helper — fills in the identity columns with stable test UUIDs."""
    return derive(
        event_id=_EVENT_UUID,
        session_id=_SESSION_UUID,
        user_id="user-x",
        repo_name=repo_name,
        branch=branch,
        occurred_at=datetime(2026, 5, 30, 12, 0, 0, tzinfo=UTC),
        event_type=event_type,
        provider=provider,
        payload=payload,
        taxonomy=taxonomy,
    )


# ---------------------------------------------------------------------------
# Claude assistant_message
# ---------------------------------------------------------------------------


class TestClaudeAssistantMessage:
    """Anthropic ``message`` shape: usage tokens + content[].tool_use."""

    def test_lifts_usage_tokens_and_model(self, taxonomy):
        payload = {
            "type": "assistant",
            "message": {
                "model": "claude-opus-4-7",
                "usage": {
                    "input_tokens": 5,
                    "output_tokens": 10,
                    "cache_read_input_tokens": 100,
                    "cache_creation_input_tokens": 20,
                },
                "content": [{"type": "text", "text": "hello"}],
            },
        }
        fact = _derive(
            event_type="assistant_message",
            provider="claude",
            payload=payload,
            taxonomy=taxonomy,
        )
        assert fact.input_tokens == 5
        assert fact.output_tokens == 10
        assert fact.cache_read_tokens == 100
        assert fact.cache_create_tokens == 20
        assert fact.gen_ai_system == "anthropic"
        assert fact.gen_ai_operation_name == "chat"
        assert fact.gen_ai_request_model == "claude-opus-4-7"
        assert fact.gen_ai_response_model == "claude-opus-4-7"

    def test_bash_tool_use_classifies_command(self, taxonomy):
        payload = {
            "message": {
                "content": [
                    {
                        "type": "tool_use",
                        "id": "toolu_01ABC",
                        "name": "Bash",
                        "input": {
                            "command": "git status -s",
                            "description": "check working tree",
                        },
                    }
                ],
            },
        }
        fact = _derive(
            event_type="assistant_message",
            provider="claude",
            payload=payload,
            taxonomy=taxonomy,
        )
        assert fact.tool_name_raw == "Bash"
        assert fact.tool_name_canonical == "shell"
        assert fact.bash_command_class == "git"
        assert fact.tool_call_id == "toolu_01ABC"
        assert fact.tool_call_input_hash is not None
        assert len(fact.tool_call_input_hash) == 8

    def test_bash_command_strips_env_prefix(self, taxonomy):
        payload = {
            "message": {
                "content": [
                    {
                        "type": "tool_use",
                        "id": "toolu_X",
                        "name": "Bash",
                        "input": {"command": "DEBUG=1 PYTHONPATH=. pytest -x"},
                    }
                ],
            },
        }
        fact = _derive(
            event_type="assistant_message",
            provider="claude",
            payload=payload,
            taxonomy=taxonomy,
        )
        assert fact.bash_command_class == "pytest"

    def test_bash_command_peels_sudo(self, taxonomy):
        payload = {
            "message": {
                "content": [
                    {
                        "type": "tool_use",
                        "id": "toolu_X",
                        "name": "Bash",
                        "input": {"command": "sudo docker ps"},
                    }
                ],
            },
        }
        fact = _derive(
            event_type="assistant_message",
            provider="claude",
            payload=payload,
            taxonomy=taxonomy,
        )
        assert fact.bash_command_class == "docker"

    def test_read_tool_lifts_file_path(self, taxonomy):
        payload = {
            "message": {
                "content": [
                    {
                        "type": "tool_use",
                        "id": "toolu_R",
                        "name": "Read",
                        "input": {"file_path": "/home/u/code/repo/src/main.py"},
                    }
                ],
            },
        }
        fact = _derive(
            event_type="assistant_message",
            provider="claude",
            payload=payload,
            taxonomy=taxonomy,
        )
        assert fact.tool_name_canonical == "file_read"
        assert fact.file_path == "/home/u/code/repo/src/main.py"
        assert fact.bash_command_class is None

    def test_edit_tool_lifts_file_path(self, taxonomy):
        payload = {
            "message": {
                "content": [
                    {
                        "type": "tool_use",
                        "id": "toolu_E",
                        "name": "Edit",
                        "input": {
                            "file_path": "/tmp/foo.py",
                            "old_string": "x",
                            "new_string": "y",
                            "replace_all": False,
                        },
                    }
                ],
            },
        }
        fact = _derive(
            event_type="assistant_message",
            provider="claude",
            payload=payload,
            taxonomy=taxonomy,
        )
        assert fact.tool_name_canonical == "file_edit"
        assert fact.file_path == "/tmp/foo.py"

    def test_skill_tool_marks_skill_source_tool(self, taxonomy):
        payload = {
            "message": {
                "content": [
                    {
                        "type": "tool_use",
                        "id": "toolu_S",
                        "name": "Skill",
                        "input": {"name": "ship", "args": ""},
                    }
                ],
            },
        }
        fact = _derive(
            event_type="assistant_message",
            provider="claude",
            payload=payload,
            taxonomy=taxonomy,
        )
        assert fact.skill_name == "ship"
        assert fact.skill_source == "tool"
        assert fact.tool_name_canonical == "skill_invoke"

    def test_task_create_lifts_subagent_type(self, taxonomy):
        payload = {
            "message": {
                "content": [
                    {
                        "type": "tool_use",
                        "id": "toolu_T",
                        "name": "TaskCreate",
                        "input": {
                            "subagent_type": "backend",
                            "description": "implement endpoint",
                        },
                    }
                ],
            },
        }
        fact = _derive(
            event_type="assistant_message",
            provider="claude",
            payload=payload,
            taxonomy=taxonomy,
        )
        assert fact.tool_name_canonical == "subagent_spawn"
        assert fact.subagent_type == "backend"

    def test_lineage_signals(self, taxonomy):
        payload = {
            "parentUuid": _PARENT_UUID,
            "isSidechain": True,
            "message": {"content": []},
        }
        fact = _derive(
            event_type="assistant_message",
            provider="claude",
            payload=payload,
            taxonomy=taxonomy,
        )
        assert fact.parent_event_id == _PARENT_UUID
        assert fact.is_sidechain is True

    def test_invalid_parent_uuid_stays_null(self, taxonomy):
        """Malformed daemon payload must NOT push junk into the typed UUID column."""
        payload = {"parentUuid": "not-a-uuid", "message": {"content": []}}
        fact = _derive(
            event_type="assistant_message",
            provider="claude",
            payload=payload,
            taxonomy=taxonomy,
        )
        assert fact.parent_event_id is None

    def test_unknown_tool_falls_back_to_other(self, taxonomy):
        payload = {
            "message": {
                "content": [
                    {
                        "type": "tool_use",
                        "id": "toolu_Q",
                        "name": "SomeNewToolThatDoesntExist",
                        "input": {},
                    }
                ],
            },
        }
        fact = _derive(
            event_type="assistant_message",
            provider="claude",
            payload=payload,
            taxonomy=taxonomy,
        )
        assert fact.tool_name_raw == "SomeNewToolThatDoesntExist"
        assert fact.tool_name_canonical == "other"

    def test_mcp_tool_falls_back_to_mcp_call(self, taxonomy):
        payload = {
            "message": {
                "content": [
                    {
                        "type": "tool_use",
                        "id": "toolu_M",
                        "name": "mcp__linear__list_issues",
                        "input": {"query": "open"},
                    }
                ],
            },
        }
        fact = _derive(
            event_type="assistant_message",
            provider="claude",
            payload=payload,
            taxonomy=taxonomy,
        )
        assert fact.tool_name_canonical == "mcp_call"


# ---------------------------------------------------------------------------
# Claude user_message
# ---------------------------------------------------------------------------


class TestClaudeUserMessage:
    """Tool_result error detection + slash command capture."""

    def test_tool_result_error_marks_error_type(self, taxonomy):
        payload = {
            "message": {
                "content": [
                    {
                        "type": "tool_result",
                        "tool_use_id": "toolu_01ERR",
                        "is_error": True,
                        "content": "fatal: not a git repository",
                    }
                ],
            },
        }
        fact = _derive(
            event_type="user_message",
            provider="claude",
            payload=payload,
            taxonomy=taxonomy,
        )
        assert fact.error_type == "tool_error"
        assert fact.tool_call_id == "toolu_01ERR"

    def test_tool_result_success_no_error(self, taxonomy):
        payload = {
            "message": {
                "content": [
                    {
                        "type": "tool_result",
                        "tool_use_id": "toolu_OK",
                        "is_error": False,
                        "content": "ok",
                    }
                ],
            },
        }
        fact = _derive(
            event_type="user_message",
            provider="claude",
            payload=payload,
            taxonomy=taxonomy,
        )
        assert fact.error_type is None

    def test_slash_command_tag_captured(self, taxonomy):
        # Claude wraps user-typed slash commands in this XML-ish tag.
        payload = {
            "message": {
                "content": [
                    {
                        "type": "text",
                        "text": (
                            "<command-name>/ship</command-name>"
                            "<command-message>ship</command-message>"
                        ),
                    }
                ],
            },
        }
        fact = _derive(
            event_type="user_message",
            provider="claude",
            payload=payload,
            taxonomy=taxonomy,
        )
        assert fact.slash_command == "ship"
        assert fact.skill_name == "ship"
        assert fact.skill_source == "slash"

    def test_path_prefix_not_treated_as_slash_command(self, taxonomy):
        payload = {"message": {"content": "/home/u/code is great"}}
        fact = _derive(
            event_type="user_message",
            provider="claude",
            payload=payload,
            taxonomy=taxonomy,
        )
        assert fact.slash_command is None


# ---------------------------------------------------------------------------
# Claude system_message
# ---------------------------------------------------------------------------


class TestClaudeSystemMessage:
    """Subtype routing + preload-skill detection."""

    def test_api_error_subtype_marks_error_type(self, taxonomy):
        payload = {"subtype": "api_error", "content": "overloaded"}
        fact = _derive(
            event_type="system_message",
            provider="claude",
            payload=payload,
            taxonomy=taxonomy,
        )
        assert fact.error_type == "api_error"

    def test_informational_subtype_no_error(self, taxonomy):
        payload = {"subtype": "away_summary", "content": "..."}
        fact = _derive(
            event_type="system_message",
            provider="claude",
            payload=payload,
            taxonomy=taxonomy,
        )
        assert fact.error_type is None

    def test_preload_skill_detected_from_content(self, taxonomy):
        payload = {
            "subtype": "startup",
            "content": "Loading Skill::neura-dev-workflow now",
        }
        fact = _derive(
            event_type="system_message",
            provider="claude",
            payload=payload,
            taxonomy=taxonomy,
        )
        assert fact.skill_name == "neura-dev-workflow"
        assert fact.skill_source == "preload"


# ---------------------------------------------------------------------------
# Claude hook_event
# ---------------------------------------------------------------------------


class TestClaudeHookEvent:
    """Hook outcome routing — non-error vs. blocking vs. non-blocking."""

    def test_hook_success_sets_outcome_no_error(self, taxonomy):
        payload = {
            "attachment": {
                "type": "hook_success",
                "hookName": "PostToolUse:Bash",
                "stdout": "ok",
                "exitCode": 0,
            },
        }
        fact = _derive(
            event_type="hook_event",
            provider="claude",
            payload=payload,
            taxonomy=taxonomy,
        )
        assert fact.hook_outcome == "hook_success"
        assert fact.error_type is None

    def test_hook_blocking_error_marks_error_and_denied_reason(self, taxonomy):
        payload = {
            "attachment": {
                "type": "hook_blocking_error",
                "hookName": "PreToolUse:Edit",
                "stderr": "Refusing to edit on main branch",
                "stdout": "",
            },
        }
        fact = _derive(
            event_type="hook_event",
            provider="claude",
            payload=payload,
            taxonomy=taxonomy,
        )
        assert fact.hook_outcome == "hook_blocking_error"
        assert fact.error_type == "hook_blocking_error"
        assert fact.denied_reason == "Refusing to edit on main branch"

    def test_hook_non_blocking_error_marks_error_no_reason(self, taxonomy):
        payload = {
            "attachment": {
                "type": "hook_non_blocking_error",
                "hookName": "PostToolUse:Write",
                "stderr": "warning: large diff",
            },
        }
        fact = _derive(
            event_type="hook_event",
            provider="claude",
            payload=payload,
            taxonomy=taxonomy,
        )
        assert fact.hook_outcome == "hook_non_blocking_error"
        assert fact.error_type == "hook_non_blocking_error"


# ---------------------------------------------------------------------------
# Claude tool_call (flat fallback shape)
# ---------------------------------------------------------------------------


class TestClaudeToolCall:
    """The bare ``{tool, args}`` shape — daemon-emitted fallback."""

    def test_flat_tool_call_canonicalised(self, taxonomy):
        payload = {"tool": "Bash", "args": "ls -la"}
        fact = _derive(
            event_type="tool_call",
            provider="claude",
            payload=payload,
            taxonomy=taxonomy,
        )
        assert fact.tool_name_raw == "Bash"
        assert fact.tool_name_canonical == "shell"
        assert fact.tool_call_input_hash is not None


# ---------------------------------------------------------------------------
# Claude misc event types
# ---------------------------------------------------------------------------


class TestClaudeMiscEventTypes:
    """plan_update, interruption, tool_denial, agent_question,
    subagent_spawn, permission_mode_change."""

    def test_plan_update_keeps_lineage_only(self, taxonomy):
        payload = {
            "parentUuid": _PARENT_UUID,
            "attachment": {"type": "task_reminder", "content": []},
        }
        fact = _derive(
            event_type="plan_update",
            provider="claude",
            payload=payload,
            taxonomy=taxonomy,
        )
        assert fact.parent_event_id == _PARENT_UUID
        assert fact.error_type is None

    def test_interruption_marks_user_interrupt(self, taxonomy):
        fact = _derive(
            event_type="interruption",
            provider="claude",
            payload={},
            taxonomy=taxonomy,
        )
        assert fact.error_type == "user_interrupt"
        assert fact.gen_ai_operation_name == "session.cancel"

    def test_tool_denial_marks_tool_denied_with_reason(self, taxonomy):
        payload = {"reason": "user said no"}
        fact = _derive(
            event_type="tool_denial",
            provider="claude",
            payload=payload,
            taxonomy=taxonomy,
        )
        assert fact.error_type == "tool_denied"
        assert fact.denied_reason == "user said no"

    def test_tool_denial_without_reason_falls_back_to_sentinel(self, taxonomy):
        fact = _derive(
            event_type="tool_denial",
            provider="claude",
            payload={},
            taxonomy=taxonomy,
        )
        assert fact.error_type == "tool_denied"
        assert fact.denied_reason == "denied"

    def test_agent_question_marks_operation_name(self, taxonomy):
        fact = _derive(
            event_type="agent_question",
            provider="claude",
            payload={},
            taxonomy=taxonomy,
        )
        assert fact.gen_ai_operation_name == "assistant.question"

    def test_subagent_spawn_lifts_subagent_type(self, taxonomy):
        payload = {"subagent_type": "frontend"}
        fact = _derive(
            event_type="subagent_spawn",
            provider="claude",
            payload=payload,
            taxonomy=taxonomy,
        )
        assert fact.subagent_type == "frontend"

    def test_permission_mode_change_records_mode_label(self, taxonomy):
        payload = {"mode": "acceptAll"}
        fact = _derive(
            event_type="permission_mode_change",
            provider="claude",
            payload=payload,
            taxonomy=taxonomy,
        )
        assert fact.denied_reason == "mode=acceptAll"


# ---------------------------------------------------------------------------
# Codex extractors
# ---------------------------------------------------------------------------


class TestCodexToolCall:
    """Codex tool_call: nested envelope, JSON-string arguments."""

    def test_exec_command_canonicalises_and_classifies(self, taxonomy):
        payload = {
            "type": "response_item",
            "payload": {
                "type": "function_call",
                "name": "exec_command",
                "call_id": "call_xyz123",
                "arguments": ('{"cmd":"git status -s","workdir":"/repo","yield_time_ms":1000}'),
            },
        }
        fact = _derive(
            event_type="tool_call",
            provider="codex",
            payload=payload,
            taxonomy=taxonomy,
        )
        assert fact.tool_name_raw == "exec_command"
        assert fact.tool_name_canonical == "shell"
        assert fact.bash_command_class == "git"
        assert fact.tool_call_id == "call_xyz123"
        assert fact.tool_call_input_hash is not None

    def test_view_image_lifts_file_path(self, taxonomy):
        payload = {
            "type": "response_item",
            "payload": {
                "type": "function_call",
                "name": "view_image",
                "call_id": "call_img1",
                "arguments": '{"file_path":"/tmp/screenshot.png"}',
            },
        }
        fact = _derive(
            event_type="tool_call",
            provider="codex",
            payload=payload,
            taxonomy=taxonomy,
        )
        assert fact.tool_name_canonical == "file_read"
        assert fact.file_path == "/tmp/screenshot.png"

    def test_spawn_agent_unknown_subagent_type_stays_null(self, taxonomy):
        """Codex's spawn_agent doesn't always emit ``subagent_type``."""
        payload = {
            "type": "response_item",
            "payload": {
                "type": "function_call",
                "name": "spawn_agent",
                "call_id": "call_sub1",
                "arguments": '{"instructions":"do the thing"}',
            },
        }
        fact = _derive(
            event_type="tool_call",
            provider="codex",
            payload=payload,
            taxonomy=taxonomy,
        )
        assert fact.tool_name_canonical == "subagent_spawn"
        assert fact.subagent_type is None

    def test_unparseable_arguments_still_hashes(self, taxonomy):
        """Malformed JSON in arguments shouldn't crash; raw-string hash falls in."""
        payload = {
            "type": "response_item",
            "payload": {
                "type": "function_call",
                "name": "exec_command",
                "call_id": "call_bad",
                "arguments": "not-json-at-all",
            },
        }
        fact = _derive(
            event_type="tool_call",
            provider="codex",
            payload=payload,
            taxonomy=taxonomy,
        )
        assert fact.tool_call_input_hash is not None
        # bash_command_class needs a dict input — falls back to None.
        assert fact.bash_command_class is None


class TestCodexToolResult:
    """Codex tool_result: error string match in output text."""

    def test_shell_nonzero_exit_detected(self, taxonomy):
        payload = {
            "type": "response_item",
            "payload": {
                "type": "function_call_output",
                "output": (
                    "Chunk ID: abc\nWall time: 0.01 seconds\n"
                    "Process exited with code 1\nOutput:\nerror: bad"
                ),
            },
        }
        fact = _derive(
            event_type="tool_result",
            provider="codex",
            payload=payload,
            taxonomy=taxonomy,
        )
        assert fact.error_type == "shell_nonzero_exit"

    def test_clean_exit_no_error(self, taxonomy):
        payload = {
            "type": "response_item",
            "payload": {
                "type": "function_call_output",
                "output": (
                    "Chunk ID: abc\nWall time: 0.01 seconds\n"
                    "Process exited with code 0\nOutput:\nok"
                ),
            },
        }
        fact = _derive(
            event_type="tool_result",
            provider="codex",
            payload=payload,
            taxonomy=taxonomy,
        )
        assert fact.error_type is None

    def test_traceback_in_output_detected(self, taxonomy):
        payload = {
            "type": "response_item",
            "payload": {
                "type": "function_call_output",
                "output": "Traceback (most recent call last): ...",
            },
        }
        fact = _derive(
            event_type="tool_result",
            provider="codex",
            payload=payload,
            taxonomy=taxonomy,
        )
        assert fact.error_type == "tool_error"


class TestCodexUserMessage:
    """Codex user_message: slash command capture from inner text."""

    def test_slash_command_at_start(self, taxonomy):
        payload = {
            "type": "event_msg",
            "payload": {
                "type": "user_message",
                "message": "/log-bug summary",
            },
        }
        fact = _derive(
            event_type="user_message",
            provider="codex",
            payload=payload,
            taxonomy=taxonomy,
        )
        assert fact.slash_command == "log-bug"
        assert fact.skill_source == "slash"

    def test_non_slash_message_no_capture(self, taxonomy):
        payload = {
            "type": "event_msg",
            "payload": {"type": "user_message", "message": "hello world"},
        }
        fact = _derive(
            event_type="user_message",
            provider="codex",
            payload=payload,
            taxonomy=taxonomy,
        )
        assert fact.slash_command is None
        assert fact.speaker == "unknown"


class TestUserMessageSpeaker:
    def test_claude_human_stamps_speaker(self, taxonomy):
        payload = {
            "userType": "external",
            "message": {"role": "user", "content": [{"type": "text", "text": "pull main"}]},
        }
        fact = _derive(
            event_type="user_message",
            provider="claude",
            payload=payload,
            taxonomy=taxonomy,
        )
        assert fact.speaker == "human"

    def test_claude_task_notification_stamps_its_own_speaker(self, taxonomy):
        payload = {
            "userType": "external",
            "origin": {"kind": "task-notification"},
            "promptSource": "system",
            "message": {
                "role": "user",
                "content": "<task-notification>\n<status>completed</status>\n"
                "<summary>Agent finished</summary>\n</task-notification>",
            },
        }
        fact = _derive(
            event_type="user_message",
            provider="claude",
            payload=payload,
            taxonomy=taxonomy,
        )
        assert fact.speaker == "task_notification"

    def test_empty_user_type_stamps_unknown(self, taxonomy):
        payload = {"payload": {"type": "user_message", "message": "hello from grok"}}
        fact = _derive(
            event_type="user_message",
            provider="grok",
            payload=payload,
            taxonomy=taxonomy,
        )
        assert fact.speaker == "unknown"

    def test_assistant_has_no_speaker(self, taxonomy):
        fact = _derive(
            event_type="assistant_message",
            provider="claude",
            payload={"message": {"content": "ok"}},
            taxonomy=taxonomy,
        )
        assert fact.speaker is None


class TestCodexAssistantMessage:
    """Codex assistant_message: chat operation, no tokens (per MVP shape)."""

    def test_marks_chat_operation(self, taxonomy):
        payload = {
            "type": "event_msg",
            "payload": {
                "type": "agent_message",
                "phase": "commentary",
                "message": "Let me think...",
            },
        }
        fact = _derive(
            event_type="assistant_message",
            provider="codex",
            payload=payload,
            taxonomy=taxonomy,
        )
        assert fact.gen_ai_system == "openai"
        assert fact.gen_ai_operation_name == "chat"
        assert fact.input_tokens is None
        assert fact.output_tokens is None


class TestCodexInterruption:
    def test_interruption_marks_user_interrupt(self, taxonomy):
        payload = {
            "type": "event_msg",
            "payload": {"type": "session_cancel"},
        }
        fact = _derive(
            event_type="interruption",
            provider="codex",
            payload=payload,
            taxonomy=taxonomy,
        )
        assert fact.error_type == "user_interrupt"
        assert fact.gen_ai_operation_name == "session.cancel"


# ---------------------------------------------------------------------------
# Cross-cutting concerns
# ---------------------------------------------------------------------------


class TestIdentityAndOTELFields:
    """Every derived row carries the identity + OTEL columns we promised."""

    def test_session_and_event_identity_preserved(self, taxonomy):
        payload = {"message": {"content": []}}
        fact = _derive(
            event_type="assistant_message",
            provider="claude",
            payload=payload,
            taxonomy=taxonomy,
        )
        assert fact.session_id == _SESSION_UUID
        assert fact.source_event_id == _EVENT_UUID
        assert fact.user_id == "user-x"
        assert fact.repo_name == "neura"
        assert fact.branch == "feat/x"

    def test_gen_ai_system_routed_by_provider(self, taxonomy):
        for provider, expected in [("claude", "anthropic"), ("codex", "openai")]:
            fact = _derive(
                event_type="user_message",
                provider=provider,
                payload={"message": {"content": []}}
                if provider == "claude"
                else {"payload": {"type": "user_message", "message": "hi"}},
                taxonomy=taxonomy,
            )
            assert fact.gen_ai_system == expected


class TestInputHashStability:
    """Same input + different key order ⇒ same hash."""

    def test_dict_key_order_doesnt_change_hash(self, taxonomy):
        payload_a = {
            "message": {
                "content": [
                    {
                        "type": "tool_use",
                        "id": "toolu_X",
                        "name": "Bash",
                        "input": {"command": "ls", "description": "list"},
                    }
                ],
            },
        }
        payload_b = {
            "message": {
                "content": [
                    {
                        "type": "tool_use",
                        "id": "toolu_X",
                        "name": "Bash",
                        "input": {"description": "list", "command": "ls"},
                    }
                ],
            },
        }
        fact_a = _derive(
            event_type="assistant_message",
            provider="claude",
            payload=payload_a,
            taxonomy=taxonomy,
        )
        fact_b = _derive(
            event_type="assistant_message",
            provider="claude",
            payload=payload_b,
            taxonomy=taxonomy,
        )
        assert fact_a.tool_call_input_hash == fact_b.tool_call_input_hash


class TestNewEventClasses:
    """New raw event classes still produce generic fact rows."""

    @pytest.mark.parametrize(
        "event_type",
        [
            "session_meta",
            "turn_context",
            "mcp_call",
            "attachment",
            "response_item",
            "event_msg",
            "exec_command_begin",
            "exec_command_end",
            "patch_apply",
            "reasoning",
            "token_usage",
        ],
    )
    def test_new_event_classes_are_derivable(self, taxonomy, event_type):
        fact = _derive(
            event_type=event_type,
            provider="codex",
            payload={"payload": {"type": event_type, "cwd": "/Users/x/code/repo"}},
            taxonomy=taxonomy,
        )

        assert fact.event_type == event_type
        assert fact.session_id == _SESSION_UUID
        assert fact.source_event_id == _EVENT_UUID
        assert fact.gen_ai_system == "openai"
        assert fact.gen_ai_operation_name == "chat"


class TestGrok:
    def test_read_file_tool_call_lifts_target_file(self, taxonomy):
        fact = _derive(
            event_type="assistant_message",
            provider="grok",
            payload={
                "type": "assistant",
                "tool_calls": [
                    {
                        "name": "read_file",
                        "arguments": (
                            '{"target_file":"/home/abhirup/code/neura/src/foo.py"}'
                        ),
                    }
                ],
            },
            taxonomy=taxonomy,
        )
        assert fact.tool_name_raw == "read_file"
        assert fact.tool_name_canonical == "file_read"
        assert fact.file_path == "/home/abhirup/code/neura/src/foo.py"


class TestUnknownProvider:
    """Unknown providers leave provider-specific columns null."""

    def test_unknown_provider_only_sets_identity(self, taxonomy):
        fact = _derive(
            event_type="assistant_message",
            provider="gemini",  # not in _GEN_AI_SYSTEM
            payload={"message": {"content": []}},
            taxonomy=taxonomy,
        )
        assert fact.gen_ai_system is None
        assert fact.tool_name_raw is None
        assert fact.session_id == _SESSION_UUID


# ---------------------------------------------------------------- usage dedupe (035)


def _claude_reply(msg_id: str, block: str) -> dict[str, Any]:
    return {
        "type": "assistant",
        "message": {
            "id": msg_id,
            "model": "claude-opus-4-8",
            "content": [{"type": block}],
            "usage": {
                "input_tokens": 2,
                "output_tokens": 432,
                "cache_read_input_tokens": 24_999,
                "cache_creation_input_tokens": 46_963,
            },
        },
    }


def _codex_token_count(total: int, last_in: int, cached: int) -> dict[str, Any]:
    return {
        "type": "event_msg",
        "payload": {
            "type": "token_count",
            "info": {
                "total_token_usage": {"total_tokens": total},
                "last_token_usage": {
                    "input_tokens": last_in,
                    "cached_input_tokens": cached,
                    "cache_write_input_tokens": 0,
                    "output_tokens": 62,
                },
            },
        },
    }


class TestUsageDedupe:
    def test_claude_reply_id_is_recorded(self, taxonomy):
        fact = _derive(
            event_type="assistant_message",
            provider="claude",
            payload=_claude_reply("msg_1", "thinking"),
            taxonomy=taxonomy,
        )
        assert fact.gen_ai_response_id == "msg_1"
        assert fact.cache_read_tokens == 24_999

    def test_codex_token_count_uses_the_turn_delta(self, taxonomy):
        fact = _derive(
            event_type="token_usage",
            provider="codex",
            payload=_codex_token_count(68_397, 39_000, 29_000),
            taxonomy=taxonomy,
        )
        assert (fact.input_tokens, fact.cache_read_tokens, fact.output_tokens) == (
            39_000,
            29_000,
            62,
        )
        assert fact.cache_create_tokens == 0
        assert fact.gen_ai_response_id == "codex-total:68397"

    def test_codex_rate_limit_only_token_count_has_no_usage(self, taxonomy):
        fact = _derive(
            event_type="token_usage",
            provider="codex",
            payload={"type": "event_msg", "payload": {"type": "token_count", "info": None}},
            taxonomy=taxonomy,
        )
        assert fact.input_tokens is None
        assert fact.gen_ai_response_id is None

    def test_codex_turn_context_names_the_model(self, taxonomy):
        fact = _derive(
            event_type="turn_context",
            provider="codex",
            payload={"type": "turn_context", "payload": {"model": "gpt-6.1-sol"}},
            taxonomy=taxonomy,
        )
        assert fact.gen_ai_request_model == "gpt-6.1-sol"

    def test_repeated_reply_lines_count_once_across_batches(self, taxonomy):
        def fact(msg_id: str, block: str, minute: int) -> FactEvent:
            f = _derive(
                event_type="assistant_message",
                provider="claude",
                payload=_claude_reply(msg_id, block),
                taxonomy=taxonomy,
            )
            f.occurred_at = datetime(2026, 10, 19, 10, minute, tzinfo=UTC)
            return f

        seen: dict = {}
        batch1 = [fact("msg_1", "tool_use", 1), fact("msg_1", "thinking", 0)]
        assert dedupe_usage(batch1, seen) == 1
        # The earliest line keeps the tokens, whatever the list order.
        assert batch1[1].cache_read_tokens == 24_999
        assert batch1[0].cache_read_tokens is None
        batch2 = [fact("msg_1", "tool_use", 2), fact("msg_2", "text", 3)]
        assert dedupe_usage(batch2, seen) == 1
        assert batch2[0].input_tokens is None
        assert batch2[1].input_tokens == 2
        assert set(seen) == {"msg_1", "msg_2"}

    def test_growing_output_tokens_count_at_their_maximum(self, taxonomy):
        """Claude Code's later lines for one reply carry a larger output_tokens."""

        def line(output: int, minute: int) -> FactEvent:
            payload = _claude_reply("msg_9", "tool_use")
            payload["message"]["usage"]["output_tokens"] = output
            f = _derive(
                event_type="assistant_message",
                provider="claude",
                payload=payload,
                taxonomy=taxonomy,
            )
            f.occurred_at = datetime(2026, 10, 19, 11, minute, tzinfo=UTC)
            return f

        seen: dict = {}
        first = [line(8, 0)]
        dedupe_usage(first, seen)
        later = [line(278, 1), line(150, 2)]  # a smaller repeat adds nothing
        dedupe_usage(later, seen)
        facts = first + later
        assert sum(f.output_tokens or 0 for f in facts) == 278
        assert sum(f.cache_read_tokens or 0 for f in facts) == 24_999
        assert later[0].output_tokens == 270 and later[0].input_tokens is None
        assert later[1].output_tokens is None


class TestCodexUsageModel:
    def _fact(self, taxonomy, event_type, payload, minute):
        f = _derive(event_type=event_type, provider="codex", payload=payload, taxonomy=taxonomy)
        f.occurred_at = datetime(2026, 11, 4, 10, minute, tzinfo=UTC)
        return f

    def test_each_turn_prices_at_its_own_model(self, taxonomy):
        def turn(model, minute):
            return self._fact(
                taxonomy,
                "turn_context",
                {"type": "turn_context", "payload": {"model": model}},
                minute,
            )

        def usage(total, minute):
            return self._fact(taxonomy, "token_usage", _codex_token_count(total, 100, 0), minute)

        facts = [usage(300, 5), turn("gpt-6-luna", 4), usage(200, 3), turn("gpt-6.1-sol", 0)]
        assert carry_usage_model(facts, None) == "gpt-6-luna"
        assert facts[2].gen_ai_request_model == "gpt-6.1-sol"
        assert facts[0].gen_ai_request_model == "gpt-6-luna"

    def test_seed_model_covers_a_turn_split_across_batches(self, taxonomy):
        f = self._fact(taxonomy, "token_usage", _codex_token_count(100, 50, 0), 1)
        assert carry_usage_model([f], "gpt-6.1-sol") == "gpt-6.1-sol"
        assert f.gen_ai_request_model == "gpt-6.1-sol"

    def test_claude_facts_are_untouched(self, taxonomy):
        f = _derive(
            event_type="assistant_message",
            provider="claude",
            payload=_claude_reply("m", "text"),
            taxonomy=taxonomy,
        )
        carry_usage_model([f], "gpt-6.1-sol")
        assert f.gen_ai_request_model == "claude-opus-4-8"
