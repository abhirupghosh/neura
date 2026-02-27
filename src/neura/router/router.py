"""Event router that dispatches normalized events to flows."""

from __future__ import annotations

import structlog

from neura.events.normalized import NormalizedEvent
from neura.flows.base import FlowDefinition
from neura.router.registry import FlowRegistry

logger = structlog.get_logger(__name__)


class EventRouter:
    """Routes normalized events to matching flow definitions.

    Supports optional repo-aware routing: callers can restrict matches to a
    specific ``repo_owner``/``repo_name`` pair using :meth:`route_for_repo`
    and :meth:`route_all_for_repo`.
    """

    def __init__(self, registry: FlowRegistry) -> None:
        self._registry = registry

    # ------------------------------------------------------------------
    # Original routing (source + event_type matching)
    # ------------------------------------------------------------------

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

    # ------------------------------------------------------------------
    # Repo-aware routing (NEURA-306)
    # ------------------------------------------------------------------

    def route_for_repo(
        self,
        event: NormalizedEvent,
        repo_owner: str,
        repo_name: str,
    ) -> FlowDefinition | None:
        """Return the first matching flow, restricted to the given repo.

        The event's ``repo_owner`` and ``repo_name`` fields are checked
        against the provided values.  If they do not match, ``None`` is
        returned immediately.
        """
        if not self._repo_matches(event, repo_owner, repo_name):
            logger.info(
                "repo_mismatch",
                event_owner=event.repo_owner,
                event_name=event.repo_name,
                expected_owner=repo_owner,
                expected_name=repo_name,
            )
            return None
        return self.route(event)

    def route_all_for_repo(
        self,
        event: NormalizedEvent,
        repo_owner: str,
        repo_name: str,
    ) -> list[FlowDefinition]:
        """Return all matching flows, restricted to the given repo."""
        if not self._repo_matches(event, repo_owner, repo_name):
            logger.info(
                "repo_mismatch",
                event_owner=event.repo_owner,
                event_name=event.repo_name,
                expected_owner=repo_owner,
                expected_name=repo_name,
            )
            return []
        return self.route_all(event)

    @staticmethod
    def _repo_matches(event: NormalizedEvent, owner: str, name: str) -> bool:
        """Return True if the event's repo fields match ``owner/name``."""
        return event.repo_owner == owner and event.repo_name == name
