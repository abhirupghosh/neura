"""Tests for the Linear webhook adapter (NEURA-306)."""

from __future__ import annotations

from neura.server.adapters.linear import parse_linear_webhook


class TestParseLinearWebhookIssue:
    """Tests for Linear Issue webhooks."""

    def test_issue_create(self) -> None:
        payload = {
            "action": "create",
            "type": "Issue",
            "organizationId": "org-123",
            "data": {
                "id": "issue-1",
                "title": "Fix login bug",
                "description": "Users cannot log in",
                "state": {"name": "Todo"},
                "assignee": {"name": "Alice"},
                "priority": 2,
                "team": {"id": "team-1", "key": "ENG"},
                "labels": [{"name": "bug"}],
                "url": "https://linear.app/issue/ENG-42",
                "creatorId": "user-1",
            },
        }
        event = parse_linear_webhook(payload)
        assert event.source == "linear"
        assert event.event_type == "issue"
        assert event.action == "create"
        assert event.repo_owner == "org-123"
        assert event.repo_name == "ENG"
        assert event.payload["id"] == "issue-1"
        assert event.payload["title"] == "Fix login bug"
        assert event.payload["priority"] == 2
        assert event.payload["team_key"] == "ENG"
        assert event.payload["url"] == "https://linear.app/issue/ENG-42"

    def test_issue_update(self) -> None:
        payload = {
            "action": "update",
            "type": "Issue",
            "organizationId": "org-123",
            "data": {
                "id": "issue-2",
                "title": "Update docs",
                "description": "",
                "state": {"name": "In Progress"},
                "assignee": {},
                "priority": 1,
                "team": {"id": "team-1", "key": "ENG"},
                "labels": [],
                "url": "https://linear.app/issue/ENG-99",
                "creatorId": "user-2",
            },
        }
        event = parse_linear_webhook(payload)
        assert event.event_type == "issue"
        assert event.action == "update"
        assert event.payload["state"] == {"name": "In Progress"}

    def test_issue_remove(self) -> None:
        payload = {
            "action": "remove",
            "type": "Issue",
            "organizationId": "org-456",
            "data": {
                "id": "issue-3",
                "title": "Old issue",
                "team": {"id": "team-2", "key": "OPS"},
            },
        }
        event = parse_linear_webhook(payload)
        assert event.event_type == "issue"
        assert event.action == "remove"
        assert event.repo_name == "OPS"


class TestParseLinearWebhookComment:
    """Tests for Linear Comment webhooks."""

    def test_comment_create(self) -> None:
        payload = {
            "action": "create",
            "type": "Comment",
            "organizationId": "org-123",
            "data": {
                "id": "comment-1",
                "title": "",
                "description": "Looks good to me",
                "team": {"id": "team-1", "key": "ENG"},
            },
        }
        event = parse_linear_webhook(payload)
        assert event.event_type == "comment"
        assert event.action == "create"
        assert event.payload["description"] == "Looks good to me"


class TestParseLinearWebhookProject:
    """Tests for Linear Project webhooks."""

    def test_project_update(self) -> None:
        payload = {
            "action": "update",
            "type": "Project",
            "organizationId": "org-789",
            "data": {
                "id": "proj-1",
                "title": "Q1 Launch",
                "team": {"id": "team-3", "key": "PM"},
            },
        }
        event = parse_linear_webhook(payload)
        assert event.event_type == "project"
        assert event.action == "update"
        assert event.payload["title"] == "Q1 Launch"


class TestParseLinearWebhookEdgeCases:
    """Edge-case and minimal payloads."""

    def test_empty_data(self) -> None:
        payload = {"action": "create", "type": "Issue"}
        event = parse_linear_webhook(payload)
        assert event.source == "linear"
        assert event.event_type == "issue"
        assert event.action == "create"
        assert event.repo_owner == ""
        assert event.repo_name == ""
        assert event.payload["id"] == ""

    def test_unknown_type(self) -> None:
        payload = {"action": "create", "type": "Webhook", "data": {}}
        event = parse_linear_webhook(payload)
        assert event.event_type == "webhook"

    def test_missing_action(self) -> None:
        payload = {"type": "Issue", "data": {}}
        event = parse_linear_webhook(payload)
        assert event.action == ""

    def test_raw_payload_in_data(self) -> None:
        payload = {
            "action": "create",
            "type": "Issue",
            "data": {"id": "i-1", "team": {}},
        }
        event = parse_linear_webhook(payload)
        assert event.payload["raw"] is payload
