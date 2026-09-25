"""Tests for ``scripts/backfill_github_pr_details.py``.

Driven end-to-end through :func:`main` with an in-memory ``github_prs``
table, the real :class:`PRDetailsSync` / :class:`GitHubRepoSync` over a
respx-mocked :class:`GitHubClient`, and an injected sleep so rate-limit
waits are observable without waiting.
"""

from __future__ import annotations

import asyncio
import importlib.util
import json
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx
import pytest
import respx

from neura.github.client import GitHubClient
from neura.github.pr_details import PRDetailsSync
from neura.github.sync import GitHubRepoSync

API = "https://api.github.com"
UPDATED = datetime(2026, 6, 2, 10, 0, tzinfo=UTC)


def _load_module() -> Any:
    path = Path(__file__).resolve().parents[2] / "scripts" / "backfill_github_pr_details.py"
    spec = importlib.util.spec_from_file_location("backfill_github_pr_details", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


backfill = _load_module()


# ----------------------------------------------------------------------
# In-memory github_prs + collaborators
# ----------------------------------------------------------------------


class _Table:
    """``github_prs`` rows, with two project copies of PR #7 (the fan-out)."""

    def __init__(self, rows: list[dict[str, Any]]) -> None:
        self.rows = rows
        self.thread_marks: list[int] = []

    # DetailsBackfillStore surface
    async def list_repos(self) -> list[str]:
        return sorted({r["repo_full_name"] for r in self.rows})

    async def list_prs(self, *, repo_full_name: str, since: datetime | None) -> list[dict]:
        grouped: dict[int, list[dict[str, Any]]] = {}
        for row in self.rows:
            if row["repo_full_name"] != repo_full_name:
                continue
            if since is not None and row["updated_at_remote"] < since:
                continue
            grouped.setdefault(row["pr_number"], []).append(row)
        out = []
        for number, copies in sorted(grouped.items(), reverse=True):

            def _min(key: str, copies: list[dict[str, Any]] = copies) -> Any:
                values = [c.get(key) for c in copies]
                return None if any(v is None for v in values) else min(values)

            out.append(
                {
                    "pr_number": number,
                    "pr_id": copies[0]["id"],
                    "updated_at_remote": max(c["updated_at_remote"] for c in copies),
                    "details_synced_at": _min("details_synced_at"),
                    "threads_synced_at": _min("threads_synced_at"),
                    "comments_synced_at": copies[0].get("comments_synced_at"),
                    "review_comment_count": max(c.get("review_comment_count", 0) for c in copies),
                }
            )
        return out

    async def mark_threads_synced(
        self, *, repo_full_name: str, pr_number: int, synced_at: datetime
    ) -> None:
        self.thread_marks.append(pr_number)
        for row in self.rows:
            if row["repo_full_name"] == repo_full_name and row["pr_number"] == pr_number:
                row["threads_synced_at"] = synced_at

    # GitHubPRRepository surface used by PRDetailsSync
    commit_repo: Any = None

    async def apply_details(
        self,
        *,
        repo_full_name: str,
        pr_number: int,
        fields: dict[str, Any],
        commits: list[dict],
        prune: bool,
    ) -> int | None:
        incoming = fields.get("updated_at_remote")
        copies = [
            r
            for r in self.rows
            if r["repo_full_name"] == repo_full_name and r["pr_number"] == pr_number
        ]
        if any(
            r.get("updated_at_remote") is not None
            and (incoming is None or r["updated_at_remote"] > incoming)
            for r in copies
        ):
            return None
        written = await self.commit_repo.replace_for_pr(
            repo_full_name=repo_full_name, pr_number=pr_number, commits=commits, prune=prune
        )
        await self.update_by_number(repo_full_name=repo_full_name, pr_number=pr_number, **fields)
        return written

    async def update_by_number(self, *, repo_full_name: str, pr_number: int, **fields: Any) -> None:
        for row in self.rows:
            if row["repo_full_name"] == repo_full_name and row["pr_number"] == pr_number:
                row.update(fields)


class _CommitRepo:
    def __init__(self) -> None:
        self.rows: dict[tuple[str, int, str], dict[str, Any]] = {}

    async def replace_for_pr(
        self, *, repo_full_name: str, pr_number: int, commits: list[dict], prune: bool
    ) -> int:
        for c in commits:
            self.rows[(repo_full_name, pr_number, c["sha"])] = c
        return len(commits)


class _CommentRepo:
    def __init__(self) -> None:
        self.patches: list[tuple[int, dict[str, Any]]] = []

    async def update_thread_state(self, *, github_comment_id: int, kind: str, **f: Any) -> None:
        self.patches.append((github_comment_id, f))

    async def update_thread_replies(self, *, root_comment_id: int, **f: Any) -> None:
        self.patches.append((-root_comment_id, f))


class _Harness:
    def __init__(self, rows: list[dict[str, Any]]) -> None:
        self.table = _Table(rows)
        self.commits = _CommitRepo()
        self.table.commit_repo = self.commits
        self.comments = _CommentRepo()
        self.sleeps: list[float] = []
        self.clients_closed = 0
        self.deps = backfill.BackfillDeps(
            store=self.table,
            resolve_client=self._resolve_client,
            details_for_client=lambda c: PRDetailsSync(
                client=c,
                pr_repo=self.table,  # type: ignore[arg-type]
                commit_repo=self.commits,  # type: ignore[arg-type]
            ),
            threads_for_client=lambda c: GitHubRepoSync(
                client=c,
                pr_repo=self.table,  # type: ignore[arg-type]
                comment_repo=self.comments,  # type: ignore[arg-type]
                project_integration_repo=None,  # type: ignore[arg-type]
            ),
            sleep=self._sleep,
        )

    async def _sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)

    async def _resolve_client(self, repo_full_name: str) -> GitHubClient:
        harness = self

        class _Client(GitHubClient):
            async def close(self) -> None:
                harness.clients_closed += 1
                await super().close()

        return _Client(token="t", base_url=API)

    def run(self, argv: list[str], capsys: Any) -> dict[str, Any]:
        assert backfill.main([*argv, "--sleep-ms", "0"], deps=self.deps) == 0
        return json.loads(capsys.readouterr().out)


def _row(
    pr_id: str,
    number: int,
    *,
    project: str | None = None,
    review_comments: int = 1,
    comments_synced: bool = True,
) -> dict[str, Any]:
    return {
        "id": pr_id,
        "project_id": project,
        "repo_full_name": "o/r",
        "pr_number": number,
        "updated_at_remote": UPDATED,
        "details_synced_at": None,
        "threads_synced_at": None,
        "comments_synced_at": datetime(2026, 6, 3, tzinfo=UTC) if comments_synced else None,
        "review_comment_count": review_comments,
        "additions": 0,
    }


def _detail(number: int) -> dict[str, Any]:
    return {
        "number": number,
        "state": "closed",
        "title": f"PR {number}",
        "merged_at": "2026-06-02T09:00:00Z",
        "merge_commit_sha": f"{number:x}".rjust(40, "m"),
        "head": {"ref": "feat", "sha": f"{number:x}".rjust(40, "h")},
        "base": {"ref": "main", "sha": "b" * 40},
        "user": {"login": "octocat"},
        # Remote time does not move: the PR is unchanged between runs.
        "updated_at": "2026-06-02T10:00:00Z",
        "additions": 40 + number,
        "deletions": 2,
        "changed_files": 3,
        "commits": 1,
    }


def _commit(sha: str) -> dict[str, Any]:
    return {
        "sha": sha,
        "commit": {
            "author": {"email": "m@x", "date": "2026-06-01T11:00:00Z"},
            "committer": {"date": "2026-06-01T11:00:00Z"},
            "message": "feat: x",
        },
        "author": {"login": "octocat"},
        "parents": [{"sha": "p" * 40}],
    }


def _threads(root_id: int) -> dict[str, Any]:
    return {
        "data": {
            "repository": {
                "pullRequest": {
                    "comments": {"nodes": []},
                    "reviewThreads": {
                        "pageInfo": {"endCursor": None, "hasNextPage": False},
                        "nodes": [
                            {
                                "id": f"PRRT_{root_id}",
                                "isResolved": True,
                                "isOutdated": False,
                                "resolvedBy": {"login": "alice"},
                                "comments": {
                                    "pageInfo": {"hasNextPage": False},
                                    "nodes": [{"databaseId": root_id, "isMinimized": False}],
                                },
                            }
                        ],
                    },
                }
            }
        }
    }


def _mock_pr(number: int) -> tuple[respx.Route, respx.Route]:
    detail = respx.get(f"{API}/repos/o/r/pulls/{number}").mock(
        return_value=httpx.Response(200, json=_detail(number))
    )
    commits = respx.get(f"{API}/repos/o/r/pulls/{number}/commits").mock(
        return_value=httpx.Response(200, json=[_commit(f"{number:x}".rjust(40, "c"))])
    )
    return detail, commits


# ----------------------------------------------------------------------
# Tests
# ----------------------------------------------------------------------


class TestSelection:
    def test_threads_need_synced_comments_and_an_inline_comment(self) -> None:
        assert backfill.needs_threads(_row("a", 1), force=False) is True
        assert backfill.needs_threads(_row("a", 1, review_comments=0), force=False) is False
        assert backfill.needs_threads(_row("a", 1, comments_synced=False), force=True) is False


class TestRun:
    @respx.mock
    def test_fills_every_fan_out_copy_once_and_second_run_is_a_no_op(self, capsys: Any) -> None:
        detail, commits = _mock_pr(7)
        graphql = respx.post(f"{API}/graphql").mock(
            return_value=httpx.Response(200, json=_threads(1001))
        )
        harness = _Harness([_row("pr-a", 7, project="p1"), _row("pr-b", 7, project="p2")])

        totals = harness.run(["--repo", "o/r"], capsys)

        assert totals["prs_seen"] == 1  # two rows, one GitHub PR
        assert totals["prs_processed"] == 1
        assert totals["details_synced"] == 1
        assert totals["commits_written"] == 1
        assert totals["threads_synced_prs"] == 1
        assert totals["errors"] == []
        assert detail.call_count == 1
        assert commits.call_count == 1
        assert graphql.call_count == 1
        for row in harness.table.rows:
            assert row["additions"] == 47
            assert row["head_sha"].endswith("7")
            assert row["merge_commit_sha"].endswith("7")
            assert row["commit_count"] == 1
            assert row["commits_truncated"] is False
            assert row["details_synced_at"] is not None
            assert row["threads_synced_at"] is not None
        # Root patched directly; the thread has no replies (root-only page
        # has hasNextPage false), so no in_reply_to_id UPDATE is issued.
        assert [key for key, _ in harness.comments.patches] == [1001]
        assert harness.comments.patches[0][1]["is_resolved"] is True
        assert harness.comments.patches[0][1]["resolved_by"] == "alice"
        assert harness.clients_closed == 1

        # Idempotent: nothing is stale, no GitHub calls, no new rows.
        totals = harness.run(["--repo", "o/r"], capsys)
        assert totals["prs_current"] == 1
        assert totals["prs_processed"] == 0
        assert detail.call_count == 1
        assert graphql.call_count == 1
        assert len(harness.commits.rows) == 1

        # --force re-fetches and rewrites the same keys.
        totals = harness.run(["--repo", "o/r", "--force"], capsys)
        assert totals["prs_processed"] == 1
        assert detail.call_count == 2
        assert len(harness.commits.rows) == 1

    @respx.mock
    def test_thread_pass_skipped_without_inline_comments(self, capsys: Any) -> None:
        _mock_pr(8)
        graphql = respx.post(f"{API}/graphql")
        harness = _Harness([_row("pr-a", 8, review_comments=0)])

        totals = harness.run([], capsys)

        assert totals["details_synced"] == 1
        assert totals["threads_synced_prs"] == 0
        assert graphql.call_count == 0

    @respx.mock
    def test_incomplete_thread_pass_is_not_stamped(self, capsys: Any) -> None:
        _mock_pr(7)
        respx.post(f"{API}/graphql").mock(
            return_value=httpx.Response(
                200, json={"errors": [{"type": "FORBIDDEN", "message": "no scope"}]}
            )
        )
        harness = _Harness([_row("pr-a", 7)])

        totals = harness.run([], capsys)

        assert totals["threads_incomplete"] == 1
        assert harness.table.rows[0]["threads_synced_at"] is None
        # Details landed and are stamped; only the thread pass is owed.
        assert harness.table.rows[0]["details_synced_at"] is not None

    @respx.mock
    def test_limit_and_dry_run(self, capsys: Any) -> None:
        detail7, _ = _mock_pr(7)
        detail8, _ = _mock_pr(8)
        respx.post(f"{API}/graphql").mock(return_value=httpx.Response(200, json=_threads(1)))
        harness = _Harness([_row("a", 7), _row("b", 8)])

        totals = harness.run(["--dry-run"], capsys)
        assert totals["dry_run"] is True
        assert totals["prs_processed"] == 2
        assert detail7.call_count == detail8.call_count == 0

        totals = harness.run(["--limit", "1"], capsys)
        assert totals["prs_processed"] == 1
        assert totals["prs_remaining"] == 1
        # Newest-first by number on equal timestamps: #8 went first.
        assert detail8.call_count == 1
        assert detail7.call_count == 0

        totals = harness.run([], capsys)
        assert totals["prs_processed"] == 1
        assert detail7.call_count == 1

    @respx.mock
    def test_since_filters_old_prs(self, capsys: Any) -> None:
        detail, _ = _mock_pr(7)
        harness = _Harness([_row("a", 7, review_comments=0)])
        totals = harness.run(["--since", "2026-07-01"], capsys)
        assert totals["prs_seen"] == 0
        assert detail.call_count == 0


class TestRateLimit:
    @respx.mock
    def test_waits_and_retries_the_same_pr(
        self, capsys: Any, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        async def _instant(_s: float) -> None:
            return None

        # The client's own in-request retries are collapsed; the script's
        # loop-level wait goes through the injected sleep.
        monkeypatch.setattr(asyncio, "sleep", _instant)
        limited = httpx.Response(
            403,
            json={"message": "API rate limit exceeded for installation ID 1."},
            headers={"x-ratelimit-remaining": "0", "x-ratelimit-reset": "0"},
        )
        detail = respx.get(f"{API}/repos/o/r/pulls/7").mock(
            side_effect=[limited, limited, limited, httpx.Response(200, json=_detail(7))]
        )
        respx.get(f"{API}/repos/o/r/pulls/7/commits").mock(
            return_value=httpx.Response(200, json=[_commit("c" * 40)])
        )
        harness = _Harness([_row("a", 7, review_comments=0)])

        totals = harness.run(["--rate-limit-wait", "42"], capsys)

        assert totals["rate_limit_waits"] == 1
        assert totals["rate_limited"] is False
        assert totals["prs_processed"] == 1
        assert harness.sleeps == [42.0]
        assert detail.call_count == 4

    @respx.mock
    def test_stops_cleanly_when_waits_are_exhausted(
        self, capsys: Any, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        async def _instant(_s: float) -> None:
            return None

        monkeypatch.setattr(asyncio, "sleep", _instant)
        respx.get(url__regex=rf"{API}/repos/o/r/pulls/\d+$").mock(
            return_value=httpx.Response(
                429, text="secondary rate limit", headers={"Retry-After": "1"}
            )
        )
        harness = _Harness([_row("a", 7), _row("b", 8)])

        totals = harness.run(["--max-rate-limit-waits", "1"], capsys)

        assert totals["rate_limited"] is True
        assert totals["rate_limit_waits"] == 1
        assert totals["prs_processed"] == 0
        assert totals["prs_remaining"] == 2
        assert harness.table.rows[0]["details_synced_at"] is None
        assert harness.clients_closed == 1

    @respx.mock
    def test_waits_until_githubs_reset_deadline(
        self, capsys: Any, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Regression: an hour-out reset used to cost 3x120s client sleeps plus
        a fixed --rate-limit-wait that could expire before the window reopened."""
        client_sleeps: list[float] = []

        async def _record(seconds: float) -> None:
            client_sleeps.append(seconds)

        monkeypatch.setattr(asyncio, "sleep", _record)
        monkeypatch.setattr("time.time", lambda: 1_000_000.0)
        limited = httpx.Response(
            403,
            json={"message": "API rate limit exceeded for installation ID 1."},
            headers={"x-ratelimit-remaining": "0", "x-ratelimit-reset": "1001800"},
        )
        detail = respx.get(f"{API}/repos/o/r/pulls/7").mock(
            side_effect=[limited, httpx.Response(200, json=_detail(7))]
        )
        respx.get(f"{API}/repos/o/r/pulls/7/commits").mock(
            return_value=httpx.Response(200, json=[_commit("c" * 40)])
        )
        harness = _Harness([_row("a", 7, review_comments=0)])

        totals = harness.run(["--rate-limit-wait", "42"], capsys)

        assert client_sleeps == []  # the client raised at once
        assert harness.sleeps == [1801.0]  # one wait, exactly to the reset
        assert totals["rate_limit_waits"] == 1
        assert totals["prs_processed"] == 1
        assert detail.call_count == 2

    @respx.mock
    def test_implausible_deadline_stops_resumably(
        self, capsys: Any, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr("time.time", lambda: 1_000_000.0)
        respx.get(f"{API}/repos/o/r/pulls/7").mock(
            return_value=httpx.Response(
                403,
                text="API rate limit exceeded",
                headers={"x-ratelimit-remaining": "0", "x-ratelimit-reset": "1090000"},
            )
        )
        harness = _Harness([_row("a", 7)])

        totals = harness.run([], capsys)

        assert harness.sleeps == []
        assert totals["rate_limited"] is True
        assert totals["prs_remaining"] == 1
        assert harness.table.rows[0]["details_synced_at"] is None

    @respx.mock
    def test_permission_error_is_a_per_pr_failure(self, capsys: Any) -> None:
        respx.get(f"{API}/repos/o/r/pulls/8").mock(
            return_value=httpx.Response(403, json={"message": "Resource not accessible"})
        )
        _mock_pr(7)
        harness = _Harness([_row("a", 7, review_comments=0), _row("b", 8, review_comments=0)])

        totals = harness.run([], capsys)

        assert totals["prs_failed"] == 1
        assert totals["prs_processed"] == 1
        assert totals["prs_remaining"] == 1
        assert totals["rate_limit_waits"] == 0
        assert "o/r#8" in totals["errors"][0]


class TestStaleSnapshot:
    @respx.mock
    def test_older_snapshot_does_not_overwrite_or_mark(self, capsys: Any) -> None:
        """Regression: a detail fetch older than a webhook-written row used to
        roll back head_sha/size and stamp details_synced_at anyway."""
        _mock_pr(7)
        row = _row("a", 7, review_comments=0)
        newer = datetime(2026, 6, 3, tzinfo=UTC)
        row.update(updated_at_remote=newer, head_sha="n" * 40, additions=999)
        harness = _Harness([row])

        totals = harness.run([], capsys)

        stored = harness.table.rows[0]
        assert totals["details_stale_snapshots"] == 1
        assert totals["details_synced"] == 0
        assert stored["head_sha"] == "n" * 40
        assert stored["additions"] == 999
        assert stored["updated_at_remote"] == newer
        assert stored["details_synced_at"] is None
        assert harness.commits.rows == {}
