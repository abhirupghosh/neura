"""Background coding harness — sandbox data plane (project 015 / NEURA-636).

This package owns the *data plane* of the Background Coding Harness: the
provider abstraction that boots an isolated environment, runs an in-sandbox
coding runtime (Codex CLI by default), and reports back; plus the thin MCP
client the sandbox uses to claim/heartbeat/progress/release a Linear ticket
through Neura's unchanged ``agent-orchestrator`` MCP.

Layout
------
- ``providers.base``    — ``SandboxProvider`` ABC + ``SandboxConfig`` /
  ``SandboxRunResult`` pydantic models (the provider contract).
- ``providers.modal``   — ``ModalSandboxProvider``: the validated P0 Modal +
  Codex CLI approach (image with the codex CLI, inject ChatGPT auth, run
  ``codex exec --json``). ``modal`` is imported lazily so this module loads
  with no Modal creds.
- ``orchestrator_client`` — ``OrchestratorClient``: async httpx client to the
  ``/mcp/agent-orchestrator`` MCP endpoint. The canonical tool names live
  here in one place (the NEURA-619 rename to ``/mcp/agent-workbench`` is a
  one-line change).

The orchestrator MCP itself is NOT modified — the sandbox is a *client*
([ADR-0022](../../../docs/decisions/0022-modal-sandbox-coding-harness.md) §3).
"""

from __future__ import annotations

from neura.sandbox.orchestrator_client import OrchestratorClient, OrchestratorClientError
from neura.sandbox.providers.base import (
    SandboxConfig,
    SandboxProvider,
    SandboxRunResult,
)
from neura.sandbox.providers.modal import ModalSandboxProvider

__all__ = [
    "ModalSandboxProvider",
    "OrchestratorClient",
    "OrchestratorClientError",
    "SandboxConfig",
    "SandboxProvider",
    "SandboxRunResult",
]
