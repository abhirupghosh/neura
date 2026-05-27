"""Langfuse helpers specific to automation runs (project 014).

Per ADR-0019 §5 every automation chat opens one Langfuse trace whose
trace-level tags are stamped at creation:

* ``automation_id``
* ``automation_kind``
* ``kind_version``
* ``automation_run_id``
* ``scope``
* ``owner_user_id``
* ``fan_out_person_id`` (nullable)
* ``phase`` (``gathering`` → ``summarizing`` → ``emitting`` →
  ``follow_up``)

This module wraps the generic helpers in
:mod:`neura.observability.langfuse` so the runner has a small, typed
surface to call instead of hand-assembling metadata at every step.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import structlog

from neura.observability.langfuse import (
    end_langfuse_observation,
    get_langfuse_client,
    observation_ids,
    start_langfuse_observation,
    update_langfuse_observation,
)

log = structlog.get_logger(__name__)

# Macro-step phases stamped onto the trace metadata as the runner
# advances. The frontend reads these (via the trace tag) to render the
# brief metadata pill with the right state.
PHASE_GATHERING = "gathering"
PHASE_SUMMARIZING = "summarizing"
PHASE_EMITTING = "emitting"
PHASE_FOLLOW_UP = "follow_up"


@dataclass
class AutomationTraceTags:
    """Static dimensions that pin a Langfuse trace to one automation run.

    Field ordering mirrors ADR-0019 §5 exactly so it's easy to spot in
    diff review when something changes upstream.
    """

    automation_id: str
    automation_kind: str
    kind_version: int
    automation_run_id: str
    scope: str
    owner_user_id: str
    fan_out_person_id: str | None = None

    def as_metadata(self, *, phase: str) -> dict[str, Any]:
        """Return a Langfuse metadata dict tagged with the seven dims + phase."""
        return {
            "automation_id": self.automation_id,
            "automation_kind": self.automation_kind,
            "kind_version": self.kind_version,
            "automation_run_id": self.automation_run_id,
            "scope": self.scope,
            "owner_user_id": self.owner_user_id,
            "fan_out_person_id": self.fan_out_person_id,
            "phase": phase,
            # Tags surface in Langfuse's UI as filter chips. Keep them
            # short, lower-case, and stable across versions.
            "langfuse_tags": [
                "automations",
                f"automation_kind:{self.automation_kind}",
                f"kind_version:{self.kind_version}",
                f"scope:{self.scope}",
            ],
        }


class AutomationTraceHandle:
    """Wraps the macro-level Langfuse observation for one automation run.

    The runner instantiates this on pickup; the kind only ever sees it
    via :class:`~neura.automations.types.RunContext`. ``set_phase``
    mutates the active span's metadata; nested per-tool-call spans are
    created by the runner directly via :func:`start_langfuse_observation`
    against the wrapped observation handle.
    """

    def __init__(
        self,
        *,
        tags: AutomationTraceTags,
        observation: Any | None,
        initial_phase: str = PHASE_GATHERING,
    ) -> None:
        self._tags = tags
        self._observation = observation
        self._phase = initial_phase

    @property
    def observation(self) -> Any | None:
        """Return the underlying Langfuse observation (may be None if telemetry is off)."""
        return self._observation

    @property
    def phase(self) -> str:
        return self._phase

    @property
    def trace_id(self) -> str | None:
        trace_id, _ = observation_ids(self._observation)
        return trace_id

    def set_phase(self, phase: str) -> None:
        """Advance the trace's ``phase`` metadata field.

        Best-effort — a Langfuse outage must not break the run, so the
        underlying helper already swallows update failures.
        """
        self._phase = phase
        update_langfuse_observation(
            self._observation,
            metadata=self._tags.as_metadata(phase=phase),
        )

    def tag_terminal(self, *, status: str, error: dict[str, Any] | None = None) -> None:
        """Stamp a final ``status`` (succeeded / failed / …) on the trace."""
        update_langfuse_observation(
            self._observation,
            metadata={
                **self._tags.as_metadata(phase=self._phase),
                "terminal_status": status,
                "terminal_error": error,
            },
        )

    def end(self) -> None:
        """End the wrapped observation (idempotent — safe on telemetry-off paths)."""
        end_langfuse_observation(self._observation)


def open_automation_trace(
    tags: AutomationTraceTags,
    *,
    name: str = "neura.automation.run",
) -> AutomationTraceHandle:
    """Open a new Langfuse trace for one automation run.

    Returns an :class:`AutomationTraceHandle` regardless of whether
    Langfuse is configured — calls into the handle just no-op when
    the observation is ``None``. This keeps the runner's happy path
    clear of feature-flag branching.
    """
    client = get_langfuse_client()
    observation = start_langfuse_observation(
        client,
        name=name,
        as_type="span",
        metadata=tags.as_metadata(phase=PHASE_GATHERING),
    )
    return AutomationTraceHandle(tags=tags, observation=observation)
