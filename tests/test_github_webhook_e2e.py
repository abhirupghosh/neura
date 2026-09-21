"""End-to-end webhook -> DB -> API integration test for the GitHub view.

Exercises the full pipeline shipped by phases 1-6 of the GitHub repo
view spec: a signed GitHub webhook delivery hits ``POST /webhook/github``,
``HMACMiddleware`` verifies it, the route schedules
:class:`GitHubWebhookProcessor` as a ``BackgroundTasks`` job, the
processor resolves the repo to a Neura project via the
``project_integrations`` row, upserts ``github_prs`` /
``github_pr_comments`` rows in an in-memory fake repo, and the
``/api/projects/{id}/prs`` + ``/api/projects/{id}/prs/{n}/comments``
endpoints surface what landed.

Scenarios covered:

1. ``pull_request`` action=opened -> PR row + API surfaces it.
2. ``issue_comment`` -> issue comment row + parent ``comment_count``
   recount + API ``issue_comments`` group.
3. ``pull_request_review_comment`` -> review comment row +
   ``review_comment_count`` recount + API ``review_comments`` group.
4. ``pull_request_review`` (state=APPROVED) -> review row (state lowered
   to ``approved``) + ``review_count`` recount + API ``reviews`` group.
5. ``pull_request`` action=closed + merged=true -> PR ``state`` flips to
   ``merged`` and ``merged_at_remote`` is populated.
6. Unrelated repo -> no rows, no errors.

The fake repos mirror the contracts used by
``tests/test_github_webhook_processor.py`` (kwarg shape, return value)
and ``tests/test_api_github.py`` (``list_by_project``, ``get``,
``list_by_pr``). Real ``recount`` SQL is exercised by
``tests/test_github_pr_repo.py``; here we re-implement count derivation
in Python so the API can observe the same denormalized fields the SQL
trigger would write.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

WEBHOOK_SECRET = "e2e-test-secret"


# ---------------------------------------------------------------------------
# Settings isolation
# ---------------------------------------------------------------------------


@pytest.fixture(autouse=True)
def _clear_settings_cache() -> None:
    """Per-test Settings cache reset — the API auth dep reads it."""
    from neura.config import get_settings

    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


# ---------------------------------------------------------------------------
# In-memory fake repos (shared by webhook processor + API)
# ---------------------------------------------------------------------------


class FakePRRepo:
    """In-memory stand-in for :class:`GitHubPRRepository`.

    Same upsert / get / list_by_project contract as the real repo, plus a
    Python ``recount`` that derives the three count columns from the
    sibling :class:`FakeCommentRepo` so the API sees post-recount values.
    """

    def __init__(self) -> None:
        self.rows: dict[tuple[str, str, int], dict[str, Any]] = {}
        # Set lazily by the conftest below — recount needs the matching
        # comment store to compute counts.
        self.comment_repo: FakeCommentRepo | None = None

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
            self.rows[key] = {
                "id": str(uuid.uuid4()),
                "project_id": project_id,
                "repo_full_name": repo_full_name,
                "pr_number": pr_number,
                "comment_count": 0,
                "review_comment_count": 0,
                "review_count": 0,
            }
        self.rows[key].update(fields)
        return dict(self.rows[key])

    async def get(
        self,
        project_id: str,
        pr_number: int,
        *,
        repo_full_name: str | None = None,
    ) -> dict[str, Any] | None:
        for (pid, repo, num), row in self.rows.items():
            if pid != project_id or num != pr_number:
                continue
            if repo_full_name is not None and repo != repo_full_name:
                continue
            return dict(row)
        return None

    async def list_by_project(
        self,
        project_id: str,
        state: str | None = None,
        *,
        before_updated_at: datetime | None = None,
        before_id: str | None = None,
        limit: int = 51,
        summary: bool = False,
    ) -> list[dict[str, Any]]:
        out = [
            dict(row)
            for (pid, _repo, _num), row in self.rows.items()
            if pid == project_id and (state is None or row.get("state") == state)
        ]
        # Mirror ``ORDER BY updated_at_remote DESC NULLS LAST``: callers
        # rely on the newest-first order for cursor pagination tests.
        out.sort(
            key=lambda r: (r.get("updated_at_remote") or "", r.get("id", "")),
            reverse=True,
        )
        if before_updated_at is not None and before_id is not None:
            out = [
                row
                for row in out
                if (
                    row.get("updated_at_remote") or "",
                    row.get("id") or "",
                )
                < (before_updated_at, before_id)
            ]
        if summary:
            out = [
                {
                    key: row.get(key)
                    for key in (
                        "id",
                        "project_id",
                        "repo_full_name",
                        "pr_number",
                        "title",
                        "state",
                        "author_login",
                        "updated_at_remote",
                        "comment_count",
                        "review_comment_count",
                        "review_count",
                    )
                }
                for row in out
            ]
        return out[:limit]

    async def recount(self, pr_id: str) -> None:
        """Recompute the three denormalized counts from the comment store."""
        comments = self.comment_repo
        if comments is None:
            return
        for row in self.rows.values():
            if row.get("id") != pr_id:
                continue
            kinds = [c["kind"] for c in comments.rows if c["pr_id"] == pr_id]
            row["comment_count"] = kinds.count("issue_comment")
            row["review_comment_count"] = kinds.count("review_comment")
            row["review_count"] = kinds.count("review")
            return


class FakeCommentRepo:
    """In-memory stand-in for :class:`GitHubPRCommentRepository`."""

    def __init__(self) -> None:
        self.rows: list[dict[str, Any]] = []

    async def upsert(
        self,
        *,
        github_comment_id: int,
        kind: str,
        pr_id: str,
        **fields: Any,
    ) -> dict[str, Any]:
        # Natural key in the real schema is
        # (pr_id, github_comment_id, kind) since migration 073 — one copy
        # per cached PR row, because one repo fans out to one github_prs
        # row per linked project.
        for row in self.rows:
            if (
                row["pr_id"] == pr_id
                and row["github_comment_id"] == github_comment_id
                and row["kind"] == kind
            ):
                row.update(fields)
                return dict(row)
        new_row = {
            "id": str(uuid.uuid4()),
            "github_comment_id": github_comment_id,
            "kind": kind,
            "pr_id": pr_id,
            **fields,
        }
        self.rows.append(new_row)
        return dict(new_row)

    async def list_by_pr(
        self,
        pr_id: str,
        *,
        kind: str | None = None,
        after_created_at: datetime | None = None,
        after_id: str | None = None,
        limit: int | None = None,
    ) -> list[dict[str, Any]]:
        rows = [
            dict(row)
            for row in self.rows
            if row["pr_id"] == pr_id and (kind is None or row["kind"] == kind)
        ]
        rows.sort(key=lambda r: (r.get("created_at") or "", r.get("id", "")))
        if after_created_at is not None and after_id is not None:
            rows = [
                row
                for row in rows
                if (
                    row.get("created_at") or "",
                    row.get("id") or "",
                )
                > (after_created_at, after_id)
            ]
        return rows[:limit] if limit is not None else rows

    async def delete(self, github_comment_id: int, kind: str) -> None:
        self.rows = [
            r
            for r in self.rows
            if not (r["github_comment_id"] == github_comment_id and r["kind"] == kind)
        ]


class FakeIntegrationRepo:
    """In-memory stand-in for :class:`ProjectIntegrationRepository`.

    Only ``_execute`` is exercised — the webhook processor calls it via
    :func:`list_projects_for_github_repo`. Pattern mirrors the fake in
    ``tests/test_github_webhook_processor.py``.
    """

    def __init__(self, mapping: dict[str, list[str]]) -> None:
        self._mapping = mapping

    async def _execute(self, query: str, args: tuple) -> list[dict[str, Any]]:
        # The query is the JSONB lookup; we ignore the SQL text and
        # consult the mapping by repo_full_name (args[1]).
        repo_full_name = args[1]
        return [{"project_id": pid} for pid in self._mapping.get(repo_full_name, [])]


@dataclass
class FakeCtx:
    """Drop-in replacement for the real ``app.state.ctx`` object.

    Only the attributes the webhook route + api_github router read are
    populated. ``project_repo`` is included so the sync trigger contract
    test would work even though we don't exercise that path here.
    """

    github_pr_repo: FakePRRepo
    github_pr_comment_repo: FakeCommentRepo
    project_integration_repo: FakeIntegrationRepo
    project_repo: Any = None
    # The route reads ``ctx.github_app_installations_repo`` /
    # ``ctx.github_app_config_repo`` via ``getattr``; leaving them unset
    # is safe — ``getattr`` returns ``None`` and the route no-ops.
    extras: dict[str, Any] = field(default_factory=dict)


# ---------------------------------------------------------------------------
# App fixture
# ---------------------------------------------------------------------------


@pytest.fixture
def app() -> FastAPI:
    """Compose webhook router + api_github routers + HMAC middleware."""
    from neura.server.api_auth import api_auth_dependency
    from neura.server.api_github import github_project_router, github_router
    from neura.server.app import router as webhook_router
    from neura.server.middleware import HMACMiddleware

    pr_repo = FakePRRepo()
    comment_repo = FakeCommentRepo()
    pr_repo.comment_repo = comment_repo  # wire the recount link

    # Two-project fan-out is the rare-but-supported case; here we keep
    # things to a single project ("p-acme") so assertions are crisp.
    int_repo = FakeIntegrationRepo({"acme/widgets": ["p-acme"]})

    application = FastAPI()
    application.include_router(webhook_router)
    application.include_router(github_project_router)
    application.include_router(github_router)
    application.add_middleware(HMACMiddleware, secret=WEBHOOK_SECRET)
    # Disable the API auth gate so the GET /api/projects/... routes
    # don't require a bearer token to read what the webhook just wrote.
    application.dependency_overrides[api_auth_dependency] = lambda: "test-token"
    application.state.ctx = FakeCtx(
        github_pr_repo=pr_repo,
        github_pr_comment_repo=comment_repo,
        project_integration_repo=int_repo,
    )
    return application


@pytest.fixture
def client(app: FastAPI) -> TestClient:
    return TestClient(app)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _sign(body: bytes) -> str:
    return "sha256=" + hmac.new(WEBHOOK_SECRET.encode(), body, hashlib.sha256).hexdigest()


def _post(
    client: TestClient,
    payload: dict[str, Any],
    event: str,
) -> Any:
    """POST a signed GitHub webhook delivery and run background tasks.

    FastAPI's ``TestClient`` (httpx + Starlette) runs ``BackgroundTasks``
    synchronously after the response is built, so the asserts below can
    inspect the fake repos immediately on return — no ``await
    asyncio.sleep(0)`` needed.
    """
    body = json.dumps(payload).encode()
    return client.post(
        "/webhook/github",
        content=body,
        headers={
            "content-type": "application/json",
            "x-github-event": event,
            "x-github-delivery": "test-delivery-id",
            "x-hub-signature-256": _sign(body),
        },
    )


def _repo_block(full_name: str = "acme/widgets") -> dict[str, Any]:
    owner, _, name = full_name.partition("/")
    return {"full_name": full_name, "name": name, "owner": {"login": owner}}


def _pr_payload(
    pr_number: int,
    *,
    state: str = "open",
    merged_at: str | None = None,
    closed_at: str | None = None,
) -> dict[str, Any]:
    return {
        "number": pr_number,
        "title": f"PR {pr_number}",
        "body": "ship it",
        "state": state,
        "draft": False,
        "user": {"login": "alice", "avatar_url": "https://a/alice.png"},
        "head": {"ref": "feature/x"},
        "base": {"ref": "main"},
        "additions": 10,
        "deletions": 2,
        "changed_files": 3,
        "labels": [{"name": "enhancement", "color": "00ff00"}],
        "html_url": f"https://github.com/acme/widgets/pull/{pr_number}",
        "created_at": "2026-01-01T00:00:00Z",
        "updated_at": "2026-01-02T00:00:00Z",
        "merged_at": merged_at,
        "closed_at": closed_at,
    }


# ---------------------------------------------------------------------------
# Scenarios
# ---------------------------------------------------------------------------


class TestGitHubWebhookE2E:
    def test_pull_request_opened_creates_pr_and_api_surfaces_it(
        self, client: TestClient, app: FastAPI
    ) -> None:
        """Scenario 1: opened PR -> DB row + API list."""
        payload = {
            "action": "opened",
            "repository": _repo_block(),
            "pull_request": _pr_payload(101),
        }
        resp = _post(client, payload, "pull_request")
        assert resp.status_code == 200

        # DB layer
        pr_repo: FakePRRepo = app.state.ctx.github_pr_repo
        assert len(pr_repo.rows) == 1
        ((_, repo_full_name, pr_number), row) = next(iter(pr_repo.rows.items()))
        assert repo_full_name == "acme/widgets"
        assert pr_number == 101
        assert row["state"] == "open"
        assert row["title"] == "PR 101"
        assert row["comment_count"] == 0

        # API layer
        api = client.get("/api/projects/p-acme/prs")
        assert api.status_code == 200
        body = api.json()
        assert len(body["prs"]) == 1
        assert body["prs"][0]["pr_number"] == 101
        assert body["prs"][0]["state"] == "open"

    def test_issue_comment_persists_and_recounts(self, client: TestClient, app: FastAPI) -> None:
        """Scenario 2: issue_comment on a PR -> comment row + count bump."""
        # Open the PR first so the issue_comment handler can attach.
        _post(
            client,
            {
                "action": "opened",
                "repository": _repo_block(),
                "pull_request": _pr_payload(101),
            },
            "pull_request",
        )

        payload = {
            "action": "created",
            "repository": _repo_block(),
            # The webhook processor only persists issue_comment when the
            # issue is marked as a PR. Without a client wired in, the
            # processor falls back to the issue dict for PR enrichment,
            # so it needs ``number`` populated.
            "issue": {
                "number": 101,
                "pull_request": {"url": "https://api.github.com/repos/acme/widgets/pulls/101"},
            },
            "comment": {
                "id": 9001,
                "user": {"login": "bob", "avatar_url": "https://a/bob.png"},
                "body": "lgtm",
                "html_url": "https://github.com/acme/widgets/pull/101#c9001",
                "created_at": "2026-01-03T00:00:00Z",
                "updated_at": "2026-01-03T00:00:00Z",
            },
        }
        resp = _post(client, payload, "issue_comment")
        assert resp.status_code == 200

        comment_repo: FakeCommentRepo = app.state.ctx.github_pr_comment_repo
        assert len(comment_repo.rows) == 1
        assert comment_repo.rows[0]["kind"] == "issue_comment"
        assert comment_repo.rows[0]["github_comment_id"] == 9001
        assert comment_repo.rows[0]["body"] == "lgtm"

        # Recount fired: parent ``comment_count`` reflects the new row.
        pr_repo: FakePRRepo = app.state.ctx.github_pr_repo
        ((_, _, _), pr_row) = next(iter(pr_repo.rows.items()))
        assert pr_row["comment_count"] == 1
        assert pr_row["review_comment_count"] == 0
        assert pr_row["review_count"] == 0

        # API surfaces the comment under ``issue_comments``.
        api = client.get("/api/projects/p-acme/prs/101/comments")
        assert api.status_code == 200
        body = api.json()
        assert len(body["issue_comments"]) == 1
        assert body["issue_comments"][0]["body"] == "lgtm"
        assert body["review_comments"] == []
        assert body["reviews"] == []

    def test_review_comment_persists_and_recounts(self, client: TestClient, app: FastAPI) -> None:
        """Scenario 3: pull_request_review_comment -> review_comment row + count."""
        _post(
            client,
            {
                "action": "opened",
                "repository": _repo_block(),
                "pull_request": _pr_payload(101),
            },
            "pull_request",
        )

        payload = {
            "action": "created",
            "repository": _repo_block(),
            "pull_request": _pr_payload(101),
            "comment": {
                "id": 7777,
                "user": {"login": "carol", "avatar_url": ""},
                "body": "nit: rename this",
                "path": "src/widget.py",
                "diff_hunk": "@@ -1,3 +1,3 @@",
                "html_url": "https://github.com/acme/widgets/pull/101#rc7777",
                "created_at": "2026-01-04T00:00:00Z",
                "updated_at": "2026-01-04T00:00:00Z",
            },
        }
        resp = _post(client, payload, "pull_request_review_comment")
        assert resp.status_code == 200

        comment_repo: FakeCommentRepo = app.state.ctx.github_pr_comment_repo
        review_comment_rows = [r for r in comment_repo.rows if r["kind"] == "review_comment"]
        assert len(review_comment_rows) == 1
        row = review_comment_rows[0]
        assert row["github_comment_id"] == 7777
        assert row["path"] == "src/widget.py"
        assert row["diff_hunk"] == "@@ -1,3 +1,3 @@"

        pr_repo: FakePRRepo = app.state.ctx.github_pr_repo
        pr_row = next(iter(pr_repo.rows.values()))
        assert pr_row["review_comment_count"] == 1

        api = client.get("/api/projects/p-acme/prs/101/comments")
        body = api.json()
        assert len(body["review_comments"]) == 1
        assert body["review_comments"][0]["path"] == "src/widget.py"

    def test_ai_reviewer_inline_comment_carries_mining_columns(
        self, client: TestClient, app: FastAPI
    ) -> None:
        """Project 031: a greptile-apps[bot] inline comment lands classified.

        The webhook processor does no field plumbing of its own — it
        delegates to ``_map_review_comment_fields`` — so this asserts the
        corpus columns survive the full HTTP -> processor -> repo path.
        """
        _post(
            client,
            {
                "action": "opened",
                "repository": _repo_block(),
                "pull_request": _pr_payload(101),
            },
            "pull_request",
        )

        payload = {
            "action": "created",
            "repository": _repo_block(),
            "pull_request": _pr_payload(101),
            "comment": {
                "id": 8888,
                "user": {
                    "login": "greptile-apps[bot]",
                    "avatar_url": "https://a/greptile.png",
                    "type": "Bot",
                },
                "body": "This swallows the exception silently.",
                "path": "src/neura/github/sync.py",
                "diff_hunk": "@@ -300,6 +300,6 @@",
                "line": 312,
                "original_line": 310,
                "side": "RIGHT",
                "commit_id": "c0ffee1",
                "original_commit_id": "c0ffee0",
                "pull_request_review_id": 424242,
                "in_reply_to_id": 7777,
                "reactions": {"url": "https://x", "total_count": 1, "+1": 1},
                "html_url": "https://github.com/acme/widgets/pull/101#rc8888",
                "created_at": "2026-01-04T00:00:00Z",
                "updated_at": "2026-01-04T00:00:00Z",
            },
        }
        resp = _post(client, payload, "pull_request_review_comment")
        assert resp.status_code == 200

        comment_repo: FakeCommentRepo = app.state.ctx.github_pr_comment_repo
        row = next(r for r in comment_repo.rows if r["github_comment_id"] == 8888)
        assert row["reviewer_kind"] == "ai_reviewer"
        assert row["is_bot"] is True
        assert row["author_type"] == "Bot"
        assert row["line"] == 312
        assert row["original_line"] == 310
        assert row["side"] == "RIGHT"
        assert row["commit_id"] == "c0ffee1"
        assert row["pull_request_review_id"] == 424242
        assert row["in_reply_to_id"] == 7777
        assert row["reactions_json"] == {"total_count": 1, "+1": 1}
        # timestamptz columns must be datetimes, not GitHub's ISO strings.
        assert isinstance(row["created_at_remote"], datetime)

        # The HTTP payload is unchanged: no mining column leaks out.
        body = client.get("/api/projects/p-acme/prs/101/comments").json()
        surfaced = body["review_comments"][0]
        assert "reviewer_kind" not in surfaced
        assert "line" not in surfaced

    def test_human_issue_comment_fixture_classifies_as_human(
        self, client: TestClient, app: FastAPI
    ) -> None:
        """The canonical ``github_pr_comment.json`` fixture is human feedback."""
        fixture = json.loads(
            (Path(__file__).parent / "fixtures" / "github_pr_comment.json").read_text()
        )
        # Re-point the fixture at the repo this app's project is wired to.
        fixture["repository"] = _repo_block()

        resp = _post(client, fixture, "issue_comment")
        assert resp.status_code == 200

        comment_repo: FakeCommentRepo = app.state.ctx.github_pr_comment_repo
        row = next(r for r in comment_repo.rows if r["github_comment_id"] == 12345678)
        assert row["reviewer_kind"] == "human"
        assert row["is_bot"] is False
        # The fixture omits `type` entirely — the login alone must carry it.
        assert row["author_type"] is None
        assert isinstance(row["created_at_remote"], datetime)
        # No `updated_at` in the fixture -> nothing to call an edit.
        assert row["updated_at_remote"] is None
        assert row["edited_at"] is None

    def test_review_submitted_persists_and_lowercases_state(
        self, client: TestClient, app: FastAPI
    ) -> None:
        """Scenario 4: pull_request_review APPROVED -> review row + count."""
        _post(
            client,
            {
                "action": "opened",
                "repository": _repo_block(),
                "pull_request": _pr_payload(101),
            },
            "pull_request",
        )

        payload = {
            "action": "submitted",
            "repository": _repo_block(),
            "pull_request": _pr_payload(101),
            "review": {
                "id": 5555,
                "user": {"login": "dave", "avatar_url": ""},
                "body": "ship it",
                # GitHub sends APPROVED — processor lowercases.
                "state": "APPROVED",
                "html_url": "https://github.com/acme/widgets/pull/101#r5555",
                "submitted_at": "2026-01-05T00:00:00Z",
            },
        }
        resp = _post(client, payload, "pull_request_review")
        assert resp.status_code == 200

        comment_repo: FakeCommentRepo = app.state.ctx.github_pr_comment_repo
        review_rows = [r for r in comment_repo.rows if r["kind"] == "review"]
        assert len(review_rows) == 1
        assert review_rows[0]["state"] == "approved"
        assert review_rows[0]["github_comment_id"] == 5555

        pr_repo: FakePRRepo = app.state.ctx.github_pr_repo
        pr_row = next(iter(pr_repo.rows.values()))
        assert pr_row["review_count"] == 1

        api = client.get("/api/projects/p-acme/prs/101/comments")
        body = api.json()
        assert len(body["reviews"]) == 1
        assert body["reviews"][0]["state"] == "approved"

    def test_pull_request_closed_with_merged_flips_state_to_merged(
        self, client: TestClient, app: FastAPI
    ) -> None:
        """Scenario 5: closed+merged -> state='merged', merged_at_remote set."""
        # Open the PR first to create the row.
        _post(
            client,
            {
                "action": "opened",
                "repository": _repo_block(),
                "pull_request": _pr_payload(101),
            },
            "pull_request",
        )

        # Now close it as merged. The processor derives ``state="merged"``
        # from ``merged_at`` being non-null even though GitHub sends
        # ``state="closed"`` on the payload.
        merged_at = "2026-01-06T12:00:00Z"
        payload = {
            "action": "closed",
            "repository": _repo_block(),
            "pull_request": _pr_payload(
                101, state="closed", merged_at=merged_at, closed_at=merged_at
            ),
        }
        resp = _post(client, payload, "pull_request")
        assert resp.status_code == 200

        pr_repo: FakePRRepo = app.state.ctx.github_pr_repo
        pr_row = next(iter(pr_repo.rows.values()))
        assert pr_row["state"] == "merged"
        # NEURA-621: _map_pr_fields parses the *_remote columns into aware
        # datetimes (asyncpg rejects raw ISO strings on the timestamptz cols).
        expected = datetime(2026, 1, 6, 12, 0, tzinfo=UTC)
        assert pr_row["merged_at_remote"] == expected
        assert pr_row["closed_at_remote"] == expected

        # API still returns it under state=all and under state=merged.
        api_all = client.get("/api/projects/p-acme/prs?state=all").json()
        assert len(api_all["prs"]) == 1
        assert api_all["prs"][0]["state"] == "merged"

        api_merged = client.get("/api/projects/p-acme/prs?state=merged").json()
        assert len(api_merged["prs"]) == 1

    def test_unlinked_repo_cached_with_null_project(self, client: TestClient, app: FastAPI) -> None:
        """Scenario 6 (NEURA-620): a PR event for a repo with no
        project_integrations row is now cached with ``project_id=None``
        instead of being dropped, so the org-wide ``/repos`` page sees
        it. The per-project PR list stays empty because the PR is not
        linked to any project.
        """
        payload = {
            "action": "opened",
            "repository": _repo_block("someoneelse/repo"),
            "pull_request": _pr_payload(42),
        }
        resp = _post(client, payload, "pull_request")
        # The route always returns 200 — fan-out + processor scheduling
        # never fail loudly. The check is on the side effects.
        assert resp.status_code == 200

        pr_repo: FakePRRepo = app.state.ctx.github_pr_repo
        comment_repo: FakeCommentRepo = app.state.ctx.github_pr_comment_repo
        # One unlinked cache row keyed by (None, repo, pr_number).
        assert list(pr_repo.rows.keys()) == [(None, "someoneelse/repo", 42)]
        # No comments on a bare pull_request payload.
        assert comment_repo.rows == []

        # The linked project's PR list is still empty — this PR isn't
        # attached to p-acme.
        api = client.get("/api/projects/p-acme/prs").json()
        assert api["prs"] == []
        assert api["next_cursor"] is None

    def test_full_lifecycle_recounts_all_three_kinds(
        self, client: TestClient, app: FastAPI
    ) -> None:
        """End-to-end: open + 1 of each comment kind, then API returns all three counts.

        Guards against a regression where the three count columns share
        a code path and one accidentally gets wired to the wrong kind.
        """
        # Open
        _post(
            client,
            {
                "action": "opened",
                "repository": _repo_block(),
                "pull_request": _pr_payload(202),
            },
            "pull_request",
        )
        # Issue comment
        _post(
            client,
            {
                "action": "created",
                "repository": _repo_block(),
                "issue": {
                    "number": 202,
                    "pull_request": {"url": "x"},
                },
                "comment": {
                    "id": 1,
                    "user": {"login": "a"},
                    "body": "hi",
                    "html_url": "",
                    "created_at": "2026-01-03T00:00:00Z",
                    "updated_at": "2026-01-03T00:00:00Z",
                },
            },
            "issue_comment",
        )
        # Review comment
        _post(
            client,
            {
                "action": "created",
                "repository": _repo_block(),
                "pull_request": _pr_payload(202),
                "comment": {
                    "id": 2,
                    "user": {"login": "b"},
                    "body": "nit",
                    "path": "x.py",
                    "diff_hunk": "@@",
                    "html_url": "",
                    "created_at": "2026-01-04T00:00:00Z",
                    "updated_at": "2026-01-04T00:00:00Z",
                },
            },
            "pull_request_review_comment",
        )
        # Review
        _post(
            client,
            {
                "action": "submitted",
                "repository": _repo_block(),
                "pull_request": _pr_payload(202),
                "review": {
                    "id": 3,
                    "user": {"login": "c"},
                    "body": "",
                    "state": "COMMENTED",
                    "html_url": "",
                    "submitted_at": "2026-01-05T00:00:00Z",
                },
            },
            "pull_request_review",
        )

        api = client.get("/api/projects/p-acme/prs/202").json()
        assert api["comment_count"] == 1
        assert api["review_comment_count"] == 1
        assert api["review_count"] == 1

        comments = client.get("/api/projects/p-acme/prs/202/comments").json()
        assert len(comments["issue_comments"]) == 1
        assert len(comments["review_comments"]) == 1
        assert len(comments["reviews"]) == 1
        assert comments["reviews"][0]["state"] == "commented"


class TestMultiProjectFanOut:
    """One repo linked to two projects must not steal comments from itself.

    ``github_prs`` is keyed ``(project_id, repo_full_name, pr_number)``
    precisely so one repo can fan out to several projects, and every
    comment handler loops over those PR rows. While
    ``github_pr_comments`` was keyed globally on
    ``(github_comment_id, kind)`` the upsert's ``ON CONFLICT`` moved the
    one comment row to the last ``pr_id`` in the loop — *after* the
    earlier projects had already recounted. Project A was left rendering
    a non-zero comment badge over an empty thread, and it compounded with
    every new comment.

    The bug is as old as migration 040, but it was unreachable: every
    comment upsert died on a ``DataError`` binding an ISO string into a
    ``timestamptz``, so the table was structurally empty. Fixing that
    binding is what made this live.
    """

    @pytest.fixture
    def app(self) -> FastAPI:
        from neura.server.api_auth import api_auth_dependency
        from neura.server.api_github import github_project_router, github_router
        from neura.server.app import router as webhook_router
        from neura.server.middleware import HMACMiddleware

        pr_repo = FakePRRepo()
        comment_repo = FakeCommentRepo()
        pr_repo.comment_repo = comment_repo
        int_repo = FakeIntegrationRepo({"acme/widgets": ["p-one", "p-two"]})

        application = FastAPI()
        application.include_router(webhook_router)
        application.include_router(github_project_router)
        application.include_router(github_router)
        application.add_middleware(HMACMiddleware, secret=WEBHOOK_SECRET)
        application.dependency_overrides[api_auth_dependency] = lambda: "test-token"
        application.state.ctx = FakeCtx(
            github_pr_repo=pr_repo,
            github_pr_comment_repo=comment_repo,
            project_integration_repo=int_repo,
        )
        return application

    @pytest.fixture
    def client(self, app: FastAPI) -> TestClient:
        return TestClient(app)

    def test_both_projects_see_the_review_comment(self, client: TestClient, app: FastAPI) -> None:
        _post(
            client,
            {
                "action": "opened",
                "repository": _repo_block(),
                "pull_request": _pr_payload(101),
            },
            "pull_request",
        )
        _post(
            client,
            {
                "action": "created",
                "repository": _repo_block(),
                "pull_request": _pr_payload(101),
                "comment": {
                    "id": 7777,
                    "user": {"login": "carol", "avatar_url": ""},
                    "body": "nit: rename this",
                    "path": "src/widget.py",
                    "html_url": "https://github.com/acme/widgets/pull/101#rc7777",
                    "created_at": "2026-01-04T00:00:00Z",
                    "updated_at": "2026-01-04T00:00:00Z",
                },
            },
            "pull_request_review_comment",
        )

        pr_repo: FakePRRepo = app.state.ctx.github_pr_repo
        assert len(pr_repo.rows) == 2, "one github_prs row per linked project"

        for project_id in ("p-one", "p-two"):
            listed = client.get(f"/api/projects/{project_id}/prs").json()
            summary = listed["prs"][0]
            comments = client.get(f"/api/projects/{project_id}/prs/101/comments").json()
            # The count the badge renders and the list the thread renders
            # have to agree — for *both* projects, not just the last one
            # the webhook handler happened to write.
            assert summary["review_comment_count"] == 1, project_id
            assert len(comments["review_comments"]) == 1, project_id
            assert comments["review_comments"][0]["github_comment_id"] == 7777

    def test_issue_comment_deletion_clears_both_projects(
        self, client: TestClient, app: FastAPI
    ) -> None:
        """A comment deleted on GitHub is gone for every linked project."""
        issue_block = {
            "number": 101,
            "title": "PR 101",
            "pull_request": {"url": "https://api.github.com/repos/acme/widgets/pulls/101"},
            "user": {"login": "alice", "avatar_url": ""},
            "state": "open",
            "created_at": "2026-01-01T00:00:00Z",
            "updated_at": "2026-01-02T00:00:00Z",
        }
        comment = {
            "id": 8888,
            "user": {"login": "bob", "avatar_url": ""},
            "body": "LGTM",
            "html_url": "https://github.com/acme/widgets/pull/101#ic8888",
            "created_at": "2026-01-03T00:00:00Z",
            "updated_at": "2026-01-03T00:00:00Z",
        }
        _post(
            client,
            {
                "action": "created",
                "repository": _repo_block(),
                "issue": issue_block,
                "comment": comment,
            },
            "issue_comment",
        )
        comment_repo: FakeCommentRepo = app.state.ctx.github_pr_comment_repo
        assert len(comment_repo.rows) == 2, "one copy per linked project's PR row"

        _post(
            client,
            {
                "action": "deleted",
                "repository": _repo_block(),
                "issue": issue_block,
                "comment": comment,
            },
            "issue_comment",
        )
        assert comment_repo.rows == []
        for project_id in ("p-one", "p-two"):
            comments = client.get(f"/api/projects/{project_id}/prs/101/comments").json()
            assert comments["issue_comments"] == [], project_id
