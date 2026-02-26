"""Tests for FlowRegistry."""

from __future__ import annotations

from typing import Any

from runners.flows.base import FlowDefinition, FlowResult, NormalizedEvent
from runners.router.registry import FlowRegistry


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


class TestFlowRegistry:
    def test_register_and_list(self) -> None:
        registry = FlowRegistry()
        assert registry.list_flows() == []
        pr = _PRFlow()
        registry.register(pr)
        assert registry.list_flows() == [pr]

    def test_register_multiple(self) -> None:
        registry = FlowRegistry()
        pr = _PRFlow()
        issue = _IssueFlow()
        registry.register(pr)
        registry.register(issue)
        assert len(registry.list_flows()) == 2

    def test_get_matching_flows_returns_matching(self) -> None:
        registry = FlowRegistry()
        registry.register(_PRFlow())
        registry.register(_IssueFlow())
        pr_event = NormalizedEvent(source="github", event_type="pull_request", action="opened")
        matches = registry.get_matching_flows(pr_event)
        assert len(matches) == 1
        assert matches[0].name == "pr-review"

    def test_get_matching_flows_returns_empty_on_no_match(self) -> None:
        registry = FlowRegistry()
        registry.register(_PRFlow())
        push_event = NormalizedEvent(source="github", event_type="push", action="created")
        assert registry.get_matching_flows(push_event) == []

    def test_get_matching_flows_returns_all_matching(self) -> None:
        registry = FlowRegistry()
        pr1 = _PRFlow()
        pr2 = _PRFlow()  # second flow that also matches PR events
        registry.register(pr1)
        registry.register(pr2)
        pr_event = NormalizedEvent(source="github", event_type="pull_request", action="opened")
        assert len(registry.get_matching_flows(pr_event)) == 2

    def test_list_flows_returns_copy(self) -> None:
        registry = FlowRegistry()
        registry.register(_PRFlow())
        flows = registry.list_flows()
        flows.clear()
        assert len(registry.list_flows()) == 1
