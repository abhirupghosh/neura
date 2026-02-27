"""Tests for agent output parser (NEURA-286)."""

from __future__ import annotations

from types import SimpleNamespace

from neura.agents.output_parser import AgentOutput, parse_claude_sdk_output, parse_codex_output


class TestAgentOutput:
    def test_defaults(self) -> None:
        out = AgentOutput()
        assert out.commits == []
        assert out.files_changed == []
        assert out.errors == []
        assert out.raw_output == ""

    def test_construction(self) -> None:
        out = AgentOutput(commits=["abc"], files_changed=["a.py"], raw_output="done")
        assert out.commits == ["abc"]
        assert out.files_changed == ["a.py"]
        assert out.raw_output == "done"


class TestParseCodexOutput:
    def test_completion_event(self) -> None:
        lines = [
            '{"type": "completion", "output": "done",'
            ' "files_changed": ["a.py"], "commits": ["abc"]}'
        ]
        out = parse_codex_output(lines)
        assert out.raw_output == "done"
        assert out.files_changed == ["a.py"]
        assert out.commits == ["abc"]

    def test_error_event(self) -> None:
        lines = ['{"type": "error", "message": "something failed"}']
        out = parse_codex_output(lines)
        assert out.errors == ["something failed"]

    def test_commit_event(self) -> None:
        lines = ['{"type": "commit", "sha": "abc123"}']
        out = parse_codex_output(lines)
        assert out.commits == ["abc123"]

    def test_empty_lines_skipped(self) -> None:
        lines = ["", "  ", '{"type": "completion", "output": "ok"}']
        out = parse_codex_output(lines)
        assert out.raw_output == "ok"

    def test_invalid_json_in_raw_output(self) -> None:
        lines = ["not json at all"]
        out = parse_codex_output(lines)
        assert "not json" in out.raw_output

    def test_tool_call_ignored(self) -> None:
        lines = ['{"type": "tool_call", "name": "read"}']
        out = parse_codex_output(lines)
        assert out.commits == []
        assert out.errors == []


class TestParseClaudeSDKOutput:
    def test_successful_result(self) -> None:
        result = SimpleNamespace(output="some output", error=None)
        out = parse_claude_sdk_output(result)
        assert out.raw_output == "some output"
        assert out.errors == []

    def test_error_result(self) -> None:
        result = SimpleNamespace(output="", error="agent crashed")
        out = parse_claude_sdk_output(result)
        assert out.errors == ["agent crashed"]

    def test_no_attributes(self) -> None:
        out = parse_claude_sdk_output(object())
        assert out.raw_output == ""
        assert out.errors == []
