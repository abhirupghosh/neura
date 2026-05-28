"""Codex App Server provider — coding agent via OpenAI Codex with ChatGPT subscription.

Uses the Codex app-server JSON-RPC 2.0 protocol over stdio.  Authenticates
with ``chatgptAuthTokens`` mode (JWT id_token + access_token from a user's
ChatGPT subscription).  Falls back to ``apiKey`` mode when
``CODEX_API_KEY`` is set and no user tokens are available.

The ``codex`` binary must be on PATH (installed via ``codex-cli-bin``
or manually).
"""

from __future__ import annotations

import asyncio
import contextlib
import itertools
import json
import os
import uuid
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

import structlog

from neura.agents.providers.base import (
    CodingAgentProvider,
    CodingTask,
    SessionHandle,
    SessionStatus,
)
from neura.errors import CodexAuthError, CodexTokenRefreshTimeoutError, ProviderError

if TYPE_CHECKING:
    from neura.codex.token_refresh import TokenRefreshBroker

logger = structlog.get_logger(__name__)

# JSON-RPC request ID counter — atomic via itertools.count()
_id_counter = itertools.count(1)


def _make_id() -> int:
    return next(_id_counter)


@dataclass
class _CodexSession:
    """Internal state for a running Codex app-server session."""

    session_id: str
    user_id: str
    thread_id: str = ""
    process: asyncio.subprocess.Process | None = None
    reader_task: asyncio.Task | None = None
    status: SessionStatus = SessionStatus.PENDING
    last_output: str = ""
    pending_requests: dict[int, asyncio.Future] = field(default_factory=dict)
    events: list[dict[str, Any]] = field(default_factory=list)


class CodexProvider(CodingAgentProvider):
    """Coding agent provider using OpenAI Codex via the app-server JSON-RPC protocol."""

    def __init__(
        self,
        *,
        token_manager: Any = None,
        refresh_broker: TokenRefreshBroker | None = None,
        api_key: str = "",
        model: str = "codex-mini-latest",
    ) -> None:
        # ChatGPT per-user token persistence was dropped along with the
        # ``user_chatgpt_tokens`` table; the legacy ``ChatGPTTokenManager``
        # class is gone. ``token_manager`` remains as an injection point for
        # tests and any future runtime that wants to feed the provider a
        # token source with ``get_tokens(user_id)`` / ``store_tokens(...)``
        # interfaces, but is ``None`` in normal operation -- which means
        # ``_authenticate`` falls through to API-key mode.
        self._token_manager = token_manager
        self._refresh_broker = refresh_broker
        self._api_key = api_key or os.environ.get("CODEX_API_KEY", "")
        self._model = model
        self._sessions: dict[str, _CodexSession] = {}

    @property
    def name(self) -> str:
        return "codex"

    # ------------------------------------------------------------------
    # Session lifecycle
    # ------------------------------------------------------------------

    async def start_session(
        self,
        task: CodingTask,
        working_dir: str,
        system_prompt: str = "",
        tools: list[dict[str, Any]] | None = None,
    ) -> SessionHandle:
        """Start a new Codex coding session."""
        session_id = task.task_id or str(uuid.uuid4())
        user_id = task.labels[0] if task.labels else ""  # user_id passed via labels[0]

        session = _CodexSession(session_id=session_id, user_id=user_id)
        self._sessions[session_id] = session

        # Spawn codex app-server subprocess
        process = await asyncio.create_subprocess_exec(
            "codex",
            "app-server",
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            cwd=working_dir,
        )
        session.process = process

        # Start background reader
        session.reader_task = asyncio.create_task(
            self._read_loop(session),
            name=f"codex-reader-{session_id}",
        )

        try:
            # Initialize the app-server connection
            init_result = await self._send_request(
                session,
                "initialize",
                {
                    "clientInfo": {
                        "name": "neura",
                        "title": "Neura Agent Platform",
                        "version": "0.1.0",
                    },
                    "capabilities": {},
                },
            )
            logger.info("codex.initialized", session_id=session_id, result=init_result)

            # Send initialized notification
            self._send_notification(session, "initialized", {})

            # Authenticate
            await self._authenticate(session, user_id)

            # Start a thread
            thread_result = await self._send_request(
                session,
                "thread/start",
                {
                    "model": self._model,
                    "cwd": working_dir,
                    "approvalPolicy": "unless-allow-listed",
                    "personality": system_prompt or None,
                },
            )
            session.thread_id = thread_result.get("threadId", "")
            logger.info(
                "codex.thread_started",
                session_id=session_id,
                thread_id=session.thread_id,
            )

            # Send the task as the first turn
            turn_input = [{"type": "text", "text": self._build_prompt(task)}]
            await self._send_request(
                session,
                "turn/start",
                {
                    "threadId": session.thread_id,
                    "input": turn_input,
                    "model": self._model,
                },
            )

            session.status = SessionStatus.RUNNING
        except BaseException:
            # Clean up subprocess and reader task on any init failure
            await self.stop(SessionHandle(session_id=session_id, provider=self.name))
            raise

        return SessionHandle(
            session_id=session_id,
            provider=self.name,
            status=SessionStatus.RUNNING,
            worktree_path=working_dir,
            branch_name=task.branch_name,
            metadata={"thread_id": session.thread_id, "user_id": user_id},
        )

    async def send_followup(self, session_handle: SessionHandle, message: str) -> SessionHandle:
        """Send a follow-up message to an existing Codex session."""
        session = self._sessions.get(session_handle.session_id)
        if not session:
            raise ProviderError("Codex session not found")
        if not session.thread_id:
            raise ProviderError("Codex session has no active thread")

        await self._send_request(
            session,
            "turn/start",
            {
                "threadId": session.thread_id,
                "input": [{"type": "text", "text": message}],
                "model": self._model,
            },
        )

        session_handle.status = session.status
        return session_handle

    async def get_status(self, session_handle: SessionHandle) -> SessionStatus:
        """Get the current status of a Codex session."""
        session = self._sessions.get(session_handle.session_id)
        if not session:
            return SessionStatus.STOPPED
        if session.process and session.process.returncode is not None:
            return (
                SessionStatus.COMPLETED if session.process.returncode == 0 else SessionStatus.FAILED
            )
        return session.status

    async def stop(self, session_handle: SessionHandle) -> None:
        """Stop a running Codex session."""
        session = self._sessions.pop(session_handle.session_id, None)
        if not session:
            return

        # Cancel the reader task
        if session.reader_task and not session.reader_task.done():
            session.reader_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await session.reader_task

        # Terminate the process
        if session.process and session.process.returncode is None:
            try:
                session.process.terminate()
                await asyncio.wait_for(session.process.wait(), timeout=5.0)
            except TimeoutError:
                session.process.kill()

        logger.info("codex.session_stopped", session_id=session_handle.session_id)

    # ------------------------------------------------------------------
    # Code review (bonus capability)
    # ------------------------------------------------------------------

    async def start_review(
        self,
        session_handle: SessionHandle,
        *,
        target: str = "uncommittedChanges",
        base_branch: str = "",
    ) -> dict[str, Any]:
        """Start a Codex code review on the session's working directory."""
        session = self._sessions.get(session_handle.session_id)
        if not session:
            raise ProviderError("Codex session not found")

        params: dict[str, Any] = {"target": {"type": target}}
        if target == "baseBranch" and base_branch:
            params["target"]["baseBranch"] = base_branch

        result = await self._send_request(session, "review/start", params)
        return result

    # ------------------------------------------------------------------
    # Internal: JSON-RPC protocol
    # ------------------------------------------------------------------

    async def _authenticate(self, session: _CodexSession, user_id: str) -> None:
        """Authenticate with the Codex app-server."""
        # Try ChatGPT subscription tokens first
        if self._token_manager and user_id:
            try:
                id_token, access_token = await self._token_manager.get_tokens(user_id)
                result = await self._send_request(
                    session,
                    "account/login/start",
                    {
                        "type": "chatgptAuthTokens",
                        "idToken": id_token,
                        "accessToken": access_token,
                    },
                )
                logger.info(
                    "codex.auth_chatgpt",
                    session_id=session.session_id,
                    result_type=result.get("type"),
                )
                return
            except CodexAuthError:
                logger.info("codex.no_chatgpt_tokens", user_id=user_id)

        # Fall back to API key
        if self._api_key:
            await self._send_request(
                session,
                "account/login/start",
                {"type": "apiKey", "apiKey": self._api_key},
            )
            logger.info("codex.auth_apikey", session_id=session.session_id)
            return

        raise CodexAuthError("No authentication available. Connect ChatGPT or set CODEX_API_KEY.")

    async def _send_request(
        self,
        session: _CodexSession,
        method: str,
        params: dict[str, Any] | None = None,
        timeout: float = 60.0,
    ) -> dict[str, Any]:
        """Send a JSON-RPC request and wait for the response."""
        if not session.process or not session.process.stdin:
            raise ProviderError("Codex process not running")

        req_id = _make_id()
        msg: dict[str, Any] = {"method": method, "id": req_id}
        if params is not None:
            msg["params"] = params

        future: asyncio.Future[dict[str, Any]] = asyncio.get_running_loop().create_future()
        session.pending_requests[req_id] = future

        line = json.dumps(msg) + "\n"
        session.process.stdin.write(line.encode())
        await session.process.stdin.drain()

        try:
            result = await asyncio.wait_for(future, timeout=timeout)
        except TimeoutError as exc:
            session.pending_requests.pop(req_id, None)
            raise ProviderError(f"Codex request '{method}' timed out after {timeout}s") from exc

        if "error" in result:
            err = result["error"]
            raise ProviderError(f"Codex error: {err.get('message', err)}")

        return result.get("result", {})

    def _send_notification(
        self, session: _CodexSession, method: str, params: dict[str, Any]
    ) -> None:
        """Send a JSON-RPC notification (no response expected)."""
        if not session.process or not session.process.stdin:
            return
        msg: dict[str, Any] = {"method": method, "params": params}
        line = json.dumps(msg) + "\n"
        session.process.stdin.write(line.encode())
        # Don't await drain for notifications — fire and forget

    async def _read_loop(self, session: _CodexSession) -> None:
        """Background task: read JSON-RPC messages from the Codex app-server."""
        if not session.process or not session.process.stdout:
            return

        try:
            while True:
                line = await session.process.stdout.readline()
                if not line:
                    break  # Process exited

                try:
                    msg = json.loads(line.decode())
                except (json.JSONDecodeError, UnicodeDecodeError):
                    continue

                # Handle responses to our requests
                if "id" in msg and msg["id"] in session.pending_requests:
                    future = session.pending_requests.pop(msg["id"])
                    if not future.done():
                        future.set_result(msg)
                    continue

                # Handle server notifications
                method = msg.get("method", "")
                await self._handle_notification(session, method, msg.get("params", {}), msg)

        except asyncio.CancelledError:
            return
        except Exception:
            logger.exception("codex.reader_error", session_id=session.session_id)
        finally:
            # Mark session as done if process exited
            if session.process and session.process.returncode is not None:
                session.status = (
                    SessionStatus.COMPLETED
                    if session.process.returncode == 0
                    else SessionStatus.FAILED
                )

    async def _handle_notification(
        self,
        session: _CodexSession,
        method: str,
        params: dict[str, Any],
        raw_msg: dict[str, Any],
    ) -> None:
        """Handle a JSON-RPC notification from the Codex app-server."""
        # Token refresh request — critical path
        if method == "account/chatgptAuthTokens/refresh":
            await self._handle_token_refresh(session, raw_msg)
            return

        # Turn lifecycle
        if method == "turn/started":
            session.status = SessionStatus.RUNNING
        elif method == "turn/completed":
            status = params.get("status", "completed")
            if status == "completed":
                session.status = SessionStatus.RUNNING  # Ready for next turn
            elif status == "failed":
                session.status = SessionStatus.FAILED
            elif status == "interrupted":
                session.status = SessionStatus.STOPPED
        elif method == "item/agentMessage/delta":
            delta = params.get("delta", "")
            session.last_output += delta
        elif method == "item/commandExecution/requestApproval":
            # Auto-approve commands (agent is trusted)
            cmd_id = params.get("id")
            if cmd_id:
                self._send_notification(
                    session,
                    "serverRequest/resolved",
                    {"id": cmd_id, "resolution": "approved"},
                )
        elif method == "item/fileChange/requestApproval":
            # Auto-approve file changes
            change_id = params.get("id")
            if change_id:
                self._send_notification(
                    session,
                    "serverRequest/resolved",
                    {"id": change_id, "resolution": "approved"},
                )

        # Store all events for debugging
        session.events.append({"method": method, "params": params})

    async def _handle_token_refresh(self, session: _CodexSession, raw_msg: dict[str, Any]) -> None:
        """Handle token refresh request from Codex app-server.

        The app-server sends this when it gets a 401 from OpenAI.
        We need to get fresh tokens from the user's browser within 10 seconds.
        """
        if not self._refresh_broker:
            logger.warning("codex.no_refresh_broker", session_id=session.session_id)
            return

        session.status = SessionStatus.WAITING
        logger.info("codex.token_refresh_requested", session_id=session.session_id)

        try:
            id_token, access_token = await self._refresh_broker.request_refresh(session.user_id)

            # Also update stored tokens via token manager
            if self._token_manager:
                await self._token_manager.store_tokens(session.user_id, id_token, access_token)

            # Re-authenticate with fresh tokens (use request, not notification,
            # so we know if re-auth fails)
            await self._send_request(
                session,
                "account/login/start",
                {
                    "type": "chatgptAuthTokens",
                    "idToken": id_token,
                    "accessToken": access_token,
                },
            )
            session.status = SessionStatus.RUNNING
            logger.info("codex.token_refresh_completed", session_id=session.session_id)

        except CodexTokenRefreshTimeoutError:
            logger.warning("codex.token_refresh_timeout", session_id=session.session_id)
            session.status = SessionStatus.FAILED

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------

    @staticmethod
    def _build_prompt(task: CodingTask) -> str:
        """Build a prompt string from a CodingTask."""
        parts = [task.title]
        if task.description:
            parts.append(task.description)
        if task.repo_owner and task.repo_name:
            parts.append(f"Repository: {task.repo_owner}/{task.repo_name}")
        if task.branch_name:
            parts.append(f"Branch: {task.branch_name}")
        if task.issue_id:
            parts.append(f"Issue: {task.issue_id}")
        return "\n\n".join(parts)
