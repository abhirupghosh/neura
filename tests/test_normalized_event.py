"""Tests for the unified NormalizedEvent Pydantic model (NEURA-268)."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest
from pydantic import ValidationError

from neura.events.normalized import NormalizedEvent


class TestNormalizedEventConstruction:
    def test_required_fields_only(self) -> None:
        """Can construct with just required fields."""
        event = NormalizedEvent(source="github", event_type="pull_request", action="opened")
        assert event.source == "github"
        assert event.event_type == "pull_request"
        assert event.action == "opened"

    def test_all_fields(self) -> None:
        """Can construct with all fields provided."""
        ts = datetime(2026, 2, 26, 12, 0, 0, tzinfo=UTC)
        event = NormalizedEvent(
            id="abc123",
            source="github",
            event_type="pull_request",
            action="opened",
            repo_owner="acme",
            repo_name="myapp",
            pr_number=42,
            issue_id="ISSUE-1",
            sender="alice",
            payload={"key": "value"},
            timestamp=ts,
        )
        assert event.id == "abc123"
        assert event.source == "github"
        assert event.event_type == "pull_request"
        assert event.action == "opened"
        assert event.repo_owner == "acme"
        assert event.repo_name == "myapp"
        assert event.pr_number == 42
        assert event.issue_id == "ISSUE-1"
        assert event.sender == "alice"
        assert event.payload == {"key": "value"}
        assert event.timestamp == ts

    def test_id_auto_generated(self) -> None:
        """id is automatically generated when not provided."""
        event = NormalizedEvent(source="slack", event_type="app_mention", action="mention")
        assert event.id
        assert isinstance(event.id, str)
        assert len(event.id) > 0

    def test_id_unique_per_instance(self) -> None:
        """Each instance gets a unique id."""
        e1 = NormalizedEvent(source="slack", event_type="app_mention", action="mention")
        e2 = NormalizedEvent(source="slack", event_type="app_mention", action="mention")
        assert e1.id != e2.id

    def test_timestamp_auto_generated(self) -> None:
        """timestamp is automatically generated when not provided."""
        before = datetime.now(UTC)
        event = NormalizedEvent(source="github", event_type="push", action="created")
        after = datetime.now(UTC)
        assert event.timestamp is not None
        assert before <= event.timestamp <= after

    def test_optional_fields_default_to_empty(self) -> None:
        """Optional string fields default to empty string."""
        event = NormalizedEvent(source="github", event_type="push", action="created")
        assert event.repo_owner == ""
        assert event.repo_name == ""
        assert event.sender == ""

    def test_optional_fields_default_to_none(self) -> None:
        """Optional fields pr_number and issue_id default to None."""
        event = NormalizedEvent(source="github", event_type="push", action="created")
        assert event.pr_number is None
        assert event.issue_id is None

    def test_payload_defaults_to_empty_dict(self) -> None:
        """payload defaults to an empty dict."""
        event = NormalizedEvent(source="github", event_type="push", action="created")
        assert event.payload == {}


class TestNormalizedEventRequired:
    def test_source_required(self) -> None:
        """source is required — missing raises ValidationError."""
        with pytest.raises(ValidationError):
            NormalizedEvent(event_type="pull_request", action="opened")  # type: ignore[call-arg]

    def test_event_type_required(self) -> None:
        """event_type is required — missing raises ValidationError."""
        with pytest.raises(ValidationError):
            NormalizedEvent(source="github", action="opened")  # type: ignore[call-arg]

    def test_action_required(self) -> None:
        """action is required — missing raises ValidationError."""
        with pytest.raises(ValidationError):
            NormalizedEvent(source="github", event_type="pull_request")  # type: ignore[call-arg]


class TestNormalizedEventModelDump:
    def test_model_dump_returns_dict(self) -> None:
        """model_dump() produces a dictionary."""
        event = NormalizedEvent(
            source="github",
            event_type="pull_request",
            action="opened",
            repo_owner="owner",
            repo_name="repo",
            pr_number=7,
        )
        d = event.model_dump()
        assert isinstance(d, dict)

    def test_model_dump_contains_all_fields(self) -> None:
        """model_dump() includes all field names."""
        event = NormalizedEvent(source="github", event_type="pull_request", action="opened")
        d = event.model_dump()
        for key in (
            "id",
            "source",
            "event_type",
            "action",
            "repo_owner",
            "repo_name",
            "pr_number",
            "issue_id",
            "sender",
            "payload",
            "timestamp",
        ):
            assert key in d

    def test_model_dump_values(self) -> None:
        """model_dump() returns the correct field values."""
        event = NormalizedEvent(
            source="slack",
            event_type="app_mention",
            action="mention",
            sender="alice",
            payload={"text": "hello"},
        )
        d = event.model_dump()
        assert d["source"] == "slack"
        assert d["event_type"] == "app_mention"
        assert d["action"] == "mention"
        assert d["sender"] == "alice"
        assert d["payload"] == {"text": "hello"}

    def test_model_dump_json_mode(self) -> None:
        """model_dump(mode='json') produces JSON-serializable output."""
        event = NormalizedEvent(source="github", event_type="push", action="created")
        d = event.model_dump(mode="json")
        # timestamp should be a string in JSON mode
        assert isinstance(d["timestamp"], str)

    def test_model_dump_roundtrip(self) -> None:
        """A dumped dict can reconstruct the model."""
        original = NormalizedEvent(
            source="github",
            event_type="pull_request",
            action="opened",
            repo_owner="owner",
            repo_name="repo",
            pr_number=42,
        )
        d = original.model_dump()
        reconstructed = NormalizedEvent(**d)
        assert reconstructed.source == original.source
        assert reconstructed.event_type == original.event_type
        assert reconstructed.action == original.action
        assert reconstructed.repo_owner == original.repo_owner
        assert reconstructed.pr_number == original.pr_number


class TestNormalizedEventSources:
    def test_github_source(self) -> None:
        event = NormalizedEvent(source="github", event_type="pull_request", action="opened")
        assert event.source == "github"

    def test_slack_source(self) -> None:
        event = NormalizedEvent(source="slack", event_type="app_mention", action="mention")
        assert event.source == "slack"

    def test_linear_source(self) -> None:
        event = NormalizedEvent(source="linear", event_type="issue", action="created")
        assert event.source == "linear"
