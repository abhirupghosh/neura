"""Flow registry for managing available flow definitions."""

from __future__ import annotations

from neura.events.normalized import NormalizedEvent
from neura.flows.base import FlowDefinition


class FlowRegistry:
    """Registry that holds available flow definitions."""

    def __init__(self) -> None:
        self._flows: list[FlowDefinition] = []

    def register(self, flow: FlowDefinition) -> None:
        """Register a flow definition."""
        self._flows.append(flow)

    def get_matching_flows(self, event: NormalizedEvent) -> list[FlowDefinition]:
        """Return all flows whose ``matches()`` returns True for the event."""
        return [f for f in self._flows if f.matches(event)]

    def list_flows(self) -> list[FlowDefinition]:
        """Return all registered flows."""
        return list(self._flows)
