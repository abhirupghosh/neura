"""Tests for plain GitHub Issues handling in GitHubWebhookProcessor."""

from __future__ import annotations

from typing import Any

import pytest

from neura.github.webhook_processor import GitHubWebhookProcessor


class _FakePRRepo:
    def __init__(self) -> None:
        self.rows: dict[tuple[Any, str, int], dict[str, Any]] = {}
        self.recounted: list[str] = []
        self._next_id = 0

    async def upsert(
        self,
        *,
        project_id: str | None,
        repo_full_name: str,
        pr_number: int,
        **fields: Any,
    ) -> dict[str, Any]:
        key = (project_id, repo_full_name, pr_number)
        if key not in self.rows:
            self._next_id += 1
            self.rows[key] = {
                "id": f"pr-{self._next_id}",
                "project_id": project_id,
                "repo_full_name": repo_full_name,
                "pr_number": pr_number,
            }
        self.rows[key].update(fields)
        return dict(self.rows[key])

    async def recount(self, pr_id: str) -> None:
        self.recounted.append(pr_id)


class _FakePRCommentRepo:
    def __init__(self) -> None:
        self.upserts: list[dict[str, Any]] = []
        self.deletes: list[tuple[int, str]] = []

    async def upsert(
        self,
        *,
        github_comment_id: int,
        kind: str,
        pr_id: str,
        **fields: Any,
    ) -> dict[str, Any]:
        row = {
            "github_comment_id": github_comment_id,
            "kind": kind,
            "pr_id": pr_id,
            **fields,
        }
        self.upserts.append(row)
        return row

    async def delete(self, github_comment_id: int, kind: str) -> None:
        self.deletes.append((github_comment_id, kind))


class _FakeIssueRepo:
    def __init__(self) -> None:
        self.rows: dict[tuple[Any, str, int], dict[str, Any]] = {}
        self.deleted: list[tuple[Any, str, int]] = []
        self.recounted: list[str] = []
        self._next_id = 0

    async def upsert(
        self,
        *,
        project_id: str | None,
        repo_full_name: str,
        issue_number: int,
        **fields: Any,
    ) -> dict[str, Any]:
        key = (project_id, repo_full_name, issue_number)
        if key not in self.rows:
            self._next_id += 1
            self.rows[key] = {
                "id": f"iss-{self._next_id}",
                "project_id": project_id,
                "repo_full_name": repo_full_name,
                "issue_number": issue_number,
            }
        self.rows[key].update(fields)
        return dict(self.rows[key])

    async def delete(
        self,
        project_id: str | None,
        repo_full_name: str,
        issue_number: int,
    ) -> None:
        self.deleted.append((project_id, repo_full_name, issue_number))
        self.rows.pop((project_id, repo_full_name, issue_number), None)

    async def recount(self, issue_id: str) -> None:
        self.recounted.append(issue_id)


class _FakeIssueCommentRepo:
    def __init__(self) -> None:
        self.upserts: list[dict[str, Any]] = []
        self.deletes: list[int] = []

    async def upsert(
        self,
        *,
        github_comment_id: int,
        issue_id: str,
        **fields: Any,
    ) -> dict[str, Any]:
        row = {
            "github_comment_id": github_comment_id,
            "issue_id": issue_id,
            **fields,
        }
        self.upserts.append(row)
        return row

    async def delete(self, github_comment_id: int) -> None:
        self.deletes.append(github_comment_id)


class _FakeIntRepo:
    def __init__(self, mapping: dict[str, list[str]]) -> None:
        self._mapping = mapping

    async def _execute(self, query: str, args: tuple) -> list[dict[str, Any]]:
        _, repo_full_name = args
        return [{"project_id": pid} for pid in self._mapping.get(repo_full_name, [])]


def _make_processor(
    mapping: dict[str, list[str]] | None = None,
) -> tuple[GitHubWebhookProcessor, _FakeIssueRepo, _FakeIssueCommentRepo, _FakePRRepo]:
    pr_repo = _FakePRRepo()
    pr_comments = _FakePRCommentRepo()
    issue_repo = _FakeIssueRepo()
    issue_comments = _FakeIssueCommentRepo()
    int_repo = _FakeIntRepo(mapping or {"o/r": ["proj-1"]})
    processor = GitHubWebhookProcessor(
        pr_repo=pr_repo,  # type: ignore[arg-type]
        comment_repo=pr_comments,  # type: ignore[arg-type]
        project_integration_repo=int_repo,  # type: ignore[arg-type]
        issue_repo=issue_repo,  # type: ignore[arg-type]
        issue_comment_repo=issue_comments,  # type: ignore[arg-type]
    )
    return processor, issue_repo, issue_comments, pr_repo


@pytest.mark.asyncio
async def test_issues_opened_upserts_cache() -> None:
    processor, issue_repo, _, pr_repo = _make_processor()
    await processor.process(
        "issues",
        {
            "action": "opened",
            "issue": {
                "id": 10,
                "number": 7,
                "title": "New work",
                "state": "open",
                "user": {"login": "dev"},
                "html_url": "https://github.com/o/r/issues/7",
            },
            "repository": {"full_name": "o/r"},
        },
    )
    assert ("proj-1", "o/r", 7) in issue_repo.rows
    assert issue_repo.rows[("proj-1", "o/r", 7)]["title"] == "New work"
    assert pr_repo.rows == {}


@pytest.mark.asyncio
async def test_issues_deleted_removes_row() -> None:
    processor, issue_repo, _, _ = _make_processor()
    await processor.process(
        "issues",
        {
            "action": "opened",
            "issue": {"number": 3, "title": "t", "state": "open", "user": {}},
            "repository": {"full_name": "o/r"},
        },
    )
    await processor.process(
        "issues",
        {
            "action": "deleted",
            "issue": {"number": 3, "title": "t", "state": "open", "user": {}},
            "repository": {"full_name": "o/r"},
        },
    )
    assert ("proj-1", "o/r", 3) in issue_repo.deleted
    assert ("proj-1", "o/r", 3) not in issue_repo.rows


@pytest.mark.asyncio
async def test_plain_issue_comment_goes_to_issue_cache() -> None:
    processor, issue_repo, issue_comments, pr_repo = _make_processor()
    await processor.process(
        "issue_comment",
        {
            "action": "created",
            "issue": {
                "number": 9,
                "title": "plain",
                "state": "open",
                "user": {"login": "a"},
            },
            "comment": {
                "id": 1001,
                "body": "hello",
                "user": {"login": "b"},
                "html_url": "https://github.com/o/r/issues/9#issuecomment-1001",
            },
            "repository": {"full_name": "o/r"},
        },
    )
    assert ("proj-1", "o/r", 9) in issue_repo.rows
    assert issue_comments.upserts[0]["github_comment_id"] == 1001
    assert pr_repo.rows == {}


@pytest.mark.asyncio
async def test_pr_issue_comment_still_uses_pr_cache() -> None:
    processor, issue_repo, issue_comments, pr_repo = _make_processor()
    await processor.process(
        "issue_comment",
        {
            "action": "created",
            "issue": {
                "number": 5,
                "title": "PR title",
                "state": "open",
                "user": {"login": "a"},
                "pull_request": {"url": "https://api.github.com/repos/o/r/pulls/5"},
            },
            "comment": {
                "id": 2002,
                "body": "on pr",
                "user": {"login": "b"},
                "html_url": "https://github.com/o/r/pull/5#issuecomment-2002",
            },
            "repository": {"full_name": "o/r"},
        },
    )
    assert ("proj-1", "o/r", 5) in pr_repo.rows
    assert issue_repo.rows == {}
    assert issue_comments.upserts == []
