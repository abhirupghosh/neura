"""Tests for the review panel read route (``neura.server.api_reviews_panel``).

Auth runs for real (only ``UserRepository.get_by_api_token`` is stubbed);
storage is in-memory stand-ins for the review repository and jobs reader.
"""

from __future__ import annotations

from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any
from unittest.mock import patch

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from neura.server.api_auth import get_rate_limiter, get_read_rate_limiter
from neura.server.api_reviews_panel import (
    ReviewJobsReader,
    build_panel,
    explanation_for,
    pick_latest_run,
    reviews_panel_router,
)

_SHARED = "shared-api-token"
_VIEWER = "viewer-personal-token"
_INACTIVE = "inactive-personal-token"
_T0 = datetime(2026, 10, 31, 10, 0, tzinfo=UTC)
_REPO = "abhirupghosh/neura-review-e2e"
_HEAD = "a" * 40
_FIX = "b" * 40


def _run(**over: Any) -> dict[str, Any]:
    base = {
        "id": "run-1",
        "repo": _REPO,
        "pr_number": 7,
        "status": "completed",
        "status_reason": None,
        "head_sha": _HEAD,
        "base_sha": "c" * 40,
        "confidence_score": 4,
        "runner": "claude",
        "model": "opus",
        "mode": "full",
        "trigger": "opened",
        "summary_md": "Two findings.",
        "findings_count": 2,
        "files_total": 3,
        "files_reviewed": 3,
        "created_at": _T0,
    }
    return {**base, **over}


def _finding(fid: str, fp: str, **over: Any) -> dict[str, Any]:
    base = {
        "id": fid,
        "fingerprint": fp,
        "severity": "P1",
        "category": "logic",
        "title": f"Title {fid}",
        "body": f"Body of {fid}",
        "status": "open",
        "status_source": "review_run",
        "status_reason": None,
        "blocking": True,
        "path": "pkg/core.py",
        "start_line": 10,
        "end_line": 12,
        "github_comment_id": None,
    }
    return {**base, **over}


class _FakeRepo:
    def __init__(self, runs, findings, events) -> None:
        self.runs, self.findings, self.events = runs, findings, events
        self.calls: list[tuple[str, Any]] = []

    async def list_runs(self, *, repo, pr_number, tenant_id, limit=100):
        self.calls.append(("runs", (repo, pr_number, tenant_id)))
        return list(self.runs)

    async def list_findings(self, *, repo, pr_number, tenant_id):
        return list(self.findings)

    async def list_finding_events(self, finding_ids, *, tenant_id):
        return [e for e in self.events if e["finding_id"] in finding_ids]


class _FakeJobs:
    def __init__(self, jobs) -> None:
        self.jobs = jobs

    async def list_jobs(self, *, repo, pr_number, tenant_id):
        return list(self.jobs)


def _client(repo, jobs=(), *, token: str | None = _VIEWER) -> TestClient:
    app = FastAPI()
    app.include_router(reviews_panel_router)
    app.state.ctx = SimpleNamespace(
        review_repo=repo, review_jobs_reader=_FakeJobs(list(jobs)), db_pool=object()
    )
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    return TestClient(app, headers=headers)


@pytest.fixture(autouse=True)
def _auth():
    get_rate_limiter().reset()
    get_read_rate_limiter().reset()
    users = {
        _VIEWER: SimpleNamespace(id="v-1", role="viewer", is_active=True, email="v@x"),
        _INACTIVE: SimpleNamespace(id="i-1", role="viewer", is_active=False, email="i@x"),
    }

    async def _by_token(self, token: str):
        return users.get(token)

    with (
        patch("neura.server.api_auth._get_api_auth_token", return_value=_SHARED),
        patch("neura.db.repositories.user_repo.UserRepository.get_by_api_token", _by_token),
    ):
        yield


_URL = "/api/reviews/panel/abhirupghosh/neura-review-e2e/7"


@pytest.mark.parametrize(
    ("token", "status"),
    [(None, 401), ("wrong", 401), (_SHARED, 401), (_INACTIVE, 403)],
)
def test_panel_requires_an_active_user(token: str | None, status: int) -> None:
    repo = _FakeRepo([_run()], [], [])
    assert _client(repo, token=token).get(_URL).status_code == status
    assert repo.calls == []


def test_panel_rejects_bad_path() -> None:
    client = _client(_FakeRepo([], [], []))
    assert client.get("/api/reviews/panel/a b/c/1").status_code in (404, 422)
    assert client.get("/api/reviews/panel/a/c/0").status_code == 422


def test_empty_pr_returns_nulls() -> None:
    body = _client(_FakeRepo([], [], [])).get(_URL).json()
    assert body == {"repo": _REPO, "pr_number": 7, "run": None, "findings": [], "jobs": []}


def test_full_panel_shape() -> None:
    f1 = _finding("f1", "0123456789abcdef", github_comment_id=555)
    f2 = _finding(
        "f2",
        "fedcba9876543210",
        status="fixed",
        status_source="verifier_recheck",
        resolved_by_bot_sha=_FIX,
    )
    events = [
        {"finding_id": "f1", "seq": 0, "event": "created", "payload": {}, "created_at": _T0},
        {
            "finding_id": "f1",
            "seq": 1,
            "event": "explanation",
            "actor": "neura[bot]",
            "payload": {"explanation_md": "old"},
            "created_at": _T0,
        },
        {
            "finding_id": "f1",
            "seq": 2,
            "event": "explanation",
            "payload": '{"explanation_md": "**new** explanation"}',
            "created_at": _T0,
        },
        {"finding_id": "f2", "seq": 0, "event": "fixed", "payload": {"sha": _FIX}},
    ]
    jobs = [
        {
            "id": "j2",
            "kind": "recheck",
            "status": "succeeded",
            "status_reason": None,
            "head_sha": _FIX,
            "run_id": "run-1",
            "usage": None,
            "created_at": _T0,
        },
        {
            "id": "j1",
            "kind": "review",
            "status": "succeeded",
            "status_reason": None,
            "head_sha": _HEAD,
            "run_id": "run-1",
            "usage": {"tokens_in": 1000, "tokens_out": 200, "turns": 9},
            "created_at": _T0,
        },
    ]
    repo = _FakeRepo([_run()], [f1, f2], events)
    body = _client(repo, jobs).get(_URL).json()

    assert repo.calls[0][1][0] == _REPO  # lowercased full name
    assert body["run"]["score"] == 4
    assert body["run"]["usage"] == {"tokens_in": 1000, "tokens_out": 200, "turns": 9}
    first, second = body["findings"]
    assert first["github_comment_url"] == (f"https://github.com/{_REPO}/pull/7#discussion_r555")
    assert first["explanation_md"] == "**new** explanation"
    assert first["explanation_is_fallback"] is False
    assert [e["seq"] for e in first["events"]] == [0, 1, 2]
    assert second["status"] == "fixed"
    assert second["status_source"] == "verifier_recheck"
    assert second["resolved_by_bot_sha"] == _FIX
    assert second["explanation_md"] == "Body of f2"
    assert second["explanation_is_fallback"] is True
    assert second["github_comment_url"] is None
    assert [(j["kind"], j["status"]) for j in body["jobs"]] == [
        ("recheck", "succeeded"),
        ("review", "succeeded"),
    ]


def test_pick_latest_run_skips_superseded() -> None:
    runs = [_run(id="r3", status="superseded"), _run(id="r2", status="queued"), _run(id="r1")]
    assert pick_latest_run(runs)["id"] == "r2"
    assert pick_latest_run([_run(id="r9", status="superseded")])["id"] == "r9"
    assert pick_latest_run([]) is None


def test_explanation_ignores_blank_and_other_events() -> None:
    f = _finding("f", "0" * 16)
    events = [
        {"seq": 3, "event": "explanation", "payload": {"explanation_md": "  "}},
        {"seq": 4, "event": "disputed", "payload": {"explanation_md": "nope"}},
        {"seq": 1, "event": "explanation", "payload": {"body_md": "via body_md"}},
    ]
    assert explanation_for(f, events) == ("via body_md", False)
    assert explanation_for(f, []) == ("Body of f", True)


def test_build_panel_handles_queued_run_without_jobs() -> None:
    panel = build_panel(
        repo=_REPO,
        pr_number=7,
        runs=[_run(status="queued", confidence_score=None, runner=None, summary_md=None)],
        findings=[],
        events=[],
        jobs=[],
    )
    assert panel.run is not None
    assert panel.run.status == "queued"
    assert panel.run.score is None
    assert panel.run.usage is None


async def test_jobs_reader_tolerates_missing_table() -> None:
    import asyncpg

    class _Conn:
        def transaction(self):
            return _Ctx()

        async def execute(self, *a, **k):
            return None

        async def fetch(self, *a, **k):
            raise asyncpg.exceptions.UndefinedTableError("review_jobs")

    class _Ctx:
        async def __aenter__(self):
            return _Conn()

        async def __aexit__(self, *exc):
            return False

    class _Pool:
        def acquire(self):
            return _Ctx()

    with patch("neura.server.api_reviews_panel.tenant_scope") as scope:
        scope.return_value = _Ctx()
        reader = ReviewJobsReader(SimpleNamespace(pool=_Pool()))
        assert await reader.list_jobs(repo=_REPO, pr_number=7, tenant_id="t") == []


def test_panel_router_is_mounted_in_main() -> None:
    """The panel must be wired into the shipped app, not only a test app.

    Checked on the source because ``create_app()`` needs full Settings env.
    """
    import ast
    from pathlib import Path

    main_py = Path(__file__).resolve().parents[1] / "src" / "neura" / "main.py"
    tree = ast.parse(main_py.read_text())
    included = {
        node.args[0].id
        for node in ast.walk(tree)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr == "include_router"
        and node.args
        and isinstance(node.args[0], ast.Name)
    }
    assert "reviews_panel_router" in included
