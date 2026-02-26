"""Tests for the GitHub event adapter."""

from __future__ import annotations

from runners.server.adapters.github import NormalizedEvent, parse_github_event


class TestNormalizedEvent:
    def test_dataclass_fields(self) -> None:
        event = NormalizedEvent(
            source="github",
            event_type="pull_request",
            action="opened",
            repo="owner/repo",
            pr_number=42,
            sender="alice",
        )
        assert event.source == "github"
        assert event.event_type == "pull_request"
        assert event.action == "opened"
        assert event.repo == "owner/repo"
        assert event.pr_number == 42
        assert event.sender == "alice"
        assert event.comment_body is None
        assert event.raw_payload == {}

    def test_frozen(self) -> None:
        event = NormalizedEvent(source="github", event_type="ping", action="", repo="o/r")
        try:
            event.source = "other"  # type: ignore[misc]
            assert False, "Should not allow mutation"
        except AttributeError:
            pass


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
        assert event.repo == "owner/repo"
        assert event.pr_number == 7
        assert event.sender == "alice"
        assert event.comment_body is None
        assert event.raw_payload is payload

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
        assert event.comment_body == "LGTM"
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
        assert event.comment_body == "/review"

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
        assert event.comment_body == "hello"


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
        assert event.comment_body is None
