"""Codex App Server agent backend — calls the OpenAI Codex/responses API via httpx."""

from __future__ import annotations

import time
from pathlib import Path

import httpx
import structlog

from neura.agents.base import AgentBackend, AgentResult, AgentStatus
from neura.config import get_settings
from neura.observability.langfuse import (
    end_langfuse_observation,
    get_langfuse_client,
    start_langfuse_observation,
    update_langfuse_observation,
)

logger = structlog.get_logger(__name__)

DEFAULT_MODEL = "codex-mini-latest"
DEFAULT_TIMEOUT_SECONDS = 300  # 5 minutes
OPENAI_RESPONSES_URL = "https://api.openai.com/v1/responses"


class CodexAppServerAgent(AgentBackend):
    """Agent backend that calls the OpenAI Codex/responses API."""

    def __init__(
        self,
        *,
        model: str = DEFAULT_MODEL,
        timeout: float = DEFAULT_TIMEOUT_SECONDS,
        api_key: str | None = None,
    ) -> None:
        self._model = model
        self._timeout = timeout
        self._api_key = api_key or get_settings().OPENAI_API_KEY
        self._client: httpx.AsyncClient | None = None
        self._status = AgentStatus.IDLE

    @property
    def name(self) -> str:
        return "codex-app-server"

    @property
    def status(self) -> AgentStatus:
        return self._status

    async def run(self, prompt: str, working_dir: Path, **kwargs: object) -> AgentResult:
        """Send the prompt to the OpenAI Codex responses API and return the result."""
        self._status = AgentStatus.RUNNING
        start = time.monotonic()

        model = str(kwargs.get("model", self._model))

        instructions = f"Working directory: {working_dir}\n\n{prompt}"

        payload: dict = {
            "model": model,
            "input": instructions,
        }
        observation = start_langfuse_observation(
            get_langfuse_client(),
            name="neura.openai.responses",
            as_type="generation",
            input=payload,
            model=model,
            metadata={"backend": self.name, "working_dir": str(working_dir)},
        )

        headers = {
            "Authorization": f"Bearer {self._api_key}",
            "Content-Type": "application/json",
        }

        self._client = httpx.AsyncClient(timeout=httpx.Timeout(self._timeout))
        try:
            response = await self._client.post(
                OPENAI_RESPONSES_URL,
                json=payload,
                headers=headers,
            )

            elapsed = time.monotonic() - start

            if response.status_code != 200:
                self._status = AgentStatus.FAILED
                update_langfuse_observation(
                    observation,
                    output={"status": response.status_code, "body": response.text},
                    level="ERROR",
                    status_message=f"API error {response.status_code}",
                )
                return AgentResult(
                    output="",
                    exit_code=response.status_code,
                    duration_seconds=elapsed,
                    backend=self.name,
                    error=f"API error {response.status_code}: {response.text}",
                )

            body = response.json()
            output_text = _extract_output(body)

            self._status = AgentStatus.COMPLETED
            update_langfuse_observation(
                observation,
                output={"body": body, "output_text": output_text},
            )
            return AgentResult(
                output=output_text,
                exit_code=0,
                duration_seconds=elapsed,
                backend=self.name,
            )

        except httpx.TimeoutException:
            elapsed = time.monotonic() - start
            self._status = AgentStatus.FAILED
            update_langfuse_observation(
                observation,
                output={"error": f"Request timed out after {self._timeout}s"},
                level="ERROR",
                status_message=f"Request timed out after {self._timeout}s",
            )
            return AgentResult(
                output="",
                exit_code=-1,
                duration_seconds=elapsed,
                backend=self.name,
                error=f"Request timed out after {self._timeout}s",
            )
        except httpx.HTTPError as exc:
            elapsed = time.monotonic() - start
            self._status = AgentStatus.FAILED
            update_langfuse_observation(
                observation,
                output={"error": str(exc)},
                level="ERROR",
                status_message=f"HTTP error: {exc}",
            )
            return AgentResult(
                output="",
                exit_code=-1,
                duration_seconds=elapsed,
                backend=self.name,
                error=f"HTTP error: {exc}",
            )
        finally:
            end_langfuse_observation(observation)
            await self._client.aclose()
            self._client = None

    async def stop(self) -> None:
        """Cancel any in-flight HTTP request."""
        if self._client is not None:
            await self._client.aclose()
            self._client = None
        self._status = AgentStatus.STOPPED


def _extract_output(body: dict) -> str:
    """Extract text output from the OpenAI responses API body.

    The responses API returns an ``output`` list of items. Each item with
    ``type: "message"`` contains a ``content`` list with text blocks.
    """
    parts: list[str] = []
    for item in body.get("output", []):
        if item.get("type") != "message":
            continue
        for block in item.get("content", []):
            if block.get("type") == "output_text":
                parts.append(block.get("text", ""))
    return "\n".join(parts) if parts else ""
