"""Tests for Codex CLI command builder and dual-protocol parser."""

from __future__ import annotations

import json
from unittest.mock import patch

from neura.agents.cli.codex_cli import (
    CodexAssistantMessage,
    CodexError,
    CodexExecCommand,
    CodexPatchApply,
    CodexSpawnConfig,
    CodexTaskComplete,
    CodexTaskStarted,
    build_codex_args,
    build_codex_env,
    find_codex_session_id,
    parse_codex_message,
)


class TestCodexSpawnConfig:
    def test_defaults(self):
        config = CodexSpawnConfig(prompt="hello", cwd="/tmp")
        assert config.prompt == "hello"
        assert config.cwd == "/tmp"
        assert config.model is None
        assert config.sandbox_mode is None
        assert config.resume_session_id is None

    def test_custom_values(self):
        config = CodexSpawnConfig(
            prompt="build feature",
            cwd="/work",
            model="gpt-5",
            sandbox_mode="suggest",
            resume_session_id="sess-abc",
        )
        assert config.model == "gpt-5"
        assert config.sandbox_mode == "suggest"
        assert config.resume_session_id == "sess-abc"


class TestBuildCodexArgs:
    def test_basic_args(self):
        config = CodexSpawnConfig(prompt="hello", cwd="/tmp")
        args = build_codex_args(config)
        assert args[:3] == ["codex", "exec", "--json"]
        assert "hello" in args

    def test_prompt_is_last(self):
        config = CodexSpawnConfig(prompt="my prompt", cwd="/tmp")
        args = build_codex_args(config)
        assert args[-1] == "my prompt"

    def test_with_model(self):
        config = CodexSpawnConfig(prompt="test", cwd="/tmp", model="gpt-5")
        args = build_codex_args(config)
        assert "-m" in args
        idx = args.index("-m")
        assert args[idx + 1] == "gpt-5"

    def test_with_sandbox_mode(self):
        config = CodexSpawnConfig(prompt="test", cwd="/tmp", sandbox_mode="suggest")
        args = build_codex_args(config)
        assert "-c" in args
        idx = args.index("-c")
        assert args[idx + 1] == "sandbox_mode=suggest"

    def test_resume_is_positional(self):
        config = CodexSpawnConfig(
            prompt="test",
            cwd="/tmp",
            resume_session_id="sess-abc",
        )
        args = build_codex_args(config)
        assert "sess-abc" in args
        # Codex uses positional, not --resume flag
        assert "--resume" not in args

    def test_no_model_by_default(self):
        config = CodexSpawnConfig(prompt="test", cwd="/tmp")
        args = build_codex_args(config)
        assert "-m" not in args

    def test_all_options_combined(self):
        config = CodexSpawnConfig(
            prompt="do it",
            cwd="/work",
            model="o4-mini",
            sandbox_mode="off",
            resume_session_id="prev-sess",
        )
        args = build_codex_args(config)
        assert "-m" in args
        assert "-c" in args
        assert "prev-sess" in args
        assert args[-1] == "do it"


class TestBuildCodexEnv:
    def test_forwards_api_keys(self):
        config = CodexSpawnConfig(prompt="test", cwd="/tmp")
        with patch.dict("os.environ", {"OPENAI_API_KEY": "sk-test"}, clear=True):
            env = build_codex_env(config)
            assert env["OPENAI_API_KEY"] == "sk-test"

    def test_forwards_multiple_keys(self):
        config = CodexSpawnConfig(prompt="test", cwd="/tmp")
        with patch.dict(
            "os.environ",
            {
                "OPENAI_API_KEY": "sk-1",
                "CODEX_API_KEY": "ck-2",
                "ANTHROPIC_API_KEY": "ak-3",
            },
            clear=True,
        ):
            env = build_codex_env(config)
            assert env["OPENAI_API_KEY"] == "sk-1"
            assert env["CODEX_API_KEY"] == "ck-2"
            assert env["ANTHROPIC_API_KEY"] == "ak-3"

    def test_missing_keys_not_added(self):
        config = CodexSpawnConfig(prompt="test", cwd="/tmp")
        with patch.dict("os.environ", {}, clear=True):
            env = build_codex_env(config)
            assert "OPENAI_API_KEY" not in env

    def test_returns_copy_of_environ(self):
        config = CodexSpawnConfig(prompt="test", cwd="/tmp")
        with patch.dict("os.environ", {"PATH": "/usr/bin"}, clear=True):
            env = build_codex_env(config)
            assert "PATH" in env


class TestCodexMessageTypes:
    def test_task_started_defaults(self):
        msg = CodexTaskStarted()
        assert msg.session_id == ""

    def test_exec_command_defaults(self):
        msg = CodexExecCommand()
        assert msg.command == ""
        assert msg.is_begin is True
        assert msg.output == ""
        assert msg.exit_code == 0

    def test_patch_apply_defaults(self):
        msg = CodexPatchApply()
        assert msg.files == []

    def test_codex_error_defaults(self):
        msg = CodexError()
        assert msg.message == ""


class TestParseCodexMessage:
    def test_task_started(self):
        data = {"type": "task_started", "session_id": "abc-123"}
        result = parse_codex_message(data)
        assert isinstance(result, CodexTaskStarted)
        assert result.session_id == "abc-123"

    def test_task_started_msg_wrapper(self):
        data = {"msg": {"type": "task_started", "session_id": "def-456"}}
        result = parse_codex_message(data)
        assert isinstance(result, CodexTaskStarted)
        assert result.session_id == "def-456"

    def test_assistant_message(self):
        data = {
            "type": "message",
            "role": "assistant",
            "content": [{"type": "text", "text": "Hello"}],
        }
        result = parse_codex_message(data)
        assert isinstance(result, CodexAssistantMessage)
        assert len(result.content) == 1

    def test_assistant_message_empty_content(self):
        data = {"type": "message", "role": "assistant"}
        result = parse_codex_message(data)
        assert isinstance(result, CodexAssistantMessage)
        assert result.content == []

    def test_exec_command_begin(self):
        data = {"type": "exec_command_begin", "command": "ls -la"}
        result = parse_codex_message(data)
        assert isinstance(result, CodexExecCommand)
        assert result.command == "ls -la"
        assert result.is_begin is True

    def test_exec_command_end(self):
        data = {
            "type": "exec_command_end",
            "command": "ls",
            "output": "file.txt",
            "exit_code": 0,
        }
        result = parse_codex_message(data)
        assert isinstance(result, CodexExecCommand)
        assert result.is_begin is False
        assert result.output == "file.txt"
        assert result.exit_code == 0

    def test_exec_command_end_with_error(self):
        data = {
            "type": "exec_command_end",
            "command": "bad-cmd",
            "output": "not found",
            "exit_code": 127,
        }
        result = parse_codex_message(data)
        assert isinstance(result, CodexExecCommand)
        assert result.exit_code == 127

    def test_patch_apply(self):
        data = {"type": "patch_apply", "files": ["a.py", "b.py"]}
        result = parse_codex_message(data)
        assert isinstance(result, CodexPatchApply)
        assert result.files == ["a.py", "b.py"]

    def test_patch_apply_empty_files(self):
        data = {"type": "patch_apply"}
        result = parse_codex_message(data)
        assert isinstance(result, CodexPatchApply)
        assert result.files == []

    def test_task_complete(self):
        data = {"type": "task_complete", "session_id": "abc"}
        result = parse_codex_message(data)
        assert isinstance(result, CodexTaskComplete)
        assert result.session_id == "abc"

    def test_error(self):
        data = {"type": "error", "message": "Something failed"}
        result = parse_codex_message(data)
        assert isinstance(result, CodexError)
        assert result.message == "Something failed"

    def test_stream_error(self):
        data = {"type": "stream_error", "error": "Stream broke"}
        result = parse_codex_message(data)
        assert isinstance(result, CodexError)
        assert result.message == "Stream broke"

    def test_error_via_msg_wrapper(self):
        data = {"msg": {"type": "error", "message": "wrapped error"}}
        result = parse_codex_message(data)
        assert isinstance(result, CodexError)
        assert result.message == "wrapped error"

    def test_unknown_type(self):
        data = {"type": "unknown"}
        result = parse_codex_message(data)
        assert isinstance(result, CodexAssistantMessage)
        assert result.content == []

    def test_empty_data(self):
        data = {}
        result = parse_codex_message(data)
        assert isinstance(result, CodexAssistantMessage)

    def test_task_complete_via_msg_wrapper(self):
        data = {"msg": {"type": "task_complete", "session_id": "done-1"}}
        result = parse_codex_message(data)
        assert isinstance(result, CodexTaskComplete)
        assert result.session_id == "done-1"


class TestFindCodexSessionId:
    def test_no_sessions_dir(self, tmp_path):
        with patch("neura.agents.cli.codex_cli.Path.home", return_value=tmp_path):
            result = find_codex_session_id("/some/path")
            assert result is None

    def test_empty_sessions_dir(self, tmp_path):
        sessions_dir = tmp_path / ".codex" / "sessions"
        sessions_dir.mkdir(parents=True)
        with patch("neura.agents.cli.codex_cli.Path.home", return_value=tmp_path):
            result = find_codex_session_id("/some/path")
            assert result is None

    def test_finds_matching_session(self, tmp_path):
        sessions_dir = tmp_path / ".codex" / "sessions"
        sess_dir = sessions_dir / "session-abc"
        sess_dir.mkdir(parents=True)
        meta = {"cwd": "/my/project"}
        (sess_dir / "metadata.json").write_text(json.dumps(meta))

        with patch("neura.agents.cli.codex_cli.Path.home", return_value=tmp_path):
            result = find_codex_session_id("/my/project")
            assert result == "session-abc"

    def test_no_matching_cwd(self, tmp_path):
        sessions_dir = tmp_path / ".codex" / "sessions"
        sess_dir = sessions_dir / "session-xyz"
        sess_dir.mkdir(parents=True)
        meta = {"cwd": "/other/project"}
        (sess_dir / "metadata.json").write_text(json.dumps(meta))

        with patch("neura.agents.cli.codex_cli.Path.home", return_value=tmp_path):
            result = find_codex_session_id("/my/project")
            assert result is None

    def test_returns_most_recent_session(self, tmp_path):
        sessions_dir = tmp_path / ".codex" / "sessions"

        # Create two sessions for the same cwd
        sess1 = sessions_dir / "session-old"
        sess1.mkdir(parents=True)
        meta1 = {"cwd": "/my/project"}
        meta_file1 = sess1 / "metadata.json"
        meta_file1.write_text(json.dumps(meta1))

        sess2 = sessions_dir / "session-new"
        sess2.mkdir(parents=True)
        meta2 = {"cwd": "/my/project"}
        meta_file2 = sess2 / "metadata.json"
        meta_file2.write_text(json.dumps(meta2))

        # Make session-new more recent
        import os
        import time

        now = time.time()
        os.utime(meta_file1, (now - 100, now - 100))
        os.utime(meta_file2, (now, now))

        with patch("neura.agents.cli.codex_cli.Path.home", return_value=tmp_path):
            result = find_codex_session_id("/my/project")
            assert result == "session-new"

    def test_handles_bad_json(self, tmp_path):
        sessions_dir = tmp_path / ".codex" / "sessions"
        sess_dir = sessions_dir / "session-bad"
        sess_dir.mkdir(parents=True)
        (sess_dir / "metadata.json").write_text("not json!!!")

        with patch("neura.agents.cli.codex_cli.Path.home", return_value=tmp_path):
            result = find_codex_session_id("/some/path")
            assert result is None

    def test_skips_non_dir_entries(self, tmp_path):
        sessions_dir = tmp_path / ".codex" / "sessions"
        sessions_dir.mkdir(parents=True)
        # Create a file (not a directory) in sessions
        (sessions_dir / "not-a-session").write_text("just a file")

        with patch("neura.agents.cli.codex_cli.Path.home", return_value=tmp_path):
            result = find_codex_session_id("/some/path")
            assert result is None
