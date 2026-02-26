"""Tests for the GitHub event adapter."""

from __future__ import annotations

from neura.events.normalized import NormalizedEvent
from neura.server.adapters.github import parse_github_event


class TestNormalizedEvent:
    def test_pydantic_fields(self) -> None:
        event = NormalizedEvent(
            source="github",
            event_type="pull_request",
            action="opened",
            repo_owner="owner",
            repo_name="repo",
            pr_number=42,
            sender="alice",
        )
        assert event.source == "github"
        assert event.event_type == "pull_request"
        assert event.action == "opened"
        assert event.repo_owner == "owner"
        assert event.repo_name == "repo"
        assert event.pr_number == 42
        assert event.sender == "alice"
        assert event.payload == {}

    def test_defaults(self) -> None:
        event = NormalizedEvent(source="github", event_type="ping", action="")
        assert event.repo_owner == ""
        assert event.repo_name == ""
        assert event.pr_number is None
        assert event.sender == ""
        assert event.payload == {}
        assert event.id  # auto-generated
        assert event.timestamp is not None


class TestParsePullRequestEvent:
    def test_pull_request_opened(self) -> None:
        headers = {"x-github-event": "pull_request"}
        payload = {
            "action": "opened",
            "repository": {"full_name": "owner/repo"},
            "sender": {"login": "alice"},
            "pull_request": {"number": 7},
        }
        event = parse_github_event(headers, payload)
        assert event.source == "github"
        assert event.event_type == "pull_request"
        assert event.action == "opened"
        assert event.repo_owner == "owner"
        assert event.repo_name == "repo"
        assert event.pr_number == 7
        assert event.sender == "alice"
        # Raw payload is stored in event.payload
        assert event.payload["action"] == "opened"

    def test_pull_request_synchronize(self) -> None:
        headers = {"x-github-event": "pull_request"}
        payload = {
            "action": "synchronize",
            "repository": {"full_name": "org/lib"},
            "sender": {"login": "bot"},
            "pull_request": {"number": 99},
        }
        event = parse_github_event(headers, payload)
        assert event.action == "synchronize"
        assert event.pr_number == 99


class TestParsePRReviewCommentEvent:
    def test_review_comment_created(self) -> None:
        headers = {"x-github-event": "pull_request_review_comment"}
        payload = {
            "action": "created",
            "repository": {"full_name": "owner/repo"},
            "sender": {"login": "bob"},
            "pull_request": {"number": 5},
            "comment": {"body": "LGTM"},
        }
        event = parse_github_event(headers, payload)
        assert event.event_type == "pull_request_review_comment"
        assert event.action == "created"
        assert event.pr_number == 5
        assert event.payload.get("comment", {}).get("body") == "LGTM"
        assert event.sender == "bob"


class TestParseIssueCommentEvent:
    def test_issue_comment_on_pr(self) -> None:
        headers = {"x-github-event": "issue_comment"}
        payload = {
            "action": "created",
            "repository": {"full_name": "owner/repo"},
            "sender": {"login": "carol"},
            "issue": {"number": 3, "pull_request": {"url": "..."}},
            "comment": {"body": "/review"},
        }
        event = parse_github_event(headers, payload)
        assert event.event_type == "issue_comment"
        assert event.pr_number == 3
        assert event.payload.get("comment", {}).get("body") == "/review"

    def test_issue_comment_not_on_pr(self) -> None:
        headers = {"x-github-event": "issue_comment"}
        payload = {
            "action": "created",
            "repository": {"full_name": "owner/repo"},
            "sender": {"login": "carol"},
            "issue": {"number": 10},
            "comment": {"body": "hello"},
        }
        event = parse_github_event(headers, payload)
        assert event.pr_number is None
        assert event.payload.get("comment", {}).get("body") == "hello"


class TestParseUnknownEvent:
    def test_missing_event_header(self) -> None:
        event = parse_github_event({}, {"repository": {"full_name": "o/r"}})
        assert event.event_type == "unknown"
        assert event.action == ""

    def test_unknown_event_type(self) -> None:
        headers = {"x-github-event": "push"}
        payload = {
            "action": "",
            "repository": {"full_name": "owner/repo"},
            "sender": {"login": "dave"},
        }
        event = parse_github_event(headers, payload)
        assert event.event_type == "push"
        assert event.pr_number is None
