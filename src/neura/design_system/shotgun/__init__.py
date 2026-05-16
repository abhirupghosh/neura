"""Prototype shotgun engine.

The "shotgun" generates N image variants of a design-system block in one
batch via OpenAI's image API, persists them to ``prototype_runs`` /
``prototypes``, and lets reviewers vote / rank / comment via
``prototype_feedback``. A child run can be launched with the parent
feedback baked into its prompt for iterative refinement.

Public surface (consumed by the router + MCP tools):

- :class:`ShotgunEngine` — high-level launcher + background worker.
- :class:`ImageStorage` / :class:`LocalFilesystemImageStorage` — storage
  backend abstraction.
- :class:`OpenAIImageClient` — thin async wrapper over the image API.
- :func:`build_prompt_context` / :func:`render_prompt` — prompt builder.

The engine writes images to local disk by default; replacing the backend
with S3 is a one-class change.
"""

from __future__ import annotations

from neura.design_system.shotgun.engine import (
    DEFAULT_SHOTGUN_MODEL,
    ShotgunEngine,
    ShotgunGenerationError,
)
from neura.design_system.shotgun.openai_client import OpenAIImageClient
from neura.design_system.shotgun.prompt import build_prompt_context, render_prompt
from neura.design_system.shotgun.storage import (
    ImageStorage,
    LocalFilesystemImageStorage,
)

__all__ = [
    "DEFAULT_SHOTGUN_MODEL",
    "ImageStorage",
    "LocalFilesystemImageStorage",
    "OpenAIImageClient",
    "ShotgunEngine",
    "ShotgunGenerationError",
    "build_prompt_context",
    "render_prompt",
]
