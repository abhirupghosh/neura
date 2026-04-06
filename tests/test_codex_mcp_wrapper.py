"""Tests for CodexMCPBridge and _CodexMCPInstance (codex/mcp_wrapper.py)."""

from __future__ import annotations

import asyncio
import contextlib
import json
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from neura.codex.mcp_wrapper import CodexMCPBridge, _CodexMCPInstance
from neura.errors import CodexAuthError, ProviderError
from neura.mcp.server_config import MCPServerConfig

# ---------------------------------------------------------------------------
# Fixtures and helpers
# ---------------------------------------------------------------------------


def _make_mock_process(returncode: int | None = None) -> AsyncMock:
    """Build a mock subprocess with stdin/stdout/stderr."""
    proc = AsyncMock()
    proc.returncode = returncode
    proc.stdin = MagicMock()
    proc.stdin.write = MagicMock()
    proc.stdin.drain = AsyncMock()
    proc.stdout = AsyncMock()
    proc.stdout.readline = AsyncMock(return_value=b"")
    proc.stderr = AsyncMock()
    proc.terminate = MagicMock()
    proc.kill = MagicMock()
    proc.wait = AsyncMock()
    return proc


@pytest.fixture
def token_manager() -> AsyncMock:
    """Mock ChatGPTTokenManager."""
    mgr = AsyncMock()
    mgr.get_tokens = AsyncMock(return_value=("id-jwt", "access-jwt"))
    return mgr


@pytest.fixture
def bridge(token_manager: AsyncMock) -> CodexMCPBridge:
    """CodexMCPBridge with mocked token_manager."""
    return CodexMCPBridge(token_manager=token_manager)


# ---------------------------------------------------------------------------
# Test: CodexMCPBridge.start_for_user
# ---------------------------------------------------------------------------


class TestCodexMCPBridgeStartForUser:
    async def test_returns_mcp_server_config(
        self, bridge: CodexMCPBridge, token_manager: AsyncMock
    ) -> None:
        """start_for_user returns an MCPServerConfig for the codex instance."""
        with (
            patch(
                "neura.codex.mcp_wrapper.asyncio.create_subprocess_exec",
                return_value=_make_mock_process(),
            ),
            patch.object(
                _CodexMCPInstance, "initialize", new_callable=AsyncMock, return_value={}
            ),
            patch.object(
                _CodexMCPInstance,
                "authenticate_chatgpt",
                new_callable=AsyncMock,
                return_value={},
            ),
            patch.object(
                _CodexMCPInstance, "_read_loop", new_callable=AsyncMock
            ),
        ):
            config = await bridge.start_for_user("user-1", "/tmp/work")

        assert isinstance(config, MCPServerConfig)
        assert config.transport == "stdio"
        assert config.command == "codex"
        assert "app-server" in config.args
        assert "coding" in config.categories
        assert "user-1" in config.description

    async def test_authenticates_with_chatgpt_tokens(
        self, bridge: CodexMCPBridge, token_manager: AsyncMock
    ) -> None:
        """start_for_user authenticates with chatgptAuthTokens when available."""
        mock_auth = AsyncMock(return_value={})

        with (
            patch(
                "neura.codex.mcp_wrapper.asyncio.create_subprocess_exec",
                return_value=_make_mock_process(),
            ),
            patch.object(
                _CodexMCPInstance, "initialize", new_callable=AsyncMock, return_value={}
            ),
            patch.object(
                _CodexMCPInstance,
                "authenticate_chatgpt",
                mock_auth,
            ),
            patch.object(
                _CodexMCPInstance, "_read_loop", new_callable=AsyncMock
            ),
        ):
            await bridge.start_for_user("user-1", "/tmp/work")

        mock_auth.assert_called_once_with("id-jwt", "access-jwt")

    async def test_falls_back_to_api_key(self, token_manager: AsyncMock) -> None:
        """start_for_user falls back to apiKey when chatgpt tokens unavailable."""
        token_manager.get_tokens.side_effect = CodexAuthError("no tokens")
        bridge = CodexMCPBridge(
            token_manager=token_manager,
            api_key="sk-fallback",
        )

        mock_auth_key = AsyncMock(return_value={})

        with (
            patch(
                "neura.codex.mcp_wrapper.asyncio.create_subprocess_exec",
                return_value=_make_mock_process(),
            ),
            patch.object(
                _CodexMCPInstance, "initialize", new_callable=AsyncMock, return_value={}
            ),
            patch.object(
                _CodexMCPInstance,
                "authenticate_chatgpt",
                new_callable=AsyncMock,
                return_value={},
            ),
            patch.object(
                _CodexMCPInstance,
                "authenticate_apikey",
                mock_auth_key,
            ),
            patch.object(
                _CodexMCPInstance, "_read_loop", new_callable=AsyncMock
            ),
        ):
            config = await bridge.start_for_user("user-1", "/tmp/work")

        mock_auth_key.assert_called_once_with("sk-fallback")
        assert isinstance(config, MCPServerConfig)

    async def test_raises_when_no_auth(self, token_manager: AsyncMock) -> None:
        """start_for_user raises CodexAuthError when no tokens and no api_key."""
        token_manager.get_tokens.side_effect = CodexAuthError("no tokens")
        bridge = CodexMCPBridge(token_manager=token_manager, api_key="")

        with (
            patch(
                "neura.codex.mcp_wrapper.asyncio.create_subprocess_exec",
                return_value=_make_mock_process(),
            ),
            patch.object(
                _CodexMCPInstance, "initialize", new_callable=AsyncMock, return_value={}
            ),
            patch.object(
                _CodexMCPInstance, "_read_loop", new_callable=AsyncMock
            ),
            pytest.raises(CodexAuthError),
        ):
            await bridge.start_for_user("user-1", "/tmp/work")

    async def test_registers_instance(
        self, bridge: CodexMCPBridge, token_manager: AsyncMock
    ) -> None:
        """start_for_user registers the instance in _instances."""
        with (
            patch(
                "neura.codex.mcp_wrapper.asyncio.create_subprocess_exec",
                return_value=_make_mock_process(),
            ),
            patch.object(
                _CodexMCPInstance, "initialize", new_callable=AsyncMock, return_value={}
            ),
            patch.object(
                _CodexMCPInstance,
                "authenticate_chatgpt",
                new_callable=AsyncMock,
                return_value={},
            ),
            patch.object(
                _CodexMCPInstance, "_read_loop", new_callable=AsyncMock
            ),
        ):
            await bridge.start_for_user("user-1", "/tmp/work")

        assert len(bridge._instances) == 1
        instance_id = next(iter(bridge._instances))
        assert instance_id.startswith("codex-user-1-")


# ---------------------------------------------------------------------------
# Test: CodexMCPBridge.stop
# ---------------------------------------------------------------------------


class TestCodexMCPBridgeStop:
    async def test_stop_removes_instance(
        self, bridge: CodexMCPBridge
    ) -> None:
        """stop() removes the instance from _instances and calls instance.stop()."""
        mock_instance = AsyncMock()
        bridge._instances["inst-1"] = mock_instance

        await bridge.stop("inst-1")

        assert "inst-1" not in bridge._instances
        mock_instance.stop.assert_called_once()

    async def test_stop_no_op_for_unknown(self, bridge: CodexMCPBridge) -> None:
        """stop() is a no-op for an unknown instance_id."""
        await bridge.stop("unknown-id")  # Should not raise

    async def test_stop_all(self, bridge: CodexMCPBridge) -> None:
        """stop_all() stops all instances."""
        inst1 = AsyncMock()
        inst2 = AsyncMock()
        bridge._instances["a"] = inst1
        bridge._instances["b"] = inst2

        await bridge.stop_all()

        inst1.stop.assert_called_once()
        inst2.stop.assert_called_once()
        assert len(bridge._instances) == 0


# ---------------------------------------------------------------------------
# Test: CodexMCPBridge.list_instances
# ---------------------------------------------------------------------------


class TestCodexMCPBridgeListInstances:
    def test_returns_empty_list(self, bridge: CodexMCPBridge) -> None:
        """list_instances returns empty list when no instances."""
        assert bridge.list_instances() == []

    def test_returns_instance_info(self, bridge: CodexMCPBridge) -> None:
        """list_instances returns instance metadata."""
        instance = _CodexMCPInstance(
            instance_id="inst-1", user_id="user-1", working_dir="/tmp/work"
        )
        bridge._instances["inst-1"] = instance

        result = bridge.list_instances()
        assert len(result) == 1
        assert result[0]["instance_id"] == "inst-1"
        assert result[0]["user_id"] == "user-1"
        assert result[0]["working_dir"] == "/tmp/work"

    def test_returns_multiple_instances(self, bridge: CodexMCPBridge) -> None:
        """list_instances returns all active instances."""
        bridge._instances["a"] = _CodexMCPInstance(
            instance_id="a", user_id="u1", working_dir="/tmp/a"
        )
        bridge._instances["b"] = _CodexMCPInstance(
            instance_id="b", user_id="u2", working_dir="/tmp/b"
        )

        result = bridge.list_instances()
        assert len(result) == 2
        ids = {r["instance_id"] for r in result}
        assert ids == {"a", "b"}


# ---------------------------------------------------------------------------
# Test: CodexMCPBridge.execute_task
# ---------------------------------------------------------------------------


class TestCodexMCPBridgeExecuteTask:
    async def test_execute_task_sends_thread_and_turn(
        self, bridge: CodexMCPBridge
    ) -> None:
        """execute_task starts a thread and sends a turn with the prompt."""
        mock_instance = AsyncMock()
        mock_instance.send_request = AsyncMock(
            side_effect=[
                {"threadId": "th-1"},  # thread/start
                {"output": "done"},    # turn/start
            ]
        )
        bridge._instances["inst-1"] = mock_instance

        result = await bridge.execute_task("inst-1", "Write tests")

        assert result["thread_id"] == "th-1"
        assert result["instance_id"] == "inst-1"
        assert mock_instance.send_request.call_count == 2

    async def test_execute_task_raises_for_unknown_instance(
        self, bridge: CodexMCPBridge
    ) -> None:
        """execute_task raises ProviderError for unknown instance."""
        with pytest.raises(ProviderError, match="not found"):
            await bridge.execute_task("unknown", "prompt")


# ---------------------------------------------------------------------------
# Test: CodexMCPBridge.review_code
# ---------------------------------------------------------------------------


class TestCodexMCPBridgeReviewCode:
    async def test_review_code_sends_request(
        self, bridge: CodexMCPBridge
    ) -> None:
        """review_code sends review/start with the correct params."""
        mock_instance = AsyncMock()
        mock_instance.send_request = AsyncMock(return_value={"review": "clean"})
        bridge._instances["inst-1"] = mock_instance

        result = await bridge.review_code("inst-1")

        mock_instance.send_request.assert_called_once()
        call_args = mock_instance.send_request.call_args
        assert call_args[0][0] == "review/start"
        params = call_args[0][1]
        assert params["target"]["type"] == "uncommittedChanges"
        assert result == {"review": "clean"}

    async def test_review_code_with_base_branch(
        self, bridge: CodexMCPBridge
    ) -> None:
        """review_code passes baseBranch when target is baseBranch."""
        mock_instance = AsyncMock()
        mock_instance.send_request = AsyncMock(return_value={})
        bridge._instances["inst-1"] = mock_instance

        await bridge.review_code("inst-1", target="baseBranch", base_branch="main")

        params = mock_instance.send_request.call_args[0][1]
        assert params["target"]["type"] == "baseBranch"
        assert params["target"]["baseBranch"] == "main"

    async def test_review_code_raises_for_unknown_instance(
        self, bridge: CodexMCPBridge
    ) -> None:
        """review_code raises ProviderError for unknown instance."""
        with pytest.raises(ProviderError, match="not found"):
            await bridge.review_code("unknown")


# ---------------------------------------------------------------------------
# Test: _CodexMCPInstance
# ---------------------------------------------------------------------------


class TestCodexMCPInstance:
    def test_init(self) -> None:
        """Instance stores its fields."""
        inst = _CodexMCPInstance(
            instance_id="i-1", user_id="u-1", working_dir="/tmp/test"
        )
        assert inst.instance_id == "i-1"
        assert inst.user_id == "u-1"
        assert inst.working_dir == "/tmp/test"
        assert inst._process is None
        assert inst._reader_task is None
        assert inst._pending == {}


class TestCodexMCPInstanceStart:
    async def test_spawns_codex_app_server(self) -> None:
        """start() spawns 'codex app-server' subprocess."""
        inst = _CodexMCPInstance(
            instance_id="i-1", user_id="u-1", working_dir="/tmp/test"
        )
        mock_proc = _make_mock_process()

        with patch(
            "neura.codex.mcp_wrapper.asyncio.create_subprocess_exec",
            return_value=mock_proc,
        ) as mock_exec:
            await inst.start()

        mock_exec.assert_called_once()
        args = mock_exec.call_args
        assert args[0][0] == "codex"
        assert args[0][1] == "app-server"
        assert inst._process is mock_proc
        assert inst._reader_task is not None

        # Clean up the reader task
        inst._reader_task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await inst._reader_task


class TestCodexMCPInstanceStop:
    async def test_stop_terminates_process(self) -> None:
        """stop() cancels reader and terminates the process."""
        inst = _CodexMCPInstance(
            instance_id="i-1", user_id="u-1", working_dir="/tmp/test"
        )
        mock_proc = _make_mock_process(returncode=None)
        inst._process = mock_proc

        # Create a real asyncio task that we can cancel
        async def _noop():
            await asyncio.sleep(999)

        reader_task = asyncio.create_task(_noop())
        inst._reader_task = reader_task

        await inst.stop()

        assert reader_task.cancelled()
        mock_proc.terminate.assert_called_once()

    async def test_stop_kills_on_timeout(self) -> None:
        """stop() kills the process if terminate + wait times out."""
        inst = _CodexMCPInstance(
            instance_id="i-1", user_id="u-1", working_dir="/tmp/test"
        )
        mock_proc = _make_mock_process(returncode=None)
        mock_proc.wait = AsyncMock(side_effect=TimeoutError)
        inst._process = mock_proc
        inst._reader_task = None

        await inst.stop()

        mock_proc.kill.assert_called_once()


class TestCodexMCPInstanceSendRequest:
    async def test_writes_json_rpc_and_returns_result(self) -> None:
        """send_request writes JSON-RPC to stdin and returns result."""
        inst = _CodexMCPInstance(
            instance_id="i-1", user_id="u-1", working_dir="/tmp/test"
        )
        mock_proc = _make_mock_process()
        inst._process = mock_proc

        # Simulate background reader resolving the future
        async def resolve_future(*args, **kwargs):
            await asyncio.sleep(0)
            for req_id, future in list(inst._pending.items()):
                if not future.done():
                    future.set_result({"id": req_id, "result": {"ok": True}})

        mock_proc.stdin.drain = resolve_future

        result = await inst.send_request("test/method", {"key": "val"}, timeout=5.0)

        assert result == {"ok": True}
        mock_proc.stdin.write.assert_called_once()
        written = json.loads(mock_proc.stdin.write.call_args[0][0].decode())
        assert written["method"] == "test/method"
        assert written["params"] == {"key": "val"}
        assert "id" in written

    async def test_raises_when_no_process(self) -> None:
        """send_request raises ProviderError if process is None."""
        inst = _CodexMCPInstance(
            instance_id="i-1", user_id="u-1", working_dir="/tmp/test"
        )

        with pytest.raises(ProviderError, match="not running"):
            await inst.send_request("test/method")

    async def test_raises_on_error_response(self) -> None:
        """send_request raises ProviderError on error response."""
        inst = _CodexMCPInstance(
            instance_id="i-1", user_id="u-1", working_dir="/tmp/test"
        )
        mock_proc = _make_mock_process()
        inst._process = mock_proc

        async def resolve_error(*args, **kwargs):
            await asyncio.sleep(0)
            for req_id, future in list(inst._pending.items()):
                if not future.done():
                    future.set_result(
                        {"id": req_id, "error": {"message": "bad request"}}
                    )

        mock_proc.stdin.drain = resolve_error

        with pytest.raises(ProviderError, match="bad request"):
            await inst.send_request("bad/method", timeout=5.0)


class TestCodexMCPInstanceSendNotification:
    def test_writes_json_without_id(self) -> None:
        """_send_notification writes JSON-RPC without id field."""
        inst = _CodexMCPInstance(
            instance_id="i-1", user_id="u-1", working_dir="/tmp/test"
        )
        mock_proc = _make_mock_process()
        inst._process = mock_proc

        inst._send_notification("test/notify", {"data": 42})

        mock_proc.stdin.write.assert_called_once()
        written = json.loads(mock_proc.stdin.write.call_args[0][0].decode())
        assert written["method"] == "test/notify"
        assert written["params"] == {"data": 42}
        assert "id" not in written

    def test_no_op_when_no_process(self) -> None:
        """_send_notification is a no-op when process is None."""
        inst = _CodexMCPInstance(
            instance_id="i-1", user_id="u-1", working_dir="/tmp/test"
        )
        # Should not raise
        inst._send_notification("test/notify", {})

    def test_no_op_when_no_stdin(self) -> None:
        """_send_notification is a no-op when stdin is None."""
        inst = _CodexMCPInstance(
            instance_id="i-1", user_id="u-1", working_dir="/tmp/test"
        )
        mock_proc = _make_mock_process()
        mock_proc.stdin = None
        inst._process = mock_proc

        # Should not raise
        inst._send_notification("test/notify", {})


class TestCodexMCPInstanceInitialize:
    async def test_sends_initialize_and_initialized(self) -> None:
        """initialize() sends initialize request and initialized notification."""
        inst = _CodexMCPInstance(
            instance_id="i-1", user_id="u-1", working_dir="/tmp/test"
        )

        with (
            patch.object(
                inst, "send_request", new_callable=AsyncMock, return_value={"ok": True}
            ) as mock_send,
            patch.object(inst, "_send_notification") as mock_notify,
        ):
            result = await inst.initialize()

        assert result == {"ok": True}
        mock_send.assert_called_once()
        call_args = mock_send.call_args
        assert call_args[0][0] == "initialize"
        assert call_args[0][1]["clientInfo"]["name"] == "neura-mcp"
        mock_notify.assert_called_once_with("initialized", {})


class TestCodexMCPInstanceAuthenticate:
    async def test_authenticate_chatgpt(self) -> None:
        """authenticate_chatgpt sends account/login/start with chatgptAuthTokens."""
        inst = _CodexMCPInstance(
            instance_id="i-1", user_id="u-1", working_dir="/tmp/test"
        )

        with patch.object(
            inst, "send_request", new_callable=AsyncMock, return_value={"type": "ok"}
        ) as mock_send:
            await inst.authenticate_chatgpt("id-token", "access-token")

        call_args = mock_send.call_args[0]
        assert call_args[0] == "account/login/start"
        assert call_args[1]["type"] == "chatgptAuthTokens"
        assert call_args[1]["idToken"] == "id-token"
        assert call_args[1]["accessToken"] == "access-token"

    async def test_authenticate_apikey(self) -> None:
        """authenticate_apikey sends account/login/start with apiKey."""
        inst = _CodexMCPInstance(
            instance_id="i-1", user_id="u-1", working_dir="/tmp/test"
        )

        with patch.object(
            inst, "send_request", new_callable=AsyncMock, return_value={"type": "ok"}
        ) as mock_send:
            await inst.authenticate_apikey("sk-test-key")

        call_args = mock_send.call_args[0]
        assert call_args[0] == "account/login/start"
        assert call_args[1]["type"] == "apiKey"
        assert call_args[1]["apiKey"] == "sk-test-key"


# ---------------------------------------------------------------------------
# Test: _CodexMCPInstance._read_loop auto-approval
# ---------------------------------------------------------------------------


class TestCodexMCPInstanceReadLoop:
    async def test_resolves_pending_request(self) -> None:
        """_read_loop resolves a pending future when a matching response arrives."""
        inst = _CodexMCPInstance(
            instance_id="i-1", user_id="u-1", working_dir="/tmp/test"
        )
        mock_proc = _make_mock_process()
        inst._process = mock_proc

        response = json.dumps({"id": 1, "result": {"foo": "bar"}}).encode() + b"\n"
        mock_proc.stdout.readline = AsyncMock(
            side_effect=[response, b""]
        )

        future = asyncio.get_event_loop().create_future()
        inst._pending[1] = future

        await inst._read_loop()

        assert future.done()
        assert future.result() == {"id": 1, "result": {"foo": "bar"}}

    async def test_auto_approves_command_execution(self) -> None:
        """_read_loop auto-approves commandExecution/requestApproval."""
        inst = _CodexMCPInstance(
            instance_id="i-1", user_id="u-1", working_dir="/tmp/test"
        )
        mock_proc = _make_mock_process()
        inst._process = mock_proc

        notification = json.dumps({
            "method": "item/commandExecution/requestApproval",
            "params": {"id": "cmd-99"},
        }).encode() + b"\n"
        mock_proc.stdout.readline = AsyncMock(
            side_effect=[notification, b""]
        )

        with patch.object(inst, "_send_notification") as mock_notify:
            await inst._read_loop()

        mock_notify.assert_called_once_with(
            "serverRequest/resolved",
            {"id": "cmd-99", "resolution": "approved"},
        )

    async def test_auto_approves_file_change(self) -> None:
        """_read_loop auto-approves fileChange/requestApproval."""
        inst = _CodexMCPInstance(
            instance_id="i-1", user_id="u-1", working_dir="/tmp/test"
        )
        mock_proc = _make_mock_process()
        inst._process = mock_proc

        notification = json.dumps({
            "method": "item/fileChange/requestApproval",
            "params": {"id": "fc-5"},
        }).encode() + b"\n"
        mock_proc.stdout.readline = AsyncMock(
            side_effect=[notification, b""]
        )

        with patch.object(inst, "_send_notification") as mock_notify:
            await inst._read_loop()

        mock_notify.assert_called_once_with(
            "serverRequest/resolved",
            {"id": "fc-5", "resolution": "approved"},
        )

    async def test_skips_invalid_json(self) -> None:
        """_read_loop skips lines that aren't valid JSON."""
        inst = _CodexMCPInstance(
            instance_id="i-1", user_id="u-1", working_dir="/tmp/test"
        )
        mock_proc = _make_mock_process()
        inst._process = mock_proc

        mock_proc.stdout.readline = AsyncMock(
            side_effect=[b"not valid json\n", b""]
        )

        # Should not raise
        await inst._read_loop()

    async def test_exits_on_empty_line(self) -> None:
        """_read_loop exits when readline returns empty bytes (process exit)."""
        inst = _CodexMCPInstance(
            instance_id="i-1", user_id="u-1", working_dir="/tmp/test"
        )
        mock_proc = _make_mock_process()
        inst._process = mock_proc

        mock_proc.stdout.readline = AsyncMock(return_value=b"")

        # Should complete without hanging
        await inst._read_loop()
