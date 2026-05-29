"""Sandbox provider contract — ABC + pydantic config/result models.

A ``SandboxProvider`` boots an isolated environment, runs an in-sandbox
coding runtime (Codex CLI by default) against a target repo, and returns a
structured result. ``ModalSandboxProvider`` is the v1 implementation; the
ABC keeps Railway/self-hosted Docker open as alternatives
([ADR-0022](../../../../docs/decisions/0022-modal-sandbox-coding-harness.md)).

``SandboxRunResult.events`` mirrors the JSONL emitted by ``codex exec --json``
(``thread.started``, ``turn.started``, ``turn.completed``/``turn.failed``,
``error`` …) — the event source the P4 WebSocket bridge will fan out.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

# Runtimes baked into the sandbox image. Codex CLI is the v1 default; OpenCode
# and Pi are imaged + selectable from P2 (spec §Phased delivery).
SandboxRuntime = Literal["codex", "opencode", "pi"]


class SandboxConfig(BaseModel):
    """Inputs for one background coding session.

    One ``SandboxConfig`` describes a single ``run_session`` invocation: which
    repo + branch to work on, which runtime to drive, who the acting user is
    (for PR attribution + per-user Codex spend), the natural-language task, and
    the brokered credentials injected into the ephemeral environment.

    Credentials are passed in (never read from the environment by the provider)
    so the dispatch path stays the single place that decrypts them, and so the
    provider is trivially mockable in tests.
    """

    model_config = ConfigDict(extra="forbid")

    repo_full_name: str = Field(
        ...,
        description="``owner/repo`` of the target repo (e.g. ``abhirupghosh/neura``).",
    )
    branch: str = Field(
        ...,
        description="Branch the session works on (created/pushed by the runtime).",
    )
    runtime: SandboxRuntime = Field(
        default="codex",
        description="In-sandbox coding runtime. Codex CLI is the v1 default.",
    )
    actor_user_id: str = Field(
        ...,
        description=(
            "Neura user who triggered the session — drives PR attribution and per-user Codex spend."
        ),
    )
    prompt: str = Field(
        ...,
        description="Natural-language task handed to the runtime (the codex exec prompt).",
    )
    github_token: str | None = Field(
        default=None,
        description=(
            "Short-lived GitHub token for clone/push. None for a no-clone or public dry run."
        ),
    )
    codex_auth_json: str | None = Field(
        default=None,
        description=(
            "Raw ``~/.codex/auth.json`` (``auth_mode=chatgpt``) dropped into "
            "``CODEX_HOME/auth.json`` inside the sandbox. None to fall back to "
            "an image-baked / API-key auth path."
        ),
    )


class SandboxRunResult(BaseModel):
    """Outcome of a ``run_session`` call.

    ``events`` mirrors ``codex exec --json`` JSONL (one dict per event).
    ``diff_stat`` is the ``git diff --stat`` of the working tree.
    ``cost_usd`` is populated when the runtime reports usage; otherwise None.
    """

    model_config = ConfigDict(extra="forbid")

    ok: bool = Field(
        ..., description="True when the runtime exited 0 and produced a usable result."
    )
    branch: str = Field(
        ..., description="Branch the session worked on (mirrors the config branch)."
    )
    pr_url: str | None = Field(
        default=None,
        description="URL of the opened PR, if the session pushed and opened one.",
    )
    diff_stat: str = Field(default="", description="``git diff --stat`` of the session's changes.")
    events: list[dict[str, Any]] = Field(
        default_factory=list,
        description="Parsed ``codex exec --json`` event stream (the bridge feed).",
    )
    last_message: str = Field(
        default="",
        description="Final assistant message from the runtime (``codex exec -o`` output).",
    )
    cost_usd: float | None = Field(
        default=None,
        description="Session cost in USD when reported by the runtime, else None.",
    )
    error: str | None = Field(
        default=None,
        description="Human-readable failure reason when ``ok`` is False, else None.",
    )


class SandboxProvider(ABC):
    """Abstract background-sandbox provider.

    Implementations boot an isolated environment, clone the target repo, drop
    the brokered credentials, drive the chosen runtime, and return a
    ``SandboxRunResult``. The contract is intentionally one method — providers
    own their full lifecycle (image, boot, teardown) internally.
    """

    @abstractmethod
    async def run_session(self, config: SandboxConfig) -> SandboxRunResult:
        """Run one coding session end-to-end in an isolated sandbox.

        Boots the environment, clones ``config.repo_full_name`` at
        ``config.branch``, injects ``config.github_token`` /
        ``config.codex_auth_json``, drives ``config.runtime`` against
        ``config.prompt``, and returns the structured result. Must never raise
        for an in-sandbox runtime failure — surface it via
        ``SandboxRunResult(ok=False, error=...)``. May raise only for provider
        infrastructure errors (e.g. the sandbox vendor is unreachable).
        """
        raise NotImplementedError


__all__ = [
    "SandboxConfig",
    "SandboxProvider",
    "SandboxRunResult",
    "SandboxRuntime",
]
