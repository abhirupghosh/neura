"""Tests for :class:`neura.github.webhook_processor.GitHubWebhookProcessor`.

Covers one realistic payload per supported event:

* ``pull_request`` — payload carries the full PR.
* ``issue_comment`` — payload carries an ``issue`` stub + ``pull_request``
  marker; we exercise the optional client-based PR enrichment path.
* ``pull_request_review_comment`` — payload carries the full PR + the
  inline review comment.
* ``pull_request_review`` — payload carries the full PR + a review with
  state ``APPROVED``.

Plus a fan-out test (two linked projects), an unknown-event noop, and
an unlinked-repo noop. The fakes from ``test_github_sync.py`` are
re-implemented inline here to keep the two test files independently
runnable.
"""

from __future__ import annotations

import json
from typing import Any
from unittest.mock import AsyncMock

import pytest

from neura.github.webhook_processor import GitHubWebhookProcessor


class _FakePRRepo:
    def __init__(self) -> None:
        self.rows: dict[tuple[str, str, int], dict[str, Any]] = {}
        self.recounted: list[str] = []
        self._next_id = 0

    async def upsert(
        self,
        *,
        project_id: str,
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


class _FakeCommentRepo:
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


class _FakeIntRepo:
    def __init__(self, mapping: dict[str, list[str]]) -> None:
        # mapping: repo_full_name -> [project_id, ...]
        self._mapping = mapping

    async def _execute(self, query: str, args: tuple) -> list[dict[str, Any]]:
        # Mirrors ``list_projects_for_github_repo``'s JSONB query;
        # we just consult the in-memory mapping.
        _, repo_full_name = args
        return [{"project_id": pid} for pid in self._mapping.get(repo_full_name, [])]


def _make_processor(
    mapping: dict[str, list[str]],
    client: Any | None = None,
) -> tuple[GitHubWebhookProcessor, _FakePRRepo, _FakeCommentRepo]:
    pr_repo = _FakePRRepo()
    comment_repo = _FakeCommentRepo()
    int_repo = _FakeIntRepo(mapping)
    processor = GitHubWebhookProcessor(
        pr_repo=pr_repo,
        comment_repo=comment_repo,
        project_integration_repo=int_repo,  # type: ignore[arg-type]
        client=client,
    )
    return processor, pr_repo, comment_repo


# ----------------------------------------------------------------------
# Realistic payload fixtures
# ----------------------------------------------------------------------


def _pr_payload(pr_number: int = 42) -> dict[str, Any]:
    return {
        "number": pr_number,
        "title": "Add foo",
        "body": "hi",
        "state": "open",
        "draft": False,
        "user": {"login": "alice", "avatar_url": "http://a"},
        "head": {"ref": "feature/foo"},
        "base": {"ref": "main"},
        "additions": 5,
        "deletions": 1,
        "changed_files": 2,
        "labels": [{"name": "bug", "color": "ff0000"}],
        "html_url": f"https://github.com/o/r/pull/{pr_number}",
        "created_at": "2026-01-01T00:00:00Z",
        "updated_at": "2026-01-02T00:00:00Z",
        "merged_at": None,
        "closed_at": None,
    }


def _repo_block() -> dict[str, Any]:
    return {"full_name": "o/r", "name": "r", "owner": {"login": "o"}}


# ----------------------------------------------------------------------
# Tests
# ----------------------------------------------------------------------


class TestPullRequestEvent:
    async def test_upserts_pr_for_each_linked_project(self) -> None:
        processor, pr_repo, _ = _make_processor({"o/r": ["p1", "p2"]})
        payload = {
            "action": "opened",
            "repository": _repo_block(),
            "pull_request": _pr_payload(7),
        }
        await processor.process("pull_request", payload)
        assert len(pr_repo.rows) == 2
        for (project_id, repo_full_name, pr_number), row in pr_repo.rows.items():
            assert project_id in ("p1", "p2")
            assert repo_full_name == "o/r"
            assert pr_number == 7
            assert row["state"] == "open"
            assert row["title"] == "Add foo"

    async def test_merged_state_is_derived(self) -> None:
        processor, pr_repo, _ = _make_processor({"o/r": ["p1"]})
        pr = _pr_payload()
        pr["state"] = "closed"
        pr["merged_at"] = "2026-01-05T00:00:00Z"
        payload = {
            "action": "closed",
            "repository": _repo_block(),
            "pull_request": pr,
        }
        await processor.process("pull_request", payload)
        row = next(iter(pr_repo.rows.values()))
        assert row["state"] == "merged"


class TestIssueCommentEvent:
    async def test_skips_non_pr_issue_comments(self) -> None:
        processor, pr_repo, comment_repo = _make_processor({"o/r": ["p1"]})
        payload = {
            "action": "created",
            "repository": _repo_block(),
            # `issue.pull_request` missing → plain issue, not a PR
            "issue": {"number": 99},
            "comment": {"id": 1, "body": "x"},
        }
        await processor.process("issue_comment", payload)
        assert pr_repo.rows == {}
        assert comment_repo.upserts == []

    async def test_creates_pr_and_comment_when_pr_marker_present(self) -> None:
        # Client returns the full PR when we call get_pr_status; this
        # mirrors the production path where the issue_comment payload
        # lacks the full PR (Phase 1 risk #2 — must upsert PR first).
        client = AsyncMock()
        client.get_pr_status = AsyncMock(return_value=_pr_payload(55))
        processor, pr_repo, comment_repo = _make_processor({"o/r": ["p1"]}, client=client)
        payload = {
            "action": "created",
            "repository": _repo_block(),
            "issue": {
                "number": 55,
                "pull_request": {"url": "https://api.github.com/repos/o/r/pulls/55"},
            },
            "comment": {
                "id": 1001,
                "user": {"login": "bob", "avatar_url": ""},
                "body": "lgtm",
                "html_url": "https://github.com/o/r/pull/55#c1001",
                "created_at": "2026-01-03T00:00:00Z",
                "updated_at": "2026-01-03T00:00:00Z",
            },
        }
        await processor.process("issue_comment", payload)

        # PR upserted first
        assert len(pr_repo.rows) == 1
        pr_id = next(iter(pr_repo.rows.values()))["id"]
        # Then comment, then recount
        assert comment_repo.upserts[0]["pr_id"] == pr_id
        assert comment_repo.upserts[0]["kind"] == "issue_comment"
        assert comment_repo.upserts[0]["github_comment_id"] == 1001
        assert pr_repo.recounted == [pr_id]
        client.get_pr_status.assert_awaited_once_with("o", "r", 55)

    async def test_delete_action_removes_comment(self) -> None:
        client = AsyncMock()
        client.get_pr_status = AsyncMock(return_value=_pr_payload(55))
        processor, pr_repo, comment_repo = _make_processor({"o/r": ["p1"]}, client=client)
        payload = {
            "action": "deleted",
            "repository": _repo_block(),
            "issue": {
                "number": 55,
                "pull_request": {"url": "https://api.github.com/repos/o/r/pulls/55"},
            },
            "comment": {"id": 1001},
        }
        await processor.process("issue_comment", payload)
        assert comment_repo.deletes == [(1001, "issue_comment")]
        assert comment_repo.upserts == []


class TestReviewCommentEvent:
    async def test_upserts_review_comment_with_path_and_diff_hunk(self) -> None:
        processor, pr_repo, comment_repo = _make_processor({"o/r": ["p1"]})
        payload = {
            "action": "created",
            "repository": _repo_block(),
            "pull_request": _pr_payload(7),
            "comment": {
                "id": 2002,
                "user": {"login": "carol", "avatar_url": ""},
                "body": "nit",
                "path": "src/foo.py",
                "diff_hunk": "@@ -1 +1 @@",
                "html_url": "https://github.com/o/r/pull/7#rc2002",
                "created_at": "2026-01-04T00:00:00Z",
                "updated_at": "2026-01-04T00:00:00Z",
            },
        }
        await processor.process("pull_request_review_comment", payload)
        assert len(comment_repo.upserts) == 1
        row = comment_repo.upserts[0]
        assert row["kind"] == "review_comment"
        assert row["github_comment_id"] == 2002
        assert row["path"] == "src/foo.py"
        assert row["diff_hunk"] == "@@ -1 +1 @@"
        assert pr_repo.recounted == [next(iter(pr_repo.rows.values()))["id"]]


class TestReviewEvent:
    async def test_review_lowercases_state(self) -> None:
        processor, pr_repo, comment_repo = _make_processor({"o/r": ["p1"]})
        payload = {
            "action": "submitted",
            "repository": _repo_block(),
            "pull_request": _pr_payload(7),
            "review": {
                "id": 3003,
                "user": {"login": "dave", "avatar_url": ""},
                "body": "looks good",
                "state": "APPROVED",
                "html_url": "https://github.com/o/r/pull/7#r3003",
                "submitted_at": "2026-01-05T00:00:00Z",
            },
        }
        await processor.process("pull_request_review", payload)
        assert len(comment_repo.upserts) == 1
        row = comment_repo.upserts[0]
        assert row["kind"] == "review"
        assert row["state"] == "approved"
        assert pr_repo.recounted == [next(iter(pr_repo.rows.values()))["id"]]


class TestDispatchGuards:
    async def test_unknown_event_is_noop(self) -> None:
        processor, pr_repo, comment_repo = _make_processor({"o/r": ["p1"]})
        await processor.process("push", {"repository": _repo_block()})
        assert pr_repo.rows == {}
        assert comment_repo.upserts == []

    async def test_unlinked_repo_upserts_with_null_project(self) -> None:
        """NEURA-620: webhooks for repos with no project_integrations row
        used to be silently dropped. They now upsert with
        ``project_id=None`` so the org-wide ``/repos`` page sees them.
        """
        # mapping is empty so list_projects_for_github_repo returns []
        processor, pr_repo, comment_repo = _make_processor({})
        payload = {
            "action": "opened",
            "repository": _repo_block(),
            "pull_request": _pr_payload(),
        }
        await processor.process("pull_request", payload)
        # Exactly one row, keyed by (None, "o/r", 42)
        assert list(pr_repo.rows.keys()) == [(None, "o/r", 42)]
        # No comment events on a bare pull_request payload
        assert comment_repo.upserts == []

    async def test_project_lookup_failure_falls_back_to_unlinked(self) -> None:
        """A crashing project-integrations lookup must not drop the
        webhook — we fall back to the unlinked path so the cache still
        sees the event."""

        class _BoomRepo:
            async def _execute(self, *_: Any, **__: Any) -> list[dict[str, Any]]:
                raise RuntimeError("DB went sideways")

        pr_repo = _FakePRRepo()
        comment_repo = _FakeCommentRepo()
        processor = GitHubWebhookProcessor(
            pr_repo=pr_repo,
            comment_repo=comment_repo,
            project_integration_repo=_BoomRepo(),  # type: ignore[arg-type]
        )
        await processor.process(
            "pull_request",
            {
                "action": "opened",
                "repository": _repo_block(),
                "pull_request": _pr_payload(),
            },
        )
        assert list(pr_repo.rows.keys()) == [(None, "o/r", 42)]

    async def test_missing_repository_block_is_noop(self) -> None:
        processor, pr_repo, _ = _make_processor({"o/r": ["p1"]})
        await processor.process("pull_request", {"pull_request": _pr_payload()})
        assert pr_repo.rows == {}


class TestPayloadParsing:
    """Sanity-check that the realistic payload shape we test against
    matches what GitHub actually sends — encoded as JSON round-trips."""

    async def test_payload_round_trips_as_json(self) -> None:
        payload = {
            "action": "opened",
            "repository": _repo_block(),
            "pull_request": _pr_payload(),
        }
        # Just ensures the fixtures are pure JSON (catches a stray
        # non-serializable object from a refactor).
        assert json.loads(json.dumps(payload)) == payload


@pytest.mark.parametrize(
    "event_type",
    ["pull_request", "issue_comment", "pull_request_review", "pull_request_review_comment"],
)
async def test_handled_events_set(event_type: str) -> None:
    from neura.github.webhook_processor import _HANDLED_EVENTS

    assert event_type in _HANDLED_EVENTS
