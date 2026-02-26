"""Tests for EventRouter."""

from __future__ import annotations

from typing import Any

from neura.flows.base import FlowDefinition, FlowResult, NormalizedEvent
from neura.router.registry import FlowRegistry
from neura.router.router import EventRouter


class _PRFlow(FlowDefinition):
    @property
    def name(self) -> str:
        return "pr-review"

    @property
    def description(self) -> str:
        return "Review pull requests"

    def matches(self, event: NormalizedEvent) -> bool:
        return event.event_type == "pull_request"

    async def execute(self, event: NormalizedEvent, context: dict[str, Any]) -> FlowResult:
        return FlowResult(success=True, output="reviewed", duration_seconds=1.0)


class _IssueFlow(FlowDefinition):
    @property
    def name(self) -> str:
        return "issue-triage"

    @property
    def description(self) -> str:
        return "Triage issues"

    def matches(self, event: NormalizedEvent) -> bool:
        return event.event_type == "issues"

    async def execute(self, event: NormalizedEvent, context: dict[str, Any]) -> FlowResult:
        return FlowResult(success=True, output="triaged", duration_seconds=0.5)


def _make_registry(*flows: FlowDefinition) -> FlowRegistry:
    registry = FlowRegistry()
    for f in flows:
        registry.register(f)
    return registry


class TestEventRouter:
    def test_route_returns_first_match(self) -> None:
        router = EventRouter(_make_registry(_PRFlow(), _IssueFlow()))
        event = NormalizedEvent(source="github", event_type="pull_request", action="opened")
        flow = router.route(event)
        assert flow is not None
        assert flow.name == "pr-review"

    def test_route_returns_none_when_no_match(self) -> None:
        router = EventRouter(_make_registry(_PRFlow()))
        event = NormalizedEvent(source="github", event_type="push", action="created")
        assert router.route(event) is None

    def test_route_all_returns_all_matches(self) -> None:
        pr1 = _PRFlow()
        pr2 = _PRFlow()
        router = EventRouter(_make_registry(pr1, pr2, _IssueFlow()))
        event = NormalizedEvent(source="github", event_type="pull_request", action="opened")
        flows = router.route_all(event)
        assert len(flows) == 2
        assert all(f.name == "pr-review" for f in flows)

    def test_route_all_returns_empty_on_no_match(self) -> None:
        router = EventRouter(_make_registry(_PRFlow()))
        event = NormalizedEvent(source="github", event_type="push", action="created")
        assert router.route_all(event) == []

    def test_route_with_empty_registry(self) -> None:
        router = EventRouter(FlowRegistry())
        event = NormalizedEvent(source="github", event_type="pull_request", action="opened")
        assert router.route(event) is None
        assert router.route_all(event) == []

    def test_route_respects_registration_order(self) -> None:
        """route() returns the first registered matching flow."""
        issue_flow = _IssueFlow()
        pr_flow = _PRFlow()
        # register issue first, then PR
        router = EventRouter(_make_registry(issue_flow, pr_flow))
        event = NormalizedEvent(source="github", event_type="issues", action="opened")
        flow = router.route(event)
        assert flow is issue_flow


# ---------------------------------------------------------------------------
# Repo-aware routing tests (NEURA-306)
# ---------------------------------------------------------------------------


class TestEventRouterRepoAware:
    """Tests for route_for_repo and route_all_for_repo."""

    def test_route_for_repo_matches(self) -> None:
        router = EventRouter(_make_registry(_PRFlow()))
        event = NormalizedEvent(
            source="github",
            event_type="pull_request",
            action="opened",
            repo_owner="Org",
            repo_name="repo",
        )
        flow = router.route_for_repo(event, "Org", "repo")
        assert flow is not None
        assert flow.name == "pr-review"

    def test_route_for_repo_mismatch_owner(self) -> None:
        router = EventRouter(_make_registry(_PRFlow()))
        event = NormalizedEvent(
            source="github",
            event_type="pull_request",
            action="opened",
            repo_owner="OtherOrg",
            repo_name="repo",
        )
        assert router.route_for_repo(event, "Org", "repo") is None

    def test_route_for_repo_mismatch_name(self) -> None:
        router = EventRouter(_make_registry(_PRFlow()))
        event = NormalizedEvent(
            source="github",
            event_type="pull_request",
            action="opened",
            repo_owner="Org",
            repo_name="other-repo",
        )
        assert router.route_for_repo(event, "Org", "repo") is None

    def test_route_for_repo_no_flow_match(self) -> None:
        router = EventRouter(_make_registry(_PRFlow()))
        event = NormalizedEvent(
            source="github",
            event_type="push",
            action="created",
            repo_owner="Org",
            repo_name="repo",
        )
        assert router.route_for_repo(event, "Org", "repo") is None

    def test_route_all_for_repo_matches(self) -> None:
        pr1 = _PRFlow()
        pr2 = _PRFlow()
        router = EventRouter(_make_registry(pr1, pr2))
        event = NormalizedEvent(
            source="github",
            event_type="pull_request",
            action="opened",
            repo_owner="Org",
            repo_name="repo",
        )
        flows = router.route_all_for_repo(event, "Org", "repo")
        assert len(flows) == 2

    def test_route_all_for_repo_mismatch(self) -> None:
        router = EventRouter(_make_registry(_PRFlow()))
        event = NormalizedEvent(
            source="github",
            event_type="pull_request",
            action="opened",
            repo_owner="Wrong",
            repo_name="repo",
        )
        assert router.route_all_for_repo(event, "Org", "repo") == []

    def test_route_for_repo_empty_owner_on_event(self) -> None:
        """Events without repo info should not match any repo filter."""
        router = EventRouter(_make_registry(_PRFlow()))
        event = NormalizedEvent(
            source="github",
            event_type="pull_request",
            action="opened",
        )
        assert router.route_for_repo(event, "Org", "repo") is None

    def test_route_for_repo_case_sensitive(self) -> None:
        """Repo matching is case-sensitive."""
        router = EventRouter(_make_registry(_PRFlow()))
        event = NormalizedEvent(
            source="github",
            event_type="pull_request",
            action="opened",
            repo_owner="org",
            repo_name="Repo",
        )
        assert router.route_for_repo(event, "Org", "Repo") is None
