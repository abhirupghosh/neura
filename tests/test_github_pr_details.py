"""Tests for PR details, commits, thread resolution and rate limits (Project 033, 1b).

HTTP is respx-mocked with payloads trimmed from real GitHub responses
(``GET /pulls/{n}``, ``GET /pulls/{n}/commits``, GraphQL ``reviewThreads``);
repositories are in-memory fakes keyed like the real tables so idempotency
is observable.
"""

from __future__ import annotations

import asyncio
import json
from datetime import UTC, datetime
from typing import Any

import httpx
import pytest
import respx

from neura.github import client as client_mod
from neura.github.client import GitHubAPIError, GitHubClient, GitHubRateLimitError
from neura.github.pr_details import PRDetailsSync, details_stale, map_commit_fields
from neura.github.sync import GitHubRepoSync, _map_pr_fields, is_rate_limit_error
from neura.github.webhook_processor import GitHubWebhookProcessor

API = "https://api.github.com"
HEAD_SHA = "6dcb09b5b57875f334f61aebed695e2e4193db5e"
MERGE_SHA = "e5bd3914e2e596debea16f433f57875b5b90bcd6"


# ----------------------------------------------------------------------
# Real-shape payloads
# ----------------------------------------------------------------------


def _pr_detail(
    number: int = 7,
    *,
    merged: bool = True,
    commits: int | None = 2,
    additions: int = 120,
) -> dict[str, Any]:
    """Trimmed ``GET /repos/{o}/{r}/pulls/{n}`` response."""
    payload: dict[str, Any] = {
        "url": f"{API}/repos/o/r/pulls/{number}",
        "html_url": f"https://github.com/o/r/pull/{number}",
        "number": number,
        "state": "closed" if merged else "open",
        "title": "feat: add thing",
        "body": "Body",
        "user": {"login": "octocat", "avatar_url": "https://a/1", "type": "User"},
        "labels": [{"name": "bug", "color": "f29513"}],
        "created_at": "2026-06-01T10:00:00Z",
        "updated_at": "2026-06-02T10:00:00Z",
        "closed_at": "2026-06-02T09:00:00Z" if merged else None,
        "merged_at": "2026-06-02T09:00:00Z" if merged else None,
        "merge_commit_sha": MERGE_SHA,
        "draft": False,
        "head": {"label": "o:feat", "ref": "feat/thing", "sha": HEAD_SHA},
        "base": {"label": "o:main", "ref": "main", "sha": "b" * 40},
        "merged": merged,
        "comments": 1,
        "review_comments": 2,
        "additions": additions,
        "deletions": 30,
        "changed_files": 5,
    }
    if commits is not None:
        payload["commits"] = commits
    return payload


def _commit(sha: str, *, login: str | None = "octocat", parents: int = 1) -> dict[str, Any]:
    """Trimmed ``GET /pulls/{n}/commits`` item."""
    return {
        "sha": sha,
        "node_id": "C_x",
        "commit": {
            "author": {
                "name": "Mona",
                "email": "mona@example.com",
                "date": "2026-06-01T11:00:00Z",
            },
            "committer": {
                "name": "GitHub",
                "email": "noreply@github.com",
                "date": "2026-06-01T11:05:00Z",
            },
            "message": f"fix: handle edge case {sha[:4]}\n\nLonger body.",
            "tree": {"sha": "t" * 40},
        },
        "author": {"login": login, "type": "User"} if login else None,
        "committer": {"login": "web-flow"},
        "parents": [{"sha": f"{i}" * 40} for i in range(parents)],
    }


def _shas(n: int, prefix: str) -> list[str]:
    """``n`` distinct 40-char SHAs; ``prefix`` (one hex char) keeps pages disjoint."""
    return [f"{prefix}{i:039x}" for i in range(n)]


# ----------------------------------------------------------------------
# Fakes
# ----------------------------------------------------------------------


class _FakePRRepo:
    def __init__(self, commit_repo: _FakeCommitRepo | None = None) -> None:
        self.updates: list[dict[str, Any]] = []
        self.rows: dict[tuple[str | None, str, int], dict[str, Any]] = {}
        self.commit_repo = commit_repo
        self.rejected = 0

    async def apply_details(
        self,
        *,
        repo_full_name: str,
        pr_number: int,
        fields: dict[str, Any],
        commits: list[dict[str, Any]],
        prune: bool,
    ) -> int | None:
        """Mirror of the real guard: reject a snapshot older than any stored copy."""
        incoming = fields.get("updated_at_remote")
        for (_, repo, number), row in self.rows.items():
            if repo != repo_full_name or number != pr_number:
                continue
            current = row.get("updated_at_remote")
            if current is not None and (incoming is None or current > incoming):
                self.rejected += 1
                return None
        written = len(commits)
        if self.commit_repo is not None:
            written = await self.commit_repo.replace_for_pr(
                repo_full_name=repo_full_name, pr_number=pr_number, commits=commits, prune=prune
            )
        await self.update_by_number(repo_full_name=repo_full_name, pr_number=pr_number, **fields)
        return written

    async def update_by_number(self, *, repo_full_name: str, pr_number: int, **fields: Any) -> None:
        self.updates.append({"repo_full_name": repo_full_name, "pr_number": pr_number, **fields})
        for (_, repo, number), row in self.rows.items():
            if repo == repo_full_name and number == pr_number:
                row.update(fields)

    async def upsert(
        self, *, project_id: str | None, repo_full_name: str, pr_number: int, **fields: Any
    ) -> dict[str, Any]:
        key = (project_id, repo_full_name, pr_number)
        row = self.rows.setdefault(
            key,
            {
                "id": f"pr-{len(self.rows) + 1}",
                "project_id": project_id,
                "repo_full_name": repo_full_name,
                "pr_number": pr_number,
            },
        )
        row.update(fields)
        return dict(row)

    async def recount(self, pr_id: str) -> None:
        return None


class _FakeCommitRepo:
    """Keyed by (repo, pr, sha) like the unique constraint."""

    def __init__(self) -> None:
        self.rows: dict[tuple[str, int, str], dict[str, Any]] = {}
        self.calls: list[dict[str, Any]] = []

    async def replace_for_pr(
        self,
        *,
        repo_full_name: str,
        pr_number: int,
        commits: list[dict[str, Any]],
        prune: bool,
    ) -> int:
        self.calls.append({"count": len(commits), "prune": prune})
        for c in commits:
            self.rows[(repo_full_name, pr_number, c["sha"])] = c
        if prune:
            keep = {c["sha"] for c in commits}
            for key in [k for k in self.rows if k[:2] == (repo_full_name, pr_number)]:
                if key[2] not in keep:
                    del self.rows[key]
        return len(commits)


def _fakes() -> tuple[_FakePRRepo, _FakeCommitRepo]:
    commit_repo = _FakeCommitRepo()
    return _FakePRRepo(commit_repo), commit_repo


class _FakeCommentRepo:
    def __init__(self) -> None:
        self.thread_patches: list[dict[str, Any]] = []
        self.reply_patches: list[dict[str, Any]] = []
        self.rows: list[dict[str, Any]] = []

    async def update_thread_state(self, *, github_comment_id: int, kind: str, **f: Any) -> None:
        self.thread_patches.append({"github_comment_id": github_comment_id, "kind": kind, **f})

    async def update_thread_replies(self, *, root_comment_id: int, **f: Any) -> None:
        self.reply_patches.append({"root_comment_id": root_comment_id, **f})

    async def upsert(self, *, github_comment_id: int, kind: str, pr_id: str, **f: Any) -> dict:
        row = {"github_comment_id": github_comment_id, "kind": kind, "pr_id": pr_id, **f}
        self.rows.append(row)
        return row


@pytest.fixture
def gh() -> GitHubClient:
    return GitHubClient(token="t", base_url=API)


@pytest.fixture
def no_sleep(monkeypatch: pytest.MonkeyPatch) -> list[float]:
    slept: list[float] = []

    async def _sleep(seconds: float) -> None:
        slept.append(seconds)

    monkeypatch.setattr(asyncio, "sleep", _sleep)
    return slept


def _commits_page(shas: list[str], next_page: int | None) -> httpx.Response:
    headers = {}
    if next_page is not None:
        headers["link"] = (
            f'<{API}/repositories/1/pulls/7/commits?per_page=100&page={next_page}>; rel="next"'
        )
    return httpx.Response(200, json=[_commit(s) for s in shas], headers=headers)


# ----------------------------------------------------------------------
# Field mapping
# ----------------------------------------------------------------------


class TestMapPRFields:
    def test_detail_shape_fills_size_and_shas(self) -> None:
        fields = _map_pr_fields(_pr_detail())
        assert fields["additions"] == 120
        assert fields["deletions"] == 30
        assert fields["changed_files"] == 5
        assert fields["head_sha"] == HEAD_SHA
        assert fields["merge_commit_sha"] == MERGE_SHA

    def test_list_shape_leaves_size_out_rather_than_zeroing_it(self) -> None:
        pr = _pr_detail()
        for key in ("additions", "deletions", "changed_files", "commits"):
            pr.pop(key)
        fields = _map_pr_fields(pr)
        assert "additions" not in fields
        assert "deletions" not in fields
        assert "changed_files" not in fields
        # SHAs are on the list shape too.
        assert fields["head_sha"] == HEAD_SHA

    def test_open_pr_test_merge_commit_is_not_stored(self) -> None:
        fields = _map_pr_fields(_pr_detail(merged=False))
        assert "merge_commit_sha" not in fields
        assert fields["head_sha"] == HEAD_SHA

    def test_issue_stub_has_no_sha_keys(self) -> None:
        fields = _map_pr_fields({"number": 1, "title": "x", "state": "open"})
        assert "head_sha" not in fields
        assert "merge_commit_sha" not in fields


class TestMapCommitFields:
    def test_real_commit_shape(self) -> None:
        row = map_commit_fields(_commit("a" * 40))
        assert row == {
            "sha": "a" * 40,
            "author_login": "octocat",
            "author_email": "mona@example.com",
            "authored_at": datetime(2026, 6, 1, 11, 0, tzinfo=UTC),
            "committed_at": datetime(2026, 6, 1, 11, 5, tzinfo=UTC),
            "message_headline": "fix: handle edge case aaaa",
            "parent_count": 1,
            "is_merge": False,
        }

    def test_unlinked_author_and_merge_commit(self) -> None:
        row = map_commit_fields(_commit("b" * 40, login=None, parents=2))
        assert row["author_login"] is None
        assert row["author_email"] == "mona@example.com"
        assert row["is_merge"] is True
        assert row["parent_count"] == 2


class TestDetailsStale:
    def test_null_marker_is_stale(self) -> None:
        assert details_stale({"updated_at_remote": datetime(2026, 1, 1, tzinfo=UTC)})

    def test_marker_newer_than_update_is_fresh(self) -> None:
        row = {
            "updated_at_remote": datetime(2026, 1, 1, tzinfo=UTC),
            "details_synced_at": datetime(2026, 1, 2, tzinfo=UTC),
        }
        assert details_stale(row) is False

    def test_update_after_marker_is_stale(self) -> None:
        row = {
            "updated_at_remote": "2026-01-03T00:00:00Z",
            "details_synced_at": datetime(2026, 1, 2, tzinfo=UTC),
        }
        assert details_stale(row) is True


# ----------------------------------------------------------------------
# PRDetailsSync
# ----------------------------------------------------------------------


class TestPRDetailsSync:
    @respx.mock
    async def test_fills_details_and_paginated_commits(self, gh: GitHubClient) -> None:
        first, second = _shas(100, "a"), _shas(30, "b")
        respx.get(f"{API}/repos/o/r/pulls/7").mock(
            return_value=httpx.Response(200, json=_pr_detail(commits=130))
        )
        respx.get(f"{API}/repos/o/r/pulls/7/commits").mock(
            return_value=_commits_page(first, next_page=2)
        )
        respx.get(f"{API}/repositories/1/pulls/7/commits").mock(
            return_value=_commits_page(second, next_page=None)
        )
        pr_repo, commit_repo = _fakes()
        sync = PRDetailsSync(client=gh, pr_repo=pr_repo, commit_repo=commit_repo)
        started = datetime(2026, 9, 25, tzinfo=UTC)

        outcome = await sync.sync_pr(owner="o", repo="r", pr_number=7, fetched_at=started)

        assert outcome.commits == 130
        assert outcome.commit_count == 130
        assert outcome.commits_truncated is False
        assert len(commit_repo.rows) == 130
        assert commit_repo.calls == [{"count": 130, "prune": True}]
        (update,) = pr_repo.updates
        assert update["repo_full_name"] == "o/r"
        assert update["pr_number"] == 7
        assert update["additions"] == 120
        assert update["changed_files"] == 5
        assert update["head_sha"] == HEAD_SHA
        assert update["merge_commit_sha"] == MERGE_SHA
        assert update["commit_count"] == 130
        assert update["commits_truncated"] is False
        assert update["details_synced_at"] == started

    @respx.mock
    async def test_250_commit_cap_sets_truncated_and_does_not_prune(self, gh: GitHubClient) -> None:
        """GitHub stops at 250 commits; the PR's own total says there were 300."""
        respx.get(f"{API}/repos/o/r/pulls/7").mock(
            return_value=httpx.Response(200, json=_pr_detail(commits=300))
        )
        pages = [_shas(100, "a"), _shas(100, "b"), _shas(50, "c")]
        respx.get(f"{API}/repos/o/r/pulls/7/commits").mock(
            return_value=_commits_page(pages[0], next_page=2)
        )
        respx.get(f"{API}/repositories/1/pulls/7/commits").mock(
            side_effect=[_commits_page(pages[1], next_page=3), _commits_page(pages[2], None)]
        )
        pr_repo, commit_repo = _fakes()
        sync = PRDetailsSync(client=gh, pr_repo=pr_repo, commit_repo=commit_repo)

        outcome = await sync.sync_pr(owner="o", repo="r", pr_number=7)

        assert outcome.commits == 250
        assert outcome.commits_truncated is True
        assert commit_repo.calls == [{"count": 250, "prune": False}]
        assert pr_repo.updates[0]["commits_truncated"] is True
        assert pr_repo.updates[0]["commit_count"] == 300

    @respx.mock
    async def test_rerun_is_idempotent_and_prunes_force_pushed_commits(
        self, gh: GitHubClient
    ) -> None:
        respx.get(f"{API}/repos/o/r/pulls/7").mock(
            side_effect=[
                httpx.Response(200, json=_pr_detail(commits=2)),
                httpx.Response(200, json=_pr_detail(commits=2)),
                httpx.Response(200, json=_pr_detail(commits=1)),
            ]
        )
        respx.get(f"{API}/repos/o/r/pulls/7/commits").mock(
            side_effect=[
                _commits_page(["a" * 40, "b" * 40], None),
                _commits_page(["a" * 40, "b" * 40], None),
                _commits_page(["c" * 40], None),
            ]
        )
        pr_repo, commit_repo = _fakes()
        sync = PRDetailsSync(client=gh, pr_repo=pr_repo, commit_repo=commit_repo)

        await sync.sync_pr(owner="o", repo="r", pr_number=7)
        await sync.sync_pr(owner="o", repo="r", pr_number=7)
        assert sorted(k[2] for k in commit_repo.rows) == ["a" * 40, "b" * 40]

        # Force-push: the PR now carries a single different commit.
        await sync.sync_pr(owner="o", repo="r", pr_number=7)
        assert [k[2] for k in commit_repo.rows] == ["c" * 40]

    @respx.mock
    async def test_webhook_payload_skips_the_detail_get(self, gh: GitHubClient) -> None:
        detail_route = respx.get(f"{API}/repos/o/r/pulls/7")
        respx.get(f"{API}/repos/o/r/pulls/7/commits").mock(
            return_value=_commits_page(["a" * 40, "b" * 40], None)
        )
        pr_repo, commit_repo = _fakes()
        sync = PRDetailsSync(client=gh, pr_repo=pr_repo, commit_repo=commit_repo)

        await sync.sync_pr(owner="o", repo="r", pr_number=7, pr_payload=_pr_detail())

        assert detail_route.call_count == 0
        assert pr_repo.updates[0]["commit_count"] == 2


# ----------------------------------------------------------------------
# GraphQL thread resolution
# ----------------------------------------------------------------------


def _threads_payload() -> dict[str, Any]:
    """Trimmed GraphQL ``reviewThreads`` response (root comment per thread)."""
    return {
        "data": {
            "repository": {
                "pullRequest": {
                    "comments": {
                        "nodes": [
                            {"databaseId": 900, "isMinimized": True, "minimizedReason": "outdated"}
                        ]
                    },
                    "reviewThreads": {
                        "pageInfo": {"endCursor": "Y3Vyc29y", "hasNextPage": False},
                        "nodes": [
                            {
                                "id": "PRRT_kwDOA1",
                                "isResolved": True,
                                "isCollapsed": True,
                                "isOutdated": False,
                                "path": "src/a.py",
                                "line": 10,
                                "startLine": None,
                                "diffSide": "RIGHT",
                                "resolvedBy": {"login": "alice"},
                                "comments": {
                                    "pageInfo": {"hasNextPage": True},
                                    "nodes": [
                                        {
                                            "databaseId": 1001,
                                            "isMinimized": False,
                                            "minimizedReason": None,
                                            "replyTo": None,
                                        }
                                    ],
                                },
                            },
                            {
                                "id": "PRRT_kwDOA2",
                                "isResolved": False,
                                "isCollapsed": False,
                                "isOutdated": True,
                                "path": "src/b.py",
                                "line": None,
                                "startLine": None,
                                "diffSide": "RIGHT",
                                "resolvedBy": None,
                                "comments": {
                                    "pageInfo": {"hasNextPage": False},
                                    "nodes": [
                                        {
                                            "databaseId": 1002,
                                            "isMinimized": False,
                                            "minimizedReason": None,
                                            "replyTo": None,
                                        }
                                    ],
                                },
                            },
                        ],
                    },
                }
            }
        }
    }


class TestThreadResolution:
    @respx.mock
    async def test_maps_resolution_onto_roots_and_replies(self, gh: GitHubClient) -> None:
        route = respx.post(f"{API}/graphql").mock(
            return_value=httpx.Response(200, json=_threads_payload())
        )
        comments = _FakeCommentRepo()
        sync = GitHubRepoSync(
            client=gh,
            pr_repo=_FakePRRepo(),  # type: ignore[arg-type]
            comment_repo=comments,  # type: ignore[arg-type]
            project_integration_repo=None,  # type: ignore[arg-type]
        )

        outcome = await sync.sync_pr_review_threads(pr_id="p", owner="o", repo="r", pr_number=7)

        assert outcome.patched == 2
        assert outcome.complete is True
        body = json.loads(route.calls.last.request.content)
        assert body["variables"]["commentsFirst"] == 1
        roots = {p["github_comment_id"]: p for p in comments.thread_patches}
        assert roots[1001]["is_resolved"] is True
        assert roots[1001]["resolved_by"] == "alice"
        assert roots[1001]["thread_id"] == "PRRT_kwDOA1"
        assert roots[1002]["is_resolved"] is False
        assert roots[1002]["is_outdated"] is True
        assert roots[1002]["resolved_by"] is None
        assert roots[900]["kind"] == "issue_comment"
        assert roots[900]["is_minimized"] is True
        assert comments.reply_patches == [
            {
                "root_comment_id": 1001,
                "thread_id": "PRRT_kwDOA1",
                "is_resolved": True,
                "is_outdated": False,
                "resolved_by": "alice",
            },
        ]
        # Thread 2's root-only connection has no next page: it has no
        # replies, so no reply UPDATE (a per-thread query) is issued for it.


# ----------------------------------------------------------------------
# Rate limits in GitHubClient._request
# ----------------------------------------------------------------------


class TestClientRateLimit:
    @respx.mock
    async def test_primary_limit_waits_until_reset_then_retries(
        self, gh: GitHubClient, no_sleep: list[float], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(client_mod.time, "time", lambda: 1_000_000.0)
        route = respx.get(f"{API}/repos/o/r/pulls/7").mock(
            side_effect=[
                httpx.Response(
                    403,
                    json={"message": "API rate limit exceeded for installation ID 1."},
                    headers={"x-ratelimit-remaining": "0", "x-ratelimit-reset": "1000030"},
                ),
                httpx.Response(200, json=_pr_detail()),
            ]
        )
        pr = await gh.get_pr_status("o", "r", 7)
        assert pr["number"] == 7
        assert route.call_count == 2
        assert no_sleep == [31.0]

    @respx.mock
    async def test_reset_beyond_wait_budget_raises_with_deadline(
        self, gh: GitHubClient, no_sleep: list[float], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A reset an hour out must not burn 120s sleeps into a closed window.

        Regression: the client used to sleep a capped 120s and retry, three
        times, before failing with no deadline for the caller to wait on.
        """
        monkeypatch.setattr(client_mod.time, "time", lambda: 1_000_000.0)
        route = respx.get(f"{API}/repos/o/r/pulls/7").mock(
            side_effect=[
                httpx.Response(
                    403,
                    text="rate limited",
                    headers={"x-ratelimit-remaining": "0", "x-ratelimit-reset": "1003600"},
                ),
                httpx.Response(200, json=_pr_detail()),
            ]
        )
        with pytest.raises(GitHubRateLimitError) as excinfo:
            await gh.get_pr_status("o", "r", 7)
        assert no_sleep == []
        assert route.call_count == 1
        assert excinfo.value.reset_at == 1_003_601.0
        assert excinfo.value.seconds_until_reset(now=1_000_000.0) == 3601.0
        assert is_rate_limit_error(excinfo.value)

    @respx.mock
    async def test_exhausted_retries_carry_the_last_deadline(
        self, gh: GitHubClient, no_sleep: list[float], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(client_mod.time, "time", lambda: 1_000_000.0)
        respx.get(f"{API}/repos/o/r/pulls/7").mock(
            return_value=httpx.Response(429, text="slow down", headers={"Retry-After": "7"})
        )
        with pytest.raises(GitHubRateLimitError) as excinfo:
            await gh.get_pr_status("o", "r", 7)
        assert excinfo.value.status_code == 429
        assert excinfo.value.reset_at == 1_000_007.0

    @respx.mock
    async def test_secondary_limit_429_honours_retry_after(
        self, gh: GitHubClient, no_sleep: list[float]
    ) -> None:
        respx.get(f"{API}/repos/o/r/pulls/7").mock(
            side_effect=[
                httpx.Response(429, text="slow down", headers={"Retry-After": "5"}),
                httpx.Response(200, json=_pr_detail()),
            ]
        )
        await gh.get_pr_status("o", "r", 7)
        assert no_sleep == [5.0]

    @respx.mock
    async def test_exhausted_retries_raise_a_classifiable_error(
        self, gh: GitHubClient, no_sleep: list[float]
    ) -> None:
        respx.get(f"{API}/repos/o/r/pulls/7").mock(
            return_value=httpx.Response(
                403,
                json={"message": "You have exceeded a secondary rate limit."},
                headers={"Retry-After": "1"},
            )
        )
        with pytest.raises(GitHubAPIError) as excinfo:
            await gh.get_pr_status("o", "r", 7)
        assert is_rate_limit_error(excinfo.value)
        assert len(no_sleep) == client_mod._MAX_RETRIES

    @respx.mock
    async def test_permission_403_is_not_retried(
        self, gh: GitHubClient, no_sleep: list[float]
    ) -> None:
        route = respx.get(f"{API}/repos/o/r/pulls/7").mock(
            return_value=httpx.Response(
                403,
                json={"message": "Resource not accessible by integration"},
                headers={"x-ratelimit-remaining": "4999"},
            )
        )
        with pytest.raises(GitHubAPIError) as excinfo:
            await gh.get_pr_status("o", "r", 7)
        assert not is_rate_limit_error(excinfo.value)
        assert route.call_count == 1
        assert no_sleep == []


# ----------------------------------------------------------------------
# Ongoing sync wiring
# ----------------------------------------------------------------------


class TestOngoingSync:
    @respx.mock
    async def test_sync_repo_runs_details_for_stale_rows_only(self, gh: GitHubClient) -> None:
        listed = _pr_detail(number=7)
        for key in ("additions", "deletions", "changed_files", "commits"):
            listed.pop(key)
        respx.get(f"{API}/repos/o/r/pulls").mock(return_value=httpx.Response(200, json=[listed]))
        for suffix in ("issues/7/comments", "pulls/7/comments", "pulls/7/reviews"):
            respx.get(f"{API}/repos/o/r/{suffix}").mock(return_value=httpx.Response(200, json=[]))
        respx.post(f"{API}/graphql").mock(
            return_value=httpx.Response(
                200,
                json={
                    "data": {
                        "repository": {
                            "pullRequest": {
                                "comments": {"nodes": []},
                                "reviewThreads": {"pageInfo": {}, "nodes": []},
                            }
                        }
                    }
                },
            )
        )
        detail = respx.get(f"{API}/repos/o/r/pulls/7").mock(
            return_value=httpx.Response(200, json=_pr_detail())
        )
        respx.get(f"{API}/repos/o/r/pulls/7/commits").mock(
            return_value=_commits_page(["a" * 40, "b" * 40], None)
        )
        pr_repo, commit_repo = _fakes()
        sync = GitHubRepoSync(
            client=gh,
            pr_repo=pr_repo,  # type: ignore[arg-type]
            comment_repo=_FakeCommentRepo(),  # type: ignore[arg-type]
            project_integration_repo=None,  # type: ignore[arg-type]
            commit_repo=commit_repo,  # type: ignore[arg-type]
        )

        stats = await sync.sync_repo("p1", "o/r")
        assert stats.errors == []
        assert stats.details == 1
        assert len(commit_repo.rows) == 2
        row = pr_repo.rows[("p1", "o/r", 7)]
        assert row["additions"] == 120
        assert row["head_sha"] == HEAD_SHA

        # Second sync: the list still says updated 2026-06-02, the marker is
        # newer, so no detail/commit calls are repeated.
        row["details_synced_at"] = datetime(2026, 9, 1, tzinfo=UTC)
        stats = await sync.sync_repo("p1", "o/r")
        assert stats.details == 0
        assert detail.call_count == 1
        # And the list payload (no size keys) did not zero the real size.
        assert row["additions"] == 120

    @respx.mock
    async def test_pull_request_webhook_refreshes_commits(self, gh: GitHubClient) -> None:
        commits_route = respx.get(f"{API}/repos/o/r/pulls/7/commits").mock(
            return_value=_commits_page(["a" * 40], None)
        )
        pr_repo, commit_repo = _fakes()
        processor = GitHubWebhookProcessor(
            pr_repo=pr_repo,  # type: ignore[arg-type]
            comment_repo=_FakeCommentRepo(),  # type: ignore[arg-type]
            project_integration_repo=None,  # type: ignore[arg-type]
            client=gh,
            commit_repo=commit_repo,  # type: ignore[arg-type]
        )
        payload = {"action": "synchronize", "pull_request": _pr_detail(commits=1)}

        await processor._handle_pull_request(payload, "o/r", [None])
        assert commits_route.call_count == 1
        assert list(commit_repo.rows) == [("o/r", 7, "a" * 40)]
        assert pr_repo.rows[(None, "o/r", 7)]["commit_count"] == 1

        # A label edit cannot change commits: no fetch.
        await processor._handle_pull_request(
            {"action": "labeled", "pull_request": _pr_detail()}, "o/r", [None]
        )
        assert commits_route.call_count == 1


# ----------------------------------------------------------------------
# Stale snapshots (Codex review P1): never roll back a newer row
# ----------------------------------------------------------------------


class TestStaleSnapshotGuard:
    @respx.mock
    async def test_older_fetch_is_rejected_without_writing(self, gh: GitHubClient) -> None:
        """A webhook stored a newer push while the detail fetch was in flight."""
        respx.get(f"{API}/repos/o/r/pulls/7").mock(
            return_value=httpx.Response(200, json=_pr_detail(commits=2))
        )
        respx.get(f"{API}/repos/o/r/pulls/7/commits").mock(
            return_value=_commits_page(["a" * 40, "b" * 40], None)
        )
        pr_repo, commit_repo = _fakes()
        newer = datetime(2026, 6, 3, tzinfo=UTC)
        await pr_repo.upsert(
            project_id="p1",
            repo_full_name="o/r",
            pr_number=7,
            updated_at_remote=newer,
            head_sha="n" * 40,
            additions=999,
        )
        sync = PRDetailsSync(client=gh, pr_repo=pr_repo, commit_repo=commit_repo)

        outcome = await sync.sync_pr(owner="o", repo="r", pr_number=7)

        assert outcome.applied is False
        row = pr_repo.rows[("p1", "o/r", 7)]
        assert row["head_sha"] == "n" * 40
        assert row["additions"] == 999
        assert row["updated_at_remote"] == newer
        assert "details_synced_at" not in row
        assert commit_repo.rows == {}

    @respx.mock
    async def test_same_snapshot_applies(self, gh: GitHubClient) -> None:
        respx.get(f"{API}/repos/o/r/pulls/7").mock(
            return_value=httpx.Response(200, json=_pr_detail(commits=1))
        )
        respx.get(f"{API}/repos/o/r/pulls/7/commits").mock(
            return_value=_commits_page(["a" * 40], None)
        )
        pr_repo, commit_repo = _fakes()
        await pr_repo.upsert(
            project_id="p1",
            repo_full_name="o/r",
            pr_number=7,
            updated_at_remote=datetime(2026, 6, 2, 10, 0, tzinfo=UTC),
        )
        sync = PRDetailsSync(client=gh, pr_repo=pr_repo, commit_repo=commit_repo)

        outcome = await sync.sync_pr(owner="o", repo="r", pr_number=7)

        assert outcome.applied is True
        assert pr_repo.rows[("p1", "o/r", 7)]["head_sha"] == HEAD_SHA


class _TxCursor:
    def __init__(self, stored: list[dict[str, Any]]) -> None:
        self.stored = stored
        self.statements: list[tuple[str, tuple]] = []

    async def execute(self, query: str, args: tuple = ()) -> None:
        self.statements.append((query, args))

    async def fetchall(self) -> list[dict[str, Any]]:
        return self.stored


def _repo_with_tx(stored: list[dict[str, Any]]) -> tuple[Any, _TxCursor, list[str]]:
    from contextlib import asynccontextmanager
    from unittest.mock import AsyncMock

    from neura.db.repositories.github_pr_repo import GitHubPRRepository

    repo = GitHubPRRepository(AsyncMock())
    cur = _TxCursor(stored)
    outcome: list[str] = []

    @asynccontextmanager
    async def _tx():  # type: ignore[no-untyped-def]
        try:
            yield object(), cur
            outcome.append("commit")
        except Exception:
            outcome.append("rollback")
            raise

    repo._transaction = _tx  # type: ignore[method-assign]
    return repo, cur, outcome


class TestApplyDetailsRepo:
    _FIELDS = {
        "head_sha": "h" * 40,
        "updated_at_remote": datetime(2026, 6, 2, tzinfo=UTC),
        "details_synced_at": datetime(2026, 9, 25, tzinfo=UTC),
    }

    async def test_locks_rows_and_rejects_older_snapshot(self) -> None:
        repo, cur, _ = _repo_with_tx([{"updated_at_remote": datetime(2026, 6, 3, tzinfo=UTC)}])

        written = await repo.apply_details(
            repo_full_name="o/r",
            pr_number=7,
            fields=dict(self._FIELDS),
            commits=[{"sha": "a" * 40}],
            prune=True,
        )

        assert written is None
        # Only the locking SELECT ran: no commit upsert, prune or PR UPDATE.
        ((select, _),) = cur.statements
        assert "FOR UPDATE" in select

    async def test_applies_pr_fields_and_commits_in_one_transaction(self) -> None:
        repo, cur, outcome = _repo_with_tx(
            [{"updated_at_remote": datetime(2026, 6, 2, tzinfo=UTC)}]
        )

        written = await repo.apply_details(
            repo_full_name="o/r",
            pr_number=7,
            fields=dict(self._FIELDS),
            commits=[{"sha": "a" * 40}],
            prune=True,
        )

        assert written == 1
        kinds = [q.split()[0] for q, _ in cur.statements]
        assert kinds == ["SELECT", "INSERT", "DELETE", "UPDATE"]
        assert "details_synced_at = %s" in cur.statements[-1][0]
        assert outcome == ["commit"]

    async def test_missing_remote_timestamp_cannot_overwrite_a_dated_row(self) -> None:
        repo, cur, _ = _repo_with_tx([{"updated_at_remote": datetime(2026, 6, 2, tzinfo=UTC)}])
        fields = {**self._FIELDS, "updated_at_remote": None}

        written = await repo.apply_details(
            repo_full_name="o/r", pr_number=7, fields=fields, commits=[], prune=False
        )

        assert written is None
        assert len(cur.statements) == 1
