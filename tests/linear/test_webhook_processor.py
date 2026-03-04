"""Tests for Linear webhook processor."""

from __future__ import annotations

from unittest.mock import AsyncMock

import pytest

from neura.linear.webhook_processor import LinearWebhookProcessor


@pytest.fixture
def issue_repo() -> AsyncMock:
    return AsyncMock()


@pytest.fixture
def processor(issue_repo: AsyncMock) -> LinearWebhookProcessor:
    return LinearWebhookProcessor(issue_repo=issue_repo)


class TestIssueCreate:
    async def test_creates_issue_in_cache(
        self, processor: LinearWebhookProcessor, issue_repo: AsyncMock
    ) -> None:
        payload = {
            "type": "Issue",
            "action": "create",
            "data": {
                "id": "i1",
                "identifier": "ENG-42",
                "title": "New issue",
                "priority": 2,
                "state": {"id": "s1", "name": "Todo"},
                "team": {"id": "t1"},
                "project": {"id": "p1"},
                "url": "https://linear.app/team/ENG-42",
            },
        }
        await processor.process(payload)
        issue_repo.upsert.assert_called_once()
        call_kwargs = issue_repo.upsert.call_args
        assert call_kwargs.kwargs["issue_id"] == "i1"
        assert call_kwargs.kwargs["title"] == "New issue"


class TestIssueUpdate:
    async def test_updates_issue_in_cache(
        self, processor: LinearWebhookProcessor, issue_repo: AsyncMock
    ) -> None:
        payload = {
            "type": "Issue",
            "action": "update",
            "data": {
                "id": "i1",
                "identifier": "ENG-42",
                "title": "Updated title",
                "priority": 1,
                "state": {"id": "s2"},
                "team": {"id": "t1"},
                "project": {"id": "p1"},
                "url": "https://linear.app/team/ENG-42",
            },
        }
        await processor.process(payload)
        issue_repo.upsert.assert_called_once()
        call_kwargs = issue_repo.upsert.call_args
        assert call_kwargs.kwargs["title"] == "Updated title"
        assert call_kwargs.kwargs["state_id"] == "s2"


class TestIssueRemove:
    async def test_deletes_issue_from_cache(
        self, processor: LinearWebhookProcessor, issue_repo: AsyncMock
    ) -> None:
        payload = {
            "type": "Issue",
            "action": "remove",
            "data": {"id": "i1"},
        }
        await processor.process(payload)
        issue_repo.delete.assert_called_once_with("i1")


class TestUnhandledEvents:
    async def test_unknown_type_no_error(
        self, processor: LinearWebhookProcessor, issue_repo: AsyncMock
    ) -> None:
        payload = {"type": "Comment", "action": "create", "data": {"id": "c1"}}
        await processor.process(payload)  # Should not raise
        issue_repo.upsert.assert_not_called()

    async def test_missing_id_no_error(
        self, processor: LinearWebhookProcessor, issue_repo: AsyncMock
    ) -> None:
        payload = {"type": "Issue", "action": "create", "data": {}}
        await processor.process(payload)
        issue_repo.upsert.assert_not_called()


class TestIssueLabel:
    async def test_label_change_updates_cache(
        self, processor: LinearWebhookProcessor, issue_repo: AsyncMock
    ) -> None:
        payload = {
            "type": "IssueLabel",
            "action": "update",
            "data": {
                "issueId": "i1",
                "labels": [{"id": "l1", "name": "Bug", "color": "#ff0000"}],
            },
        }
        await processor.process(payload)
        issue_repo.upsert.assert_called_once()
        call_kwargs = issue_repo.upsert.call_args
        assert call_kwargs.kwargs["issue_id"] == "i1"
        assert "Bug" in call_kwargs.kwargs["labels_json"]
