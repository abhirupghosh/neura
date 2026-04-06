"""Per-session Codex MCP server bridge.

Manages Codex app-server instances as MCP servers that Claude agents can
invoke as tools.  Each instance is authenticated with a specific user's
ChatGPT subscription tokens.

Unlike static YAML-based MCP configs, these are created dynamically at
session start time because tokens are per-user.
"""

from __future__ import annotations

import asyncio
import contextlib
import itertools
import json
import uuid
from typing import TYPE_CHECKING, Any

import structlog

from neura.errors import CodexAuthError, ProviderError
from neura.mcp.server_config import MCPServerConfig

if TYPE_CHECKING:
    from neura.codex.token_manager import ChatGPTTokenManager
    from neura.codex.token_refresh import TokenRefreshBroker

logger = structlog.get_logger(__name__)


class CodexMCPBridge:
    """Manages per-session Codex MCP server instances with user-specific auth.

    Each Claude agent session that wants to use Codex as a tool gets its own
    Codex app-server process, authenticated with the requesting user's
    ChatGPT tokens.
    """

    def __init__(
        self,
        *,
        token_manager: ChatGPTTokenManager,
        refresh_broker: TokenRefreshBroker | None = None,
        api_key: str = "",
    ) -> None:
        self._token_manager = token_manager
        self._refresh_broker = refresh_broker
        self._api_key = api_key
        self._instances: dict[str, _CodexMCPInstance] = {}

    async def start_for_user(
        self,
        user_id: str,
        working_dir: str,
        model: str = "codex-mini-latest",
    ) -> MCPServerConfig:
        """Start a Codex MCP server instance for a specific user.

        Returns an ``MCPServerConfig`` that can be registered with the
        MCP client manager for the agent session.
        """
        instance_id = f"codex-{user_id}-{uuid.uuid4().hex[:8]}"

        # Get user tokens
        id_token = ""
        access_token = ""
        try:
            id_token, access_token = await self._token_manager.get_tokens(user_id)
        except CodexAuthError:
            if not self._api_key:
                raise
            logger.info("codex_mcp.fallback_to_apikey", user_id=user_id)

        instance = _CodexMCPInstance(
            instance_id=instance_id,
            user_id=user_id,
            working_dir=working_dir,
        )
        self._instances[instance_id] = instance

        # Start the codex process
        await instance.start()

        try:
            # Initialize JSON-RPC connection
            await instance.initialize()

            # Authenticate
            if id_token and access_token:
                await instance.authenticate_chatgpt(id_token, access_token)
            elif self._api_key:
                await instance.authenticate_apikey(self._api_key)
            else:
                raise CodexAuthError("No authentication available for Codex MCP")
        except BaseException:
            # Clean up subprocess and reader task on any init failure
            self._instances.pop(instance_id, None)
            await instance.stop()
            raise

        logger.info(
            "codex_mcp.started",
            instance_id=instance_id,
            user_id=user_id,
        )

        # Return a config descriptor for registration
        return MCPServerConfig(
            name=instance_id,
            description=f"Codex coding agent (user: {user_id})",
            transport="stdio",
            command="codex",
            args=["app-server"],
            categories=["coding", "code-review"],
        )

    async def stop(self, instance_id: str) -> None:
        """Stop a per-session Codex MCP server."""
        instance = self._instances.pop(instance_id, None)
        if instance:
            await instance.stop()
            logger.info("codex_mcp.stopped", instance_id=instance_id)

    async def stop_all(self) -> None:
        """Stop all running Codex MCP instances."""
        for instance_id in list(self._instances.keys()):
            await self.stop(instance_id)

    async def execute_task(
        self,
        instance_id: str,
        prompt: str,
        model: str = "codex-mini-latest",
    ) -> dict[str, Any]:
        """Execute a coding task via a Codex MCP instance.

        This is the primary tool interface that Claude agents call.
        """
        instance = self._instances.get(instance_id)
        if not instance:
            raise ProviderError(f"Codex MCP instance not found: {instance_id}")

        # Start a thread and turn
        thread_result = await instance.send_request(
            "thread/start",
            {
                "model": model,
                "cwd": instance.working_dir,
                "approvalPolicy": "unless-allow-listed",
            },
        )
        thread_id = thread_result.get("threadId", "")

        turn_result = await instance.send_request(
            "turn/start",
            {
                "threadId": thread_id,
                "input": [{"type": "text", "text": prompt}],
                "model": model,
            },
            timeout=300.0,  # coding tasks can take a while
        )

        return {
            "thread_id": thread_id,
            "result": turn_result,
            "instance_id": instance_id,
        }

    async def review_code(
        self,
        instance_id: str,
        target: str = "uncommittedChanges",
        base_branch: str = "",
    ) -> dict[str, Any]:
        """Run a Codex code review via an MCP instance."""
        instance = self._instances.get(instance_id)
        if not instance:
            raise ProviderError(f"Codex MCP instance not found: {instance_id}")

        params: dict[str, Any] = {"target": {"type": target}}
        if target == "baseBranch" and base_branch:
            params["target"]["baseBranch"] = base_branch

        result = await instance.send_request("review/start", params, timeout=120.0)
        return result

    def list_instances(self) -> list[dict[str, str]]:
        """List all active Codex MCP instances."""
        return [
            {
                "instance_id": inst.instance_id,
                "user_id": inst.user_id,
                "working_dir": inst.working_dir,
            }
            for inst in self._instances.values()
        ]


class _CodexMCPInstance:
    """A single Codex app-server process managed as an MCP endpoint."""

    _id_counter = itertools.count(1)

    def __init__(self, *, instance_id: str, user_id: str, working_dir: str) -> None:
        self.instance_id = instance_id
        self.user_id = user_id
        self.working_dir = working_dir
        self._process: asyncio.subprocess.Process | None = None
        self._reader_task: asyncio.Task | None = None
        self._pending: dict[int, asyncio.Future] = {}

    async def start(self) -> None:
        """Spawn the codex app-server subprocess."""
        self._process = await asyncio.create_subprocess_exec(
            "codex",
            "app-server",
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            cwd=self.working_dir,
        )
        self._reader_task = asyncio.create_task(
            self._read_loop(),
            name=f"codex-mcp-reader-{self.instance_id}",
        )

    async def stop(self) -> None:
        """Terminate the subprocess."""
        if self._reader_task and not self._reader_task.done():
            self._reader_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._reader_task

        if self._process and self._process.returncode is None:
            try:
                self._process.terminate()
                await asyncio.wait_for(self._process.wait(), timeout=5.0)
            except TimeoutError:
                self._process.kill()

    async def initialize(self) -> dict[str, Any]:
        """Send the JSON-RPC initialize handshake."""
        result = await self.send_request(
            "initialize",
            {
                "clientInfo": {
                    "name": "neura-mcp",
                    "title": "Neura MCP Bridge",
                    "version": "0.1.0",
                },
                "capabilities": {},
            },
        )
        self._send_notification("initialized", {})
        return result

    async def authenticate_chatgpt(self, id_token: str, access_token: str) -> dict[str, Any]:
        """Authenticate with chatgptAuthTokens mode."""
        return await self.send_request(
            "account/login/start",
            {
                "type": "chatgptAuthTokens",
                "idToken": id_token,
                "accessToken": access_token,
            },
        )

    async def authenticate_apikey(self, api_key: str) -> dict[str, Any]:
        """Authenticate with API key mode."""
        return await self.send_request(
            "account/login/start",
            {"type": "apiKey", "apiKey": api_key},
        )

    async def send_request(
        self,
        method: str,
        params: dict[str, Any] | None = None,
        timeout: float = 60.0,
    ) -> dict[str, Any]:
        """Send a JSON-RPC request and wait for response."""
        if not self._process or not self._process.stdin:
            raise ProviderError("Codex MCP process not running")

        req_id = next(_CodexMCPInstance._id_counter)

        msg: dict[str, Any] = {"method": method, "id": req_id}
        if params is not None:
            msg["params"] = params

        future: asyncio.Future[dict[str, Any]] = asyncio.get_running_loop().create_future()
        self._pending[req_id] = future

        line = json.dumps(msg) + "\n"
        self._process.stdin.write(line.encode())
        await self._process.stdin.drain()

        try:
            result = await asyncio.wait_for(future, timeout=timeout)
        except TimeoutError as exc:
            self._pending.pop(req_id, None)
            raise ProviderError(f"Codex MCP request '{method}' timed out") from exc

        if "error" in result:
            err = result["error"]
            raise ProviderError(f"Codex MCP error: {err.get('message', err)}")

        return result.get("result", {})

    def _send_notification(self, method: str, params: dict[str, Any]) -> None:
        """Send a JSON-RPC notification (fire and forget)."""
        if not self._process or not self._process.stdin:
            return
        msg: dict[str, Any] = {"method": method, "params": params}
        line = json.dumps(msg) + "\n"
        self._process.stdin.write(line.encode())

    async def _read_loop(self) -> None:
        """Background reader for JSON-RPC responses and notifications."""
        if not self._process or not self._process.stdout:
            return

        try:
            while True:
                line = await self._process.stdout.readline()
                if not line:
                    break

                try:
                    msg = json.loads(line.decode())
                except (json.JSONDecodeError, UnicodeDecodeError):
                    continue

                # Resolve pending requests
                if "id" in msg and msg["id"] in self._pending:
                    future = self._pending.pop(msg["id"])
                    if not future.done():
                        future.set_result(msg)
                    continue

                # Auto-approve commands and file changes
                method = msg.get("method", "")
                params = msg.get("params", {})
                if method in (
                    "item/commandExecution/requestApproval",
                    "item/fileChange/requestApproval",
                ):
                    approval_id = params.get("id")
                    if approval_id:
                        self._send_notification(
                            "serverRequest/resolved",
                            {"id": approval_id, "resolution": "approved"},
                        )

        except asyncio.CancelledError:
            return
        except Exception:
            logger.exception("codex_mcp.reader_error", instance_id=self.instance_id)
