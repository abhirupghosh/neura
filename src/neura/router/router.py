"""Event router that dispatches normalized events to flows."""

from __future__ import annotations

import structlog

from neura.events.normalized import NormalizedEvent
from neura.flows.base import FlowDefinition
from neura.router.registry import FlowRegistry

logger = structlog.get_logger(__name__)


class EventRouter:
    """Routes normalized events to matching flow definitions."""

    def __init__(self, registry: FlowRegistry) -> None:
        self._registry = registry

    def route(self, event: NormalizedEvent) -> FlowDefinition | None:
        """Return the first matching flow for the event, or None."""
        matches = self._registry.get_matching_flows(event)
        if not matches:
            logger.info("no_matching_flow", source=event.source, event_type=event.event_type)
            return None
        flow = matches[0]
        logger.info(
            "routed_event",
            source=event.source,
            event_type=event.event_type,
            action=event.action,
            flow=flow.name,
        )
        return flow

    def route_all(self, event: NormalizedEvent) -> list[FlowDefinition]:
        """Return all matching flows for the event."""
        matches = self._registry.get_matching_flows(event)
        logger.info(
            "routed_event_all",
            source=event.source,
            event_type=event.event_type,
            action=event.action,
            matched_count=len(matches),
            flows=[f.name for f in matches],
        )
        return matches
