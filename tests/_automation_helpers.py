"""Shared test helpers for the automation test files."""

from __future__ import annotations

from neura.automations.observability import AutomationTraceHandle
from neura.automations.types import KVStore, RunContext

__all__ = ["KVStore", "rebuild_run_context"]


def rebuild_run_context() -> None:
    """Rebuild ``RunContext`` with all forward refs visible to Pydantic."""
    RunContext.model_rebuild(
        _types_namespace={
            "AutomationTraceHandle": AutomationTraceHandle,
            "KVStore": KVStore,
        }
    )
