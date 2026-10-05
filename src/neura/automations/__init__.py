"""Automations primitive (project 014).

Top-level package re-exporting the public surface so callers can write
``from neura.automations import AutomationKind`` instead of reaching
into the submodule layout.

Importing this package also imports :mod:`neura.automations.kinds`,
which causes each kind's ``@register`` to fire — see ADR-0020 §2.
"""

from __future__ import annotations

# Side-effect import — register all bundled kinds.
from neura.automations import kinds as _kinds  # noqa: F401, E402
from neura.automations.base import (
    AutomationKind,
    BriefBlock,
    ModelConfig,
    ToolGrants,
    default_model_config,
    default_tool_grants,
    effective_model_config,
)
from neura.automations.observability import (
    PHASE_EMITTING,
    PHASE_FOLLOW_UP,
    PHASE_GATHERING,
    PHASE_SUMMARIZING,
    AutomationTraceHandle,
    AutomationTraceTags,
)
from neura.automations.registry import KIND_REGISTRY, list_kinds, register, resolve
from neura.automations.runner import AutomationRunner
from neura.automations.scheduler import (
    compute_next_run_at,
    initial_next_run_at,
    resolve_fan_out,
)
from neura.automations.types import Brief, ChatHandle, KVStore, RunContext, build_brief_validator

__all__ = [
    "AutomationKind",
    "AutomationRunner",
    "AutomationTraceHandle",
    "AutomationTraceTags",
    "Brief",
    "BriefBlock",
    "ChatHandle",
    "KIND_REGISTRY",
    "KVStore",
    "ModelConfig",
    "PHASE_EMITTING",
    "PHASE_FOLLOW_UP",
    "PHASE_GATHERING",
    "PHASE_SUMMARIZING",
    "RunContext",
    "ToolGrants",
    "build_brief_validator",
    "compute_next_run_at",
    "default_model_config",
    "effective_model_config",
    "default_tool_grants",
    "initial_next_run_at",
    "list_kinds",
    "register",
    "resolve",
    "resolve_fan_out",
]
