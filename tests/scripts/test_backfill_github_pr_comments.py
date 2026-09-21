"""Tests for ``scripts/backfill_github_pr_comments.py``.

The script is exercised end-to-end through :func:`main` with injected
collaborators: a fake ``github_prs`` store, a fake PR repo, and a real
:class:`GitHubRepoSync` driving a real :class:`GitHubClient` whose HTTP
is respx-mocked. Nothing here touches github.com or a database.

What matters and is asserted:

* the ``comments_synced_at`` resume marker skips an already-current PR,
* ``--force`` overrides the marker,
* ``--dry-run`` issues zero writes,
* two consecutive 403s end the run with a JSON summary and exit 0.
"""

from __future__ import annotations

import asyncio
import importlib.util
import json
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
import respx

from neura.github.client import GitHubClient
from neura.github.sync import GitHubRepoSync


def _load_module() -> Any:
    path = Path(__file__).resolve().parents[2] / "scripts" / "backfill_github_pr_comments.py"
    spec = importlib.util.spec_from_file_location("backfill_github_pr_comments", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


backfill = _load_module()

NOW = datetime(2026, 9, 20, 12, 0, tzinfo=UTC)


async def _no_sleep(_seconds: float) -> None:
    """Collapse GitHubClient's Retry-After backoff so tests stay fast."""
    return None


# ----------------------------------------------------------------------
# Fakes
# ----------------------------------------------------------------------


class _FakeStore:
    """Stands in for :class:`CommentBackfillStore` over ``github_prs``."""

    def __init__(self, rows: list[dict[str, Any]]) -> None:
        self.rows = rows
        self.marked: list[str] = []

    async def list_prs(
        self,
        *,
        repo_full_name: str,
        since: datetime,
    ) -> list[dict[str, Any]]:
        # Unlimited on purpose, mirroring the real store: ``--max-prs`` is
        # applied by the run loop *after* the freshness filter.
        return [
            r
            for r in self.rows
            if r["repo_full_name"] == repo_full_name
            and (r["updated_at_remote"] is None or r["updated_at_remote"] >= since)
        ]

    async def mark_synced(self, pr_id: str) -> None:
        self.marked.append(pr_id)
        for row in self.rows:
            if row["id"] == pr_id:
                row["comments_synced_at"] = NOW + timedelta(hours=1)


class _FakePRRepo:
    def __init__(self) -> None:
        self.recounted: list[str] = []

    async def recount(self, pr_id: str) -> None:
        self.recounted.append(pr_id)


class _FakeCommentRepo:
    def __init__(self) -> None:
        self.upserts: list[tuple[int, str]] = []
        self.thread_patches: list[tuple[int, str]] = []

    async def upsert(self, *, github_comment_id: int, kind: str, pr_id: str, **fields: Any) -> dict:
        self.upserts.append((github_comment_id, kind))
        return {"github_comment_id": github_comment_id, "kind": kind, "pr_id": pr_id}

    async def update_thread_state(
        self, *, github_comment_id: int, kind: str, **fields: Any
    ) -> None:
        self.thread_patches.append((github_comment_id, kind))


class _Harness:
    """Bundles the fakes plus the deps object the script consumes."""

    def __init__(self, rows: list[dict[str, Any]]) -> None:
        self.store = _FakeStore(rows)
        self.pr_repo = _FakePRRepo()
        self.comment_repo = _FakeCommentRepo()
        self.clients_closed = 0
        self.deps = backfill.BackfillDeps(
            store=self.store,
            pr_repo=self.pr_repo,
            resolve_client=self._resolve_client,
            sync_for_client=self._sync_for_client,
            discover_repos=self._discover_repos,
        )

    async def _discover_repos(self) -> list[str]:
        return sorted({r["repo_full_name"] for r in self.store.rows})

    async def _resolve_client(self, repo_full_name: str) -> Any:
        harness = self

        class _Client(GitHubClient):
            async def close(self) -> None:
                harness.clients_closed += 1
                await super().close()

        return _Client(token="t", base_url="https://api.github.com")

    def _sync_for_client(self, client: Any) -> GitHubRepoSync:
        return GitHubRepoSync(
            client=client,
            pr_repo=self.pr_repo,
            comment_repo=self.comment_repo,  # type: ignore[arg-type]
            project_integration_repo=None,  # type: ignore[arg-type]
        )


def _pr_row(
    pr_id: str,
    pr_number: int,
    *,
    synced_at: datetime | None = None,
    updated_at: datetime | None = NOW,
) -> dict[str, Any]:
    return {
        "id": pr_id,
        "repo_full_name": "o/r",
        "pr_number": pr_number,
        "updated_at_remote": updated_at,
        "comments_synced_at": synced_at,
    }


def _mock_comment_endpoints(pr_number: int) -> None:
    respx.get(f"https://api.github.com/repos/o/r/issues/{pr_number}/comments").mock(
        return_value=httpx.Response(
            200, json=[{"id": 1000 + pr_number, "user": {"login": "bob"}, "body": "hi"}]
        )
    )
    respx.get(f"https://api.github.com/repos/o/r/pulls/{pr_number}/comments").mock(
        return_value=httpx.Response(
            200, json=[{"id": 2000 + pr_number, "user": {"login": "carol"}, "body": "nit"}]
        )
    )
    respx.get(f"https://api.github.com/repos/o/r/pulls/{pr_number}/reviews").mock(
        return_value=httpx.Response(200, json=[])
    )


def _mock_graphql(pr_number: int) -> None:
    respx.post("https://api.github.com/graphql").mock(
        return_value=httpx.Response(
            200,
            json={
                "data": {
                    "repository": {
                        "pullRequest": {
                            "comments": {
                                "nodes": [
                                    {
                                        "databaseId": 1000 + pr_number,
                                        "isMinimized": False,
                                        "minimizedReason": None,
                                    }
                                ]
                            },
                            "reviewThreads": {
                                "pageInfo": {"endCursor": None, "hasNextPage": False},
                                "nodes": [
                                    {
                                        "id": "PRRT_1",
                                        "isResolved": True,
                                        "isOutdated": False,
                                        "resolvedBy": {"login": "alice"},
                                        "comments": {
                                            "nodes": [
                                                {
                                                    "databaseId": 2000 + pr_number,
                                                    "isMinimized": False,
                                                    "minimizedReason": None,
                                                    "replyTo": None,
                                                }
                                            ]
                                        },
                                    }
                                ],
                            },
                        }
                    }
                }
            },
        )
    )


def _run_main(harness: _Harness, argv: list[str], capsys: Any) -> dict[str, Any]:
    code = backfill.main([*argv, "--sleep-ms", "0"], deps=harness.deps)
    assert code == 0
    # structlog's default PrintLogger also writes to stdout, so take the
    # last line rather than the whole buffer. That the summary is the
    # *only* stdout line on a clean run is asserted separately by
    # TestSummaryContract.
    return json.loads(capsys.readouterr().out.strip().splitlines()[-1])


# ----------------------------------------------------------------------
# needs_sync
# ----------------------------------------------------------------------


class TestNeedsSync:
    def test_unsynced_pr_needs_sync(self) -> None:
        assert backfill.needs_sync(_pr_row("a", 1), force=False) is True

    def test_marker_newer_than_remote_update_is_current(self) -> None:
        row = _pr_row("a", 1, synced_at=NOW + timedelta(minutes=5))
        assert backfill.needs_sync(row, force=False) is False

    def test_marker_older_than_remote_update_is_stale(self) -> None:
        row = _pr_row("a", 1, synced_at=NOW - timedelta(minutes=5))
        assert backfill.needs_sync(row, force=False) is True

    def test_force_always_syncs(self) -> None:
        row = _pr_row("a", 1, synced_at=NOW + timedelta(days=1))
        assert backfill.needs_sync(row, force=True) is True

    def test_unknown_remote_update_re_syncs(self) -> None:
        row = _pr_row("a", 1, synced_at=NOW, updated_at=None)
        assert backfill.needs_sync(row, force=False) is True

    def test_iso_strings_are_normalized(self) -> None:
        row = {
            "id": "a",
            "repo_full_name": "o/r",
            "pr_number": 1,
            "updated_at_remote": "2026-09-20T12:00:00Z",
            "comments_synced_at": "2026-09-20T13:00:00Z",
        }
        assert backfill.needs_sync(row, force=False) is False


# ----------------------------------------------------------------------
# Full runs
# ----------------------------------------------------------------------


class TestBackfillRun:
    @respx.mock
    def test_syncs_an_unsynced_pr_and_stamps_the_marker(self, capsys: Any) -> None:
        _mock_comment_endpoints(42)
        _mock_graphql(42)
        harness = _Harness([_pr_row("pr-1", 42)])

        totals = _run_main(harness, ["--repo", "o/r"], capsys)

        assert totals["prs_seen"] == 1
        assert totals["prs_synced"] == 1
        assert totals["prs_skipped"] == 0
        assert totals["comments"] == 2
        assert totals["threads"] == 1
        assert totals["errors"] == []
        assert harness.store.marked == ["pr-1"]
        assert harness.pr_repo.recounted == ["pr-1"]
        assert harness.comment_repo.upserts == [(1042, "issue_comment"), (2042, "review_comment")]
        assert harness.clients_closed == 1

    @respx.mock
    def test_second_pass_is_a_no_op(self, capsys: Any) -> None:
        """Idempotence: rerunning over the same repo writes nothing."""
        _mock_comment_endpoints(42)
        _mock_graphql(42)
        harness = _Harness([_pr_row("pr-1", 42)])

        first = _run_main(harness, ["--repo", "o/r"], capsys)
        assert first["prs_synced"] == 1

        writes_after_first = len(harness.comment_repo.upserts)
        second = _run_main(harness, ["--repo", "o/r"], capsys)

        assert second["prs_seen"] == 1
        assert second["prs_synced"] == 0
        assert second["prs_skipped"] == 1
        assert harness.store.marked == ["pr-1"]  # not stamped twice
        assert len(harness.comment_repo.upserts) == writes_after_first
        assert harness.pr_repo.recounted == ["pr-1"]

    @respx.mock
    def test_force_overrides_the_resume_marker(self, capsys: Any) -> None:
        _mock_comment_endpoints(42)
        _mock_graphql(42)
        harness = _Harness([_pr_row("pr-1", 42, synced_at=NOW + timedelta(days=1))])

        skipped = _run_main(harness, ["--repo", "o/r"], capsys)
        assert skipped["prs_skipped"] == 1 and skipped["prs_synced"] == 0
        assert harness.comment_repo.upserts == []

        forced = _run_main(harness, ["--repo", "o/r", "--force"], capsys)
        assert forced["prs_synced"] == 1
        assert harness.comment_repo.upserts == [(1042, "issue_comment"), (2042, "review_comment")]

    @respx.mock
    def test_dry_run_writes_nothing(self, capsys: Any) -> None:
        _mock_comment_endpoints(42)
        _mock_graphql(42)
        harness = _Harness([_pr_row("pr-1", 42)])

        totals = _run_main(harness, ["--repo", "o/r", "--dry-run"], capsys)

        assert totals["dry_run"] is True
        assert totals["prs_synced"] == 1
        assert harness.comment_repo.upserts == []
        assert harness.comment_repo.thread_patches == []
        assert harness.store.marked == []
        assert harness.pr_repo.recounted == []
        # Not a single HTTP call was needed either.
        assert respx.calls.call_count == 0

    @respx.mock
    def test_repos_discovered_when_repo_flag_absent(self, capsys: Any) -> None:
        _mock_comment_endpoints(42)
        _mock_graphql(42)
        harness = _Harness([_pr_row("pr-1", 42)])

        totals = _run_main(harness, [], capsys)

        assert totals["repos_walked"] == 1
        assert totals["prs_synced"] == 1

    @respx.mock
    def test_max_prs_caps_the_work_not_the_scan(self, capsys: Any) -> None:
        """``--max-prs`` bounds what is synced; the leftovers are reported."""
        for number in (41, 42):
            _mock_comment_endpoints(number)
        _mock_graphql(41)
        harness = _Harness([_pr_row("pr-1", 41), _pr_row("pr-2", 42)])

        totals = _run_main(harness, ["--repo", "o/r", "--max-prs", "1"], capsys)

        assert totals["prs_seen"] == 2
        assert totals["prs_synced"] == 1
        assert totals["prs_remaining"] == 1

    @respx.mock
    def test_max_prs_advances_through_the_backlog_across_runs(self, capsys: Any) -> None:
        """The chunking story the runbook sells.

        With ``--max-prs`` applied as a SQL ``LIMIT`` ahead of the resume
        filter, the same newest-N rows were re-selected forever: run 2
        found them all already current and reported "nothing to do" while
        the older PRs stayed unreachable.
        """
        for number in (41, 42):
            _mock_comment_endpoints(number)
        _mock_graphql(42)
        # pr-2 is the newer of the two, so it sorts first in the real store.
        harness = _Harness(
            [
                _pr_row("pr-2", 42, updated_at=NOW),
                _pr_row("pr-1", 41, updated_at=NOW - timedelta(days=1)),
            ]
        )

        first = _run_main(harness, ["--repo", "o/r", "--max-prs", "1"], capsys)
        assert first["prs_synced"] == 1
        assert first["prs_remaining"] == 1
        assert harness.store.marked == ["pr-2"]

        _mock_graphql(41)
        second = _run_main(harness, ["--repo", "o/r", "--max-prs", "1"], capsys)
        assert second["prs_synced"] == 1
        assert second["prs_skipped"] == 1
        assert second["prs_remaining"] == 0
        assert harness.store.marked == ["pr-2", "pr-1"]

        third = _run_main(harness, ["--repo", "o/r", "--max-prs", "1"], capsys)
        assert third["prs_synced"] == 0
        assert third["prs_skipped"] == 2

    @respx.mock
    def test_since_days_window_excludes_old_prs(self, capsys: Any) -> None:
        harness = _Harness(
            [_pr_row("pr-old", 7, updated_at=datetime.now(UTC) - timedelta(days=400))]
        )
        totals = _run_main(harness, ["--repo", "o/r", "--since-days", "90"], capsys)
        assert totals["prs_seen"] == 0
        assert totals["prs_synced"] == 0

    @respx.mock
    def test_per_pr_failure_is_counted_not_fatal(self, capsys: Any) -> None:
        # PR 41's issue comments 500 — PR 42 must still sync.
        respx.get("https://api.github.com/repos/o/r/issues/41/comments").mock(
            return_value=httpx.Response(500, text="boom")
        )
        _mock_comment_endpoints(42)
        _mock_graphql(42)
        harness = _Harness([_pr_row("pr-1", 41), _pr_row("pr-2", 42)])

        totals = _run_main(harness, ["--repo", "o/r"], capsys)

        assert totals["prs_synced"] == 1
        assert len(totals["errors"]) == 1
        assert "o/r#41" in totals["errors"][0]
        assert harness.store.marked == ["pr-2"]

    @respx.mock
    def test_two_consecutive_rate_limits_stop_the_run(self, capsys: Any) -> None:
        """A 403 twice in a row ends the run cleanly with exit 0.

        ``GitHubClient._request`` absorbs the 403s whose body says
        "rate limit" by sleeping on ``Retry-After``; what reaches us is
        the *other* 403 family (secondary limits, missing scope), which
        it raises straight through. Either way the script keys on the
        status code. The summary must still reach stdout, with
        ``prs_remaining`` telling the operator how much is owed next run.
        """
        routes = {
            number: respx.get(f"https://api.github.com/repos/o/r/issues/{number}/comments").mock(
                return_value=httpx.Response(403, text="Resource not accessible by integration")
            )
            for number in (41, 42, 43)
        }
        harness = _Harness([_pr_row("pr-1", 41), _pr_row("pr-2", 42), _pr_row("pr-3", 43)])

        totals = _run_main(harness, ["--repo", "o/r"], capsys)

        assert totals["rate_limited"] is True
        assert totals["prs_synced"] == 0
        # PR #42 (the one that tripped the second 403) and #43 are owed.
        assert totals["prs_remaining"] == 2
        assert len(totals["errors"]) == 2
        assert harness.store.marked == []
        # The third PR was never attempted.
        assert routes[43].call_count == 0
        assert harness.clients_closed == 1

    @respx.mock
    def test_isolated_403_does_not_stop_the_run(self, capsys: Any) -> None:
        """One 403 between two successes is just a per-PR error."""
        respx.get("https://api.github.com/repos/o/r/issues/41/comments").mock(
            return_value=httpx.Response(403, text="Resource not accessible by integration")
        )
        _mock_comment_endpoints(42)
        _mock_graphql(42)
        harness = _Harness([_pr_row("pr-1", 41), _pr_row("pr-2", 42)])

        totals = _run_main(harness, ["--repo", "o/r"], capsys)

        assert totals["rate_limited"] is False
        assert totals["prs_synced"] == 1
        assert totals["prs_remaining"] == 0
        assert len(totals["errors"]) == 1


class TestSummaryContract:
    def test_summary_is_a_single_json_line_on_stdout(self, capsys: Any) -> None:
        """Operators pipe stdout straight into a log aggregator."""
        harness = _Harness([])
        backfill.main(["--repo", "o/r", "--sleep-ms", "0"], deps=harness.deps)
        out = capsys.readouterr().out
        assert out.count("\n") == 1
        parsed = json.loads(out)
        assert set(parsed) >= {
            "repos_walked",
            "prs_seen",
            "prs_skipped",
            "prs_synced",
            "prs_remaining",
            "comments",
            "threads",
            "rate_limited",
            "dry_run",
            "errors",
        }


class TestRateLimitAndResilience:
    """The stop condition and the "always prints a summary" contract."""

    @respx.mock
    def test_genuine_rate_limit_403s_stop_the_run(self, capsys: Any, monkeypatch: Any) -> None:
        """The 403 family the two-strike stop actually exists for.

        ``GitHubClient._request`` recognises a rate-limit 403 by its body,
        sleeps on ``Retry-After`` and retries — and when the retries run
        out it falls into ``raise last_exc`` with ``last_exc`` still
        ``None``, raising ``TypeError`` rather than ``GitHubAPIError``.
        Before :func:`_is_rate_limit_signal` that landed in the generic
        handler, which *reset* the strike counter, so the run ground on
        for hours at ~18 min/PR without ever stopping.
        """
        monkeypatch.setattr(asyncio, "sleep", _no_sleep)
        routes = {
            number: respx.get(f"https://api.github.com/repos/o/r/issues/{number}/comments").mock(
                return_value=httpx.Response(
                    403,
                    headers={"Retry-After": "60"},
                    json={"message": "API rate limit exceeded for installation ID 1."},
                )
            )
            for number in (41, 42, 43)
        }
        harness = _Harness([_pr_row("pr-1", 41), _pr_row("pr-2", 42), _pr_row("pr-3", 43)])

        totals = _run_main(harness, ["--repo", "o/r"], capsys)

        assert totals["rate_limited"] is True
        assert totals["prs_synced"] == 0
        assert totals["prs_remaining"] == 2
        assert harness.store.marked == []
        assert routes[43].call_count == 0

    @respx.mock
    def test_rate_limit_stop_reports_untouched_repos(self, capsys: Any) -> None:
        """A repo abandoned mid-way is not "walked", and repo #2 is owed."""
        respx.get("https://api.github.com/repos/o/r/issues/41/comments").mock(
            return_value=httpx.Response(403, text="Resource not accessible by integration")
        )
        respx.get("https://api.github.com/repos/o/r/issues/42/comments").mock(
            return_value=httpx.Response(403, text="Resource not accessible by integration")
        )
        harness = _Harness(
            [
                _pr_row("pr-1", 41),
                _pr_row("pr-2", 42),
                {**_pr_row("pr-3", 43), "repo_full_name": "o/r2"},
            ]
        )

        totals = _run_main(harness, [], capsys)

        assert totals["rate_limited"] is True
        # o/r tripped the limit part-way: not walked, and o/r2 never listed.
        assert totals["repos_walked"] == 0
        assert totals["repos_remaining"] == 1

    @respx.mock
    def test_resume_marker_failure_keeps_the_summary(self, capsys: Any) -> None:
        """``run_backfill`` never raises — a partial summary still prints.

        ``mark_synced`` sits outside the per-PR GitHub try; a dropped
        asyncpg connection there used to escape all the way out of
        ``main`` and take the whole run's accounting with it.
        """
        _mock_comment_endpoints(42)
        _mock_graphql(42)
        harness = _Harness([_pr_row("pr-1", 42)])

        async def _boom(pr_id: str) -> None:
            raise RuntimeError("connection was closed")

        harness.store.mark_synced = _boom  # type: ignore[method-assign]

        totals = _run_main(harness, ["--repo", "o/r"], capsys)

        # The comments landed even though the marker did not.
        assert totals["comments"] == 2
        assert totals["prs_synced"] == 0
        assert len(totals["errors"]) == 1
        assert "resume marker failed" in totals["errors"][0]

    @respx.mock
    def test_dry_run_never_resolves_a_github_client(self, capsys: Any) -> None:
        """The runbook promises a dry run costs no GitHub auth call.

        ``resolve_client`` mints an installation token over the API, so
        counting had to move above it — otherwise a repo whose client
        cannot be resolved is reported as skipped and the dry run
        under-counts by a whole repo.
        """
        harness = _Harness([_pr_row("pr-1", 42)])
        resolved: list[str] = []

        async def _explode(repo_full_name: str) -> Any:
            resolved.append(repo_full_name)
            raise AssertionError("dry run must not resolve a client")

        harness.deps.resolve_client = _explode

        totals = _run_main(harness, ["--repo", "o/r", "--dry-run"], capsys)

        assert resolved == []
        assert totals["dry_run"] is True
        assert totals["prs_synced"] == 1
        assert totals["repos_walked"] == 1
        assert totals["errors"] == []
        assert respx.calls.call_count == 0


class TestProductionWiring:
    """``_build_deps`` is the one path no run-loop test exercises."""

    def test_build_deps_registers_both_app_auth_getters(self, monkeypatch: Any) -> None:
        """Without the installations getter every repo silently no-ops.

        ``resolve_github_client_for_repo`` returns ``None`` when
        ``_installations_repo_getter`` is unset, so the run would report
        "no GitHub App installation" for every repo and sync nothing —
        looking like a misconfiguration rather than a wiring bug.
        """
        from neura.db.repositories.github_app_installations_repo import (
            GitHubAppInstallationsRepo,
        )
        from neura.github import app_auth

        class _FakePool:
            async def connect(self) -> None:
                return None

            async def disconnect(self) -> None:
                return None

        monkeypatch.setattr("neura.db.connection.DatabasePool", lambda **_kw: _FakePool())
        monkeypatch.setattr(app_auth, "_config_repo_getter", None)
        monkeypatch.setattr(app_auth, "_installations_repo_getter", None)

        deps, pool = asyncio.run(backfill._build_deps())

        assert app_auth._config_repo_getter is not None
        assert app_auth._installations_repo_getter is not None
        assert isinstance(app_auth._installations_repo_getter(), GitHubAppInstallationsRepo)
        assert isinstance(deps.store, backfill.CommentBackfillStore)
        assert isinstance(pool, _FakePool)
