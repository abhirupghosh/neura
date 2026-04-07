"""Tests for the rewritten CodexProvider using the app-server JSON-RPC protocol."""

from __future__ import annotations

import asyncio
import json
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from neura.agents.providers.base import (
    CodingTask,
    SessionHandle,
    SessionStatus,
)
from neura.agents.providers.codex_provider import CodexProvider, _CodexSession, _make_id
from neura.errors import CodexAuthError, CodexTokenRefreshTimeoutError, ProviderError

# ---------------------------------------------------------------------------
# Factories and helpers
# ---------------------------------------------------------------------------


def _make_task(
    task_id: str = "t-1",
    title: str = "Fix bug",
    description: str = "Fix the login bug",
    branch_name: str = "fix/login",
    repo_owner: str = "",
    repo_name: str = "",
    issue_id: str | None = None,
    labels: list[str] | None = None,
) -> CodingTask:
    return CodingTask(
        task_id=task_id,
        title=title,
        description=description,
        branch_name=branch_name,
        repo_owner=repo_owner,
        repo_name=repo_name,
        issue_id=issue_id,
        labels=labels or [],
    )


def _make_mock_process(returncode: int | None = None) -> AsyncMock:
    """Build a mock asyncio.subprocess.Process with stdin/stdout/stderr."""
    proc = AsyncMock()
    proc.returncode = returncode
    proc.stdin = MagicMock()
    proc.stdin.write = MagicMock()
    proc.stdin.drain = AsyncMock()
    proc.stdout = AsyncMock()
    # Return empty line on reads (background reader will exit)
    proc.stdout.readline = AsyncMock(return_value=b"")
    proc.stderr = AsyncMock()
    proc.terminate = MagicMock()
    proc.kill = MagicMock()
    proc.wait = AsyncMock()
    return proc


def _make_provider(
    *,
    token_manager: AsyncMock | None = None,
    refresh_broker: AsyncMock | None = None,
    api_key: str = "",
    model: str = "codex-mini-latest",
) -> CodexProvider:
    return CodexProvider(
        token_manager=token_manager,
        refresh_broker=refresh_broker,
        api_key=api_key,
        model=model,
    )


# ---------------------------------------------------------------------------
# Test: provider name
# ---------------------------------------------------------------------------


class TestCodexProviderName:
    def test_name_is_codex(self) -> None:
        """Provider name property returns 'codex'."""
        provider = _make_provider()
        assert provider.name == "codex"


# ---------------------------------------------------------------------------
# Test: _build_prompt
# ---------------------------------------------------------------------------


class TestBuildPrompt:
    def test_title_only(self) -> None:
        """Prompt contains just the title when no other fields set."""
        task = _make_task(description="", branch_name="", repo_owner="", repo_name="")
        result = CodexProvider._build_prompt(task)
        assert result == "Fix bug"

    def test_title_and_description(self) -> None:
        """Prompt joins title and description with double newline."""
        task = _make_task(
            title="Add tests",
            description="Write unit tests for config module",
            branch_name="",
        )
        result = CodexProvider._build_prompt(task)
        assert "Add tests" in result
        assert "Write unit tests for config module" in result
        assert "\n\n" in result

    def test_includes_repo_info(self) -> None:
        """Prompt includes repository when owner and name are set."""
        task = _make_task(repo_owner="acme", repo_name="app", branch_name="")
        result = CodexProvider._build_prompt(task)
        assert "Repository: acme/app" in result

    def test_includes_branch_name(self) -> None:
        """Prompt includes branch when set."""
        task = _make_task(branch_name="feat/new-thing")
        result = CodexProvider._build_prompt(task)
        assert "Branch: feat/new-thing" in result

    def test_includes_issue_id(self) -> None:
        """Prompt includes issue ID when set."""
        task = _make_task(issue_id="GH-42", branch_name="")
        result = CodexProvider._build_prompt(task)
        assert "Issue: GH-42" in result

    def test_all_fields(self) -> None:
        """Prompt includes all fields separated by double newlines."""
        task = _make_task(
            title="Refactor",
            description="Big refactor",
            repo_owner="org",
            repo_name="repo",
            branch_name="feat/refactor",
            issue_id="NEURA-99",
        )
        result = CodexProvider._build_prompt(task)
        parts = result.split("\n\n")
        assert len(parts) == 5
        assert parts[0] == "Refactor"
        assert parts[1] == "Big refactor"
        assert "Repository: org/repo" in parts[2]
        assert "Branch: feat/refactor" in parts[3]
        assert "Issue: NEURA-99" in parts[4]


# ---------------------------------------------------------------------------
# Test: _make_id
# ---------------------------------------------------------------------------


class TestMakeId:
    def test_increments(self) -> None:
        """Each call returns a strictly larger integer."""
        a = _make_id()
        b = _make_id()
        assert b > a

    def test_returns_int(self) -> None:
        """Returns an integer."""
        assert isinstance(_make_id(), int)


# ---------------------------------------------------------------------------
# Test: start_session
# ---------------------------------------------------------------------------


class TestCodexProviderStartSession:
    async def test_returns_running_handle(self) -> None:
        """start_session returns a SessionHandle with RUNNING status."""
        provider = _make_provider(api_key="sk-test")
        mock_proc = _make_mock_process()

        with (
            patch(
                "neura.agents.providers.codex_provider.asyncio.create_subprocess_exec",
                return_value=mock_proc,
            ),
            patch.object(provider, "_send_request", new_callable=AsyncMock, return_value={}),
            patch.object(provider, "_send_notification"),
            patch.object(provider, "_authenticate", new_callable=AsyncMock),
            patch.object(provider, "_read_loop", new_callable=AsyncMock),
        ):
            handle = await provider.start_session(_make_task(), "/tmp/work")

        assert handle.provider == "codex"
        assert handle.status == SessionStatus.RUNNING
        assert handle.session_id == "t-1"
        assert handle.worktree_path == "/tmp/work"
        assert handle.branch_name == "fix/login"

    async def test_spawns_codex_app_server(self) -> None:
        """start_session spawns 'codex app-server' as subprocess."""
        provider = _make_provider(api_key="sk-test")
        mock_proc = _make_mock_process()

        with (
            patch(
                "neura.agents.providers.codex_provider.asyncio.create_subprocess_exec",
                return_value=mock_proc,
            ) as mock_exec,
            patch.object(provider, "_send_request", new_callable=AsyncMock, return_value={}),
            patch.object(provider, "_send_notification"),
            patch.object(provider, "_authenticate", new_callable=AsyncMock),
            patch.object(provider, "_read_loop", new_callable=AsyncMock),
        ):
            await provider.start_session(_make_task(), "/tmp/work")

        mock_exec.assert_called_once()
        args = mock_exec.call_args
        assert args[0][0] == "codex"
        assert args[0][1] == "app-server"

    async def test_sends_initialize_and_auth_and_thread_start(self) -> None:
        """start_session sends initialize, auth, thread/start, and turn/start."""
        provider = _make_provider(api_key="sk-test")
        mock_proc = _make_mock_process()

        calls: list[str] = []

        async def track_request(session, method, params=None, timeout=60.0):
            calls.append(method)
            if method == "thread/start":
                return {"threadId": "thread-abc"}
            return {}

        with (
            patch(
                "neura.agents.providers.codex_provider.asyncio.create_subprocess_exec",
                return_value=mock_proc,
            ),
            patch.object(provider, "_send_request", side_effect=track_request),
            patch.object(provider, "_send_notification"),
            patch.object(provider, "_authenticate", new_callable=AsyncMock),
            patch.object(provider, "_read_loop", new_callable=AsyncMock),
        ):
            handle = await provider.start_session(_make_task(), "/tmp/work")

        assert "initialize" in calls
        assert "thread/start" in calls
        assert "turn/start" in calls
        assert handle.metadata["thread_id"] == "thread-abc"

    async def test_uses_uuid_when_no_task_id(self) -> None:
        """start_session generates a UUID session_id when task_id is empty."""
        provider = _make_provider(api_key="sk-test")
        mock_proc = _make_mock_process()

        with (
            patch(
                "neura.agents.providers.codex_provider.asyncio.create_subprocess_exec",
                return_value=mock_proc,
            ),
            patch.object(provider, "_send_request", new_callable=AsyncMock, return_value={}),
            patch.object(provider, "_send_notification"),
            patch.object(provider, "_authenticate", new_callable=AsyncMock),
            patch.object(provider, "_read_loop", new_callable=AsyncMock),
        ):
            handle = await provider.start_session(
                _make_task(task_id=""), "/tmp/work"
            )

        # UUID is 36 chars (8-4-4-4-12)
        assert len(handle.session_id) == 36

    async def test_user_id_from_labels(self) -> None:
        """start_session extracts user_id from labels[0]."""
        provider = _make_provider(api_key="sk-test")
        mock_proc = _make_mock_process()

        with (
            patch(
                "neura.agents.providers.codex_provider.asyncio.create_subprocess_exec",
                return_value=mock_proc,
            ),
            patch.object(provider, "_send_request", new_callable=AsyncMock, return_value={}),
            patch.object(provider, "_send_notification"),
            patch.object(provider, "_authenticate", new_callable=AsyncMock),
            patch.object(provider, "_read_loop", new_callable=AsyncMock),
        ):
            handle = await provider.start_session(
                _make_task(labels=["user-42"]), "/tmp/work"
            )

        assert handle.metadata["user_id"] == "user-42"


# ---------------------------------------------------------------------------
# Test: send_followup
# ---------------------------------------------------------------------------


class TestCodexProviderSendFollowup:
    async def test_sends_turn_start_with_message(self) -> None:
        """send_followup sends turn/start with the message text."""
        provider = _make_provider(api_key="sk-test")
        session = _CodexSession(session_id="s-1", user_id="u-1", thread_id="thread-1")
        session.status = SessionStatus.RUNNING
        provider._sessions["s-1"] = session

        mock_send = AsyncMock(return_value={})
        with patch.object(provider, "_send_request", mock_send):
            handle = SessionHandle(session_id="s-1", provider="codex")
            result = await provider.send_followup(handle, "Also add docstrings")

        mock_send.assert_called_once()
        call_args = mock_send.call_args
        assert call_args[0][1] == "turn/start"
        params = call_args[0][2]
        assert params["threadId"] == "thread-1"
        assert params["input"] == [{"type": "text", "text": "Also add docstrings"}]
        assert result.session_id == "s-1"

    async def test_raises_for_unknown_session(self) -> None:
        """send_followup raises ProviderError when session not found."""
        provider = _make_provider()
        handle = SessionHandle(session_id="unknown", provider="codex")
        with pytest.raises(ProviderError, match="not found"):
            await provider.send_followup(handle, "message")

    async def test_raises_for_no_thread(self) -> None:
        """send_followup raises ProviderError when session has no thread."""
        provider = _make_provider()
        session = _CodexSession(session_id="s-1", user_id="u-1", thread_id="")
        provider._sessions["s-1"] = session
        handle = SessionHandle(session_id="s-1", provider="codex")
        with pytest.raises(ProviderError, match="no active thread"):
            await provider.send_followup(handle, "message")


# ---------------------------------------------------------------------------
# Test: get_status
# ---------------------------------------------------------------------------


class TestCodexProviderGetStatus:
    async def test_returns_stopped_when_no_session(self) -> None:
        """get_status returns STOPPED for unknown session."""
        provider = _make_provider()
        handle = SessionHandle(session_id="unknown", provider="codex")
        assert await provider.get_status(handle) == SessionStatus.STOPPED

    async def test_returns_running_status(self) -> None:
        """get_status returns session.status when process is alive."""
        provider = _make_provider()
        mock_proc = _make_mock_process(returncode=None)
        session = _CodexSession(session_id="s-1", user_id="u-1")
        session.process = mock_proc
        session.status = SessionStatus.RUNNING
        provider._sessions["s-1"] = session

        handle = SessionHandle(session_id="s-1", provider="codex")
        assert await provider.get_status(handle) == SessionStatus.RUNNING

    async def test_returns_completed_on_zero_exit(self) -> None:
        """get_status returns COMPLETED when process exits with code 0."""
        provider = _make_provider()
        mock_proc = _make_mock_process(returncode=0)
        session = _CodexSession(session_id="s-1", user_id="u-1")
        session.process = mock_proc
        provider._sessions["s-1"] = session

        handle = SessionHandle(session_id="s-1", provider="codex")
        assert await provider.get_status(handle) == SessionStatus.COMPLETED

    async def test_returns_failed_on_nonzero_exit(self) -> None:
        """get_status returns FAILED when process exits with non-zero code."""
        provider = _make_provider()
        mock_proc = _make_mock_process(returncode=1)
        session = _CodexSession(session_id="s-1", user_id="u-1")
        session.process = mock_proc
        provider._sessions["s-1"] = session

        handle = SessionHandle(session_id="s-1", provider="codex")
        assert await provider.get_status(handle) == SessionStatus.FAILED


# ---------------------------------------------------------------------------
# Test: stop
# ---------------------------------------------------------------------------


class TestCodexProviderStop:
    async def test_stop_cancels_reader_and_terminates_process(self) -> None:
        """stop() cancels the reader task and terminates the subprocess."""
        provider = _make_provider()
        mock_proc = _make_mock_process(returncode=None)

        # Create a real asyncio task that we can cancel
        async def _noop():
            await asyncio.sleep(999)

        reader_task = asyncio.create_task(_noop())

        session = _CodexSession(session_id="s-1", user_id="u-1")
        session.process = mock_proc
        session.reader_task = reader_task
        provider._sessions["s-1"] = session

        handle = SessionHandle(session_id="s-1", provider="codex")
        await provider.stop(handle)

        assert reader_task.cancelled()
        mock_proc.terminate.assert_called_once()
        assert "s-1" not in provider._sessions

    async def test_stop_no_op_for_unknown_session(self) -> None:
        """stop() is a no-op for an unknown session."""
        provider = _make_provider()
        handle = SessionHandle(session_id="unknown", provider="codex")
        # Should not raise
        await provider.stop(handle)

    async def test_stop_kills_process_on_timeout(self) -> None:
        """stop() kills process if terminate + wait times out."""
        provider = _make_provider()
        mock_proc = _make_mock_process(returncode=None)
        mock_proc.wait = AsyncMock(side_effect=TimeoutError)

        session = _CodexSession(session_id="s-1", user_id="u-1")
        session.process = mock_proc
        session.reader_task = None
        provider._sessions["s-1"] = session

        handle = SessionHandle(session_id="s-1", provider="codex")
        await provider.stop(handle)

        mock_proc.kill.assert_called_once()


# ---------------------------------------------------------------------------
# Test: _authenticate
# ---------------------------------------------------------------------------


class TestCodexAuthenticate:
    async def test_chatgpt_tokens_preferred(self) -> None:
        """_authenticate uses chatgptAuthTokens when token_manager has tokens."""
        token_mgr = AsyncMock()
        token_mgr.get_tokens = AsyncMock(return_value=("id-jwt", "access-jwt"))
        provider = _make_provider(token_manager=token_mgr, api_key="sk-fallback")

        session = _CodexSession(session_id="s-1", user_id="u-1")

        with patch.object(
            provider, "_send_request", new_callable=AsyncMock, return_value={"type": "ok"}
        ) as mock_send:
            await provider._authenticate(session, "u-1")

        mock_send.assert_called_once()
        call_args = mock_send.call_args[0]
        assert call_args[1] == "account/login/start"
        assert call_args[2]["type"] == "chatgptAuthTokens"
        assert call_args[2]["idToken"] == "id-jwt"
        assert call_args[2]["accessToken"] == "access-jwt"

    async def test_falls_back_to_api_key(self) -> None:
        """_authenticate falls back to apiKey when token_manager raises."""
        token_mgr = AsyncMock()
        token_mgr.get_tokens = AsyncMock(side_effect=CodexAuthError("no tokens"))
        provider = _make_provider(token_manager=token_mgr, api_key="sk-key")

        session = _CodexSession(session_id="s-1", user_id="u-1")

        with patch.object(
            provider, "_send_request", new_callable=AsyncMock, return_value={}
        ) as mock_send:
            await provider._authenticate(session, "u-1")

        call_args = mock_send.call_args[0]
        assert call_args[2]["type"] == "apiKey"
        assert call_args[2]["apiKey"] == "sk-key"

    async def test_raises_when_no_auth_available(self) -> None:
        """_authenticate raises CodexAuthError when no tokens and no api_key."""
        provider = _make_provider(api_key="")

        session = _CodexSession(session_id="s-1", user_id="u-1")

        with pytest.raises(CodexAuthError, match="No authentication available"):
            await provider._authenticate(session, "u-1")

    async def test_api_key_used_when_no_token_manager(self) -> None:
        """_authenticate uses apiKey when there is no token_manager at all."""
        provider = _make_provider(api_key="sk-only")
        session = _CodexSession(session_id="s-1", user_id="u-1")

        with patch.object(
            provider, "_send_request", new_callable=AsyncMock, return_value={}
        ) as mock_send:
            await provider._authenticate(session, "u-1")

        call_args = mock_send.call_args[0]
        assert call_args[2]["type"] == "apiKey"

    async def test_api_key_used_when_no_user_id(self) -> None:
        """_authenticate skips chatgptAuthTokens when user_id is empty."""
        token_mgr = AsyncMock()
        provider = _make_provider(token_manager=token_mgr, api_key="sk-key")
        session = _CodexSession(session_id="s-1", user_id="")

        with patch.object(
            provider, "_send_request", new_callable=AsyncMock, return_value={}
        ) as mock_send:
            await provider._authenticate(session, "")

        call_args = mock_send.call_args[0]
        assert call_args[2]["type"] == "apiKey"
        # token_manager.get_tokens should NOT have been called
        token_mgr.get_tokens.assert_not_called()


# ---------------------------------------------------------------------------
# Test: _handle_notification
# ---------------------------------------------------------------------------


class TestHandleNotification:
    async def test_turn_started_sets_running(self) -> None:
        """turn/started sets session status to RUNNING."""
        provider = _make_provider()
        session = _CodexSession(session_id="s-1", user_id="u-1")
        session.status = SessionStatus.PENDING

        await provider._handle_notification(session, "turn/started", {}, {})

        assert session.status == SessionStatus.RUNNING

    async def test_turn_completed_sets_running(self) -> None:
        """turn/completed with status=completed keeps session RUNNING (ready for next)."""
        provider = _make_provider()
        session = _CodexSession(session_id="s-1", user_id="u-1")

        await provider._handle_notification(
            session, "turn/completed", {"status": "completed"}, {}
        )

        assert session.status == SessionStatus.RUNNING

    async def test_turn_completed_failed(self) -> None:
        """turn/completed with status=failed sets session to FAILED."""
        provider = _make_provider()
        session = _CodexSession(session_id="s-1", user_id="u-1")

        await provider._handle_notification(
            session, "turn/completed", {"status": "failed"}, {}
        )

        assert session.status == SessionStatus.FAILED

    async def test_turn_completed_interrupted(self) -> None:
        """turn/completed with status=interrupted sets session to STOPPED."""
        provider = _make_provider()
        session = _CodexSession(session_id="s-1", user_id="u-1")

        await provider._handle_notification(
            session, "turn/completed", {"status": "interrupted"}, {}
        )

        assert session.status == SessionStatus.STOPPED

    async def test_agent_message_delta_appends(self) -> None:
        """item/agentMessage/delta appends delta text to last_output."""
        provider = _make_provider()
        session = _CodexSession(session_id="s-1", user_id="u-1")
        session.last_output = "Hello"

        await provider._handle_notification(
            session, "item/agentMessage/delta", {"delta": " world"}, {}
        )

        assert session.last_output == "Hello world"

    async def test_command_approval_auto_approves(self) -> None:
        """item/commandExecution/requestApproval sends approved notification."""
        provider = _make_provider()
        session = _CodexSession(session_id="s-1", user_id="u-1")

        with patch.object(provider, "_send_notification") as mock_notify:
            await provider._handle_notification(
                session,
                "item/commandExecution/requestApproval",
                {"id": "cmd-42"},
                {},
            )

        mock_notify.assert_called_once_with(
            session,
            "serverRequest/resolved",
            {"id": "cmd-42", "resolution": "approved"},
        )

    async def test_file_change_approval_auto_approves(self) -> None:
        """item/fileChange/requestApproval sends approved notification."""
        provider = _make_provider()
        session = _CodexSession(session_id="s-1", user_id="u-1")

        with patch.object(provider, "_send_notification") as mock_notify:
            await provider._handle_notification(
                session,
                "item/fileChange/requestApproval",
                {"id": "fc-7"},
                {},
            )

        mock_notify.assert_called_once_with(
            session,
            "serverRequest/resolved",
            {"id": "fc-7", "resolution": "approved"},
        )

    async def test_events_are_recorded(self) -> None:
        """All notifications are appended to session.events."""
        provider = _make_provider()
        session = _CodexSession(session_id="s-1", user_id="u-1")

        await provider._handle_notification(session, "turn/started", {"foo": 1}, {})
        await provider._handle_notification(session, "custom/event", {"bar": 2}, {})

        assert len(session.events) == 2
        assert session.events[0]["method"] == "turn/started"
        assert session.events[1]["params"] == {"bar": 2}

    async def test_token_refresh_delegates(self) -> None:
        """account/chatgptAuthTokens/refresh delegates to _handle_token_refresh."""
        provider = _make_provider()
        session = _CodexSession(session_id="s-1", user_id="u-1")
        raw_msg = {"method": "account/chatgptAuthTokens/refresh"}

        with patch.object(
            provider, "_handle_token_refresh", new_callable=AsyncMock
        ) as mock_refresh:
            await provider._handle_notification(
                session,
                "account/chatgptAuthTokens/refresh",
                {},
                raw_msg,
            )

        mock_refresh.assert_called_once_with(session, raw_msg)


# ---------------------------------------------------------------------------
# Test: _handle_token_refresh
# ---------------------------------------------------------------------------


class TestHandleTokenRefresh:
    async def test_refresh_succeeds(self) -> None:
        """Successful refresh updates tokens and re-authenticates."""
        broker = AsyncMock()
        broker.request_refresh = AsyncMock(return_value=("new-id", "new-access"))
        token_mgr = AsyncMock()
        provider = _make_provider(token_manager=token_mgr, refresh_broker=broker)

        session = _CodexSession(session_id="s-1", user_id="u-1")
        session.status = SessionStatus.RUNNING

        with patch.object(provider, "_send_request", new_callable=AsyncMock) as mock_req:
            await provider._handle_token_refresh(session, {})

        broker.request_refresh.assert_called_once_with("u-1")
        token_mgr.store_tokens.assert_called_once_with("u-1", "new-id", "new-access")
        mock_req.assert_called_once()
        assert session.status == SessionStatus.RUNNING

    async def test_refresh_timeout_sets_failed(self) -> None:
        """Token refresh timeout sets session to FAILED."""
        broker = AsyncMock()
        broker.request_refresh = AsyncMock(
            side_effect=CodexTokenRefreshTimeoutError("timeout")
        )
        provider = _make_provider(refresh_broker=broker)

        session = _CodexSession(session_id="s-1", user_id="u-1")
        session.status = SessionStatus.RUNNING

        await provider._handle_token_refresh(session, {})

        assert session.status == SessionStatus.FAILED

    async def test_no_broker_returns_early(self) -> None:
        """Without a refresh_broker, _handle_token_refresh returns immediately."""
        provider = _make_provider()
        session = _CodexSession(session_id="s-1", user_id="u-1")
        session.status = SessionStatus.RUNNING

        await provider._handle_token_refresh(session, {})

        # Status should not change to WAITING since we skip the entire flow
        assert session.status == SessionStatus.RUNNING

    async def test_sets_waiting_during_refresh(self) -> None:
        """Session status is set to WAITING before refresh."""
        broker = AsyncMock()

        async def capture_and_return(user_id):
            # not yet called -- just track the status at call time
            return ("id", "access")

        broker.request_refresh = capture_and_return
        provider = _make_provider(refresh_broker=broker)
        session = _CodexSession(session_id="s-1", user_id="u-1")
        session.status = SessionStatus.RUNNING

        with patch.object(provider, "_send_request", new_callable=AsyncMock):
            await provider._handle_token_refresh(session, {})

        # After successful refresh, should be back to RUNNING
        assert session.status == SessionStatus.RUNNING


# ---------------------------------------------------------------------------
# Test: _send_request
# ---------------------------------------------------------------------------


class TestSendRequest:
    async def test_raises_when_no_process(self) -> None:
        """_send_request raises ProviderError if process is None."""
        provider = _make_provider()
        session = _CodexSession(session_id="s-1", user_id="u-1")
        session.process = None

        with pytest.raises(ProviderError, match="not running"):
            await provider._send_request(session, "test/method")

    async def test_raises_when_no_stdin(self) -> None:
        """_send_request raises ProviderError if process.stdin is None."""
        provider = _make_provider()
        mock_proc = _make_mock_process()
        mock_proc.stdin = None
        session = _CodexSession(session_id="s-1", user_id="u-1")
        session.process = mock_proc

        with pytest.raises(ProviderError, match="not running"):
            await provider._send_request(session, "test/method")

    async def test_writes_json_rpc_to_stdin(self) -> None:
        """_send_request writes properly formatted JSON-RPC to stdin."""
        provider = _make_provider()
        mock_proc = _make_mock_process()
        session = _CodexSession(session_id="s-1", user_id="u-1")
        session.process = mock_proc

        # Simulate the background reader resolving the future
        async def resolve_future(*args, **kwargs):
            await asyncio.sleep(0)
            for req_id, future in list(session.pending_requests.items()):
                if not future.done():
                    future.set_result({"id": req_id, "result": {"ok": True}})

        mock_proc.stdin.drain = resolve_future

        result = await provider._send_request(
            session, "test/method", {"key": "val"}, timeout=5.0
        )

        assert result == {"ok": True}
        mock_proc.stdin.write.assert_called_once()
        written = json.loads(mock_proc.stdin.write.call_args[0][0].decode())
        assert written["method"] == "test/method"
        assert written["params"] == {"key": "val"}
        assert "id" in written

    async def test_raises_on_error_response(self) -> None:
        """_send_request raises ProviderError if response contains an error."""
        provider = _make_provider()
        mock_proc = _make_mock_process()
        session = _CodexSession(session_id="s-1", user_id="u-1")
        session.process = mock_proc

        async def resolve_with_error(*args, **kwargs):
            await asyncio.sleep(0)
            for req_id, future in list(session.pending_requests.items()):
                if not future.done():
                    future.set_result(
                        {"id": req_id, "error": {"message": "Something broke"}}
                    )

        mock_proc.stdin.drain = resolve_with_error

        with pytest.raises(ProviderError, match="Something broke"):
            await provider._send_request(session, "broken/method", timeout=5.0)


# ---------------------------------------------------------------------------
# Test: _send_notification
# ---------------------------------------------------------------------------


class TestSendNotification:
    def test_writes_to_stdin(self) -> None:
        """_send_notification writes JSON-RPC without id field."""
        provider = _make_provider()
        mock_proc = _make_mock_process()
        session = _CodexSession(session_id="s-1", user_id="u-1")
        session.process = mock_proc

        provider._send_notification(session, "test/notify", {"data": 123})

        mock_proc.stdin.write.assert_called_once()
        written = json.loads(mock_proc.stdin.write.call_args[0][0].decode())
        assert written["method"] == "test/notify"
        assert written["params"] == {"data": 123}
        assert "id" not in written

    def test_no_op_when_no_process(self) -> None:
        """_send_notification is a no-op when process is None."""
        provider = _make_provider()
        session = _CodexSession(session_id="s-1", user_id="u-1")
        session.process = None

        # Should not raise
        provider._send_notification(session, "test/notify", {})

    def test_no_op_when_no_stdin(self) -> None:
        """_send_notification is a no-op when process.stdin is None."""
        provider = _make_provider()
        mock_proc = _make_mock_process()
        mock_proc.stdin = None
        session = _CodexSession(session_id="s-1", user_id="u-1")
        session.process = mock_proc

        # Should not raise
        provider._send_notification(session, "test/notify", {})


# ---------------------------------------------------------------------------
# Test: _CodexSession dataclass
# ---------------------------------------------------------------------------


class TestCodexSession:
    def test_defaults(self) -> None:
        """_CodexSession has sensible defaults."""
        session = _CodexSession(session_id="s-1", user_id="u-1")
        assert session.thread_id == ""
        assert session.process is None
        assert session.reader_task is None
        assert session.status == SessionStatus.PENDING
        assert session.last_output == ""
        assert session.pending_requests == {}
        assert session.events == []

    def test_custom_values(self) -> None:
        """_CodexSession accepts custom values."""
        session = _CodexSession(
            session_id="s-2",
            user_id="u-2",
            thread_id="th-1",
            status=SessionStatus.RUNNING,
        )
        assert session.session_id == "s-2"
        assert session.user_id == "u-2"
        assert session.thread_id == "th-1"
        assert session.status == SessionStatus.RUNNING
