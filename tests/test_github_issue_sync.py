"""Tests for GitHub Issues sync mappers and PR filtering."""

from __future__ import annotations

from typing import Any

import pytest

from neura.github.issue_sync import (
    GitHubIssueSync,
    IssueSyncStats,
    is_pull_request_payload,
    map_issue_fields,
)


def test_is_pull_request_payload() -> None:
    assert is_pull_request_payload({"number": 1, "pull_request": {"url": "x"}}) is True
    assert is_pull_request_payload({"number": 1}) is False
    assert is_pull_request_payload({"number": 1, "pull_request": None}) is False


def test_map_issue_fields_basic() -> None:
    fields = map_issue_fields(
        {
            "id": 99,
            "node_id": "I_x",
            "number": 42,
            "title": "Fix cache",
            "body": "details",
            "state": "open",
            "state_reason": None,
            "locked": False,
            "user": {"login": "alice", "avatar_url": "http://a"},
            "assignees": [{"login": "bob", "avatar_url": "http://b"}],
            "labels": [{"name": "bug", "color": "f00"}],
            "milestone": {"title": "M1", "number": 1, "state": "open"},
            "comments": 3,
            "html_url": "https://github.com/o/r/issues/42",
            "created_at": "2026-08-01T00:00:00Z",
            "updated_at": "2026-08-02T00:00:00Z",
            "closed_at": None,
        }
    )
    assert fields["github_id"] == 99
    assert fields["title"] == "Fix cache"
    assert fields["state"] == "open"
    assert fields["author_login"] == "alice"
    assert fields["comments_count"] == 3
    assert "bug" in (fields["labels_json"] or "")
    assert fields["created_at_remote"] is not None


class _FakeIssueRepo:
    def __init__(self) -> None:
        self.rows: list[dict[str, Any]] = []

    async def upsert(
        self,
        *,
        project_id: str | None,
        repo_full_name: str,
        issue_number: int,
        **fields: Any,
    ) -> dict[str, Any]:
        row = {
            "id": f"iss-{issue_number}",
            "project_id": project_id,
            "repo_full_name": repo_full_name,
            "issue_number": issue_number,
            **fields,
        }
        self.rows.append(row)
        return row

    async def recount(self, issue_id: str) -> None:
        return None


class _FakeIntRepo:
    pass


class _FakeClient:
    def __init__(self, pages: list[list[dict[str, Any]]]) -> None:
        self._pages = pages

    async def list_all_issues(self, owner: str, repo: str, state: str = "all"):
        for page in self._pages:
            yield page


@pytest.mark.asyncio
async def test_sync_repo_skips_pull_requests() -> None:
    client = _FakeClient(
        [
            [
                {
                    "number": 1,
                    "title": "real issue",
                    "state": "open",
                    "user": {"login": "a"},
                    "html_url": "https://github.com/o/r/issues/1",
                },
                {
                    "number": 2,
                    "title": "a pr",
                    "state": "open",
                    "pull_request": {"url": "https://api.github.com/repos/o/r/pulls/2"},
                    "user": {"login": "a"},
                    "html_url": "https://github.com/o/r/pull/2",
                },
            ]
        ]
    )
    issue_repo = _FakeIssueRepo()
    sync = GitHubIssueSync(
        client=client,  # type: ignore[arg-type]
        issue_repo=issue_repo,  # type: ignore[arg-type]
        project_integration_repo=_FakeIntRepo(),  # type: ignore[arg-type]
    )
    stats = await sync.sync_repo("proj-1", "o/r")
    assert isinstance(stats, IssueSyncStats)
    assert stats.issues == 1
    assert issue_repo.rows[0]["issue_number"] == 1
    assert issue_repo.rows[0]["title"] == "real issue"
