"""Tests for FlowDefinition ABC and FlowResult."""

from __future__ import annotations

from typing import Any

import pytest

from runners.flows.base import FlowDefinition, FlowResult, NormalizedEvent


class _StubFlow(FlowDefinition):
    """Concrete stub for testing the ABC."""

    @property
    def name(self) -> str:
        return "stub-flow"

    @property
    def description(self) -> str:
        return "A stub flow for tests"

    def matches(self, event: NormalizedEvent) -> bool:
        return event.event_type == "pull_request"

    async def execute(self, event: NormalizedEvent, context: dict[str, Any]) -> FlowResult:
        return FlowResult(success=True, output="done", duration_seconds=0.1)


class TestFlowResult:
    def test_flow_result_success(self) -> None:
        result = FlowResult(success=True, output="ok", duration_seconds=1.5)
        assert result.success is True
        assert result.output == "ok"
        assert result.duration_seconds == 1.5
        assert result.error is None

    def test_flow_result_with_error(self) -> None:
        result = FlowResult(success=False, output="", duration_seconds=0.0, error="boom")
        assert result.success is False
        assert result.error == "boom"


class TestNormalizedEvent:
    def test_normalized_event_defaults(self) -> None:
        event = NormalizedEvent(source="github", event_type="push", action="created")
        assert event.source == "github"
        assert event.repo_owner == ""
        assert event.repo_name == ""
        assert event.payload == {}

    def test_normalized_event_with_payload(self) -> None:
        event = NormalizedEvent(
            source="github",
            event_type="pull_request",
            action="opened",
            repo_owner="acme",
            repo_name="app",
            payload={"number": 42},
        )
        assert event.payload["number"] == 42
        assert event.repo_owner == "acme"


class TestFlowDefinition:
    def test_cannot_instantiate_abc(self) -> None:
        with pytest.raises(TypeError):
            FlowDefinition()  # type: ignore[abstract]

    def test_stub_flow_properties(self) -> None:
        flow = _StubFlow()
        assert flow.name == "stub-flow"
        assert flow.description == "A stub flow for tests"

    def test_stub_flow_matches(self) -> None:
        flow = _StubFlow()
        pr_event = NormalizedEvent(source="github", event_type="pull_request", action="opened")
        push_event = NormalizedEvent(source="github", event_type="push", action="created")
        assert flow.matches(pr_event) is True
        assert flow.matches(push_event) is False

    async def test_stub_flow_execute(self) -> None:
        flow = _StubFlow()
        event = NormalizedEvent(source="github", event_type="pull_request", action="opened")
        result = await flow.execute(event, {})
        assert result.success is True
        assert result.output == "done"
