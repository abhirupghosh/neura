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
    def __init__(self, runs, findings, events, *, replies=(), pr_meta=None, inbox=((), 0)) -> None:
        self.runs, self.findings, self.events = runs, findings, events
        self.replies, self.pr_meta = list(replies), pr_meta
        self.inbox_rows, self.inbox_total = list(inbox[0]), inbox[1]
        self.calls: list[tuple[str, Any]] = []

    async def list_runs(self, *, repo, pr_number, tenant_id, limit=100):
        self.calls.append(("runs", (repo, pr_number, tenant_id)))
        return list(self.runs)

    async def list_findings(self, *, repo, pr_number, tenant_id):
        return list(self.findings)

    async def list_finding_events(self, finding_ids, *, tenant_id):
        return [e for e in self.events if e["finding_id"] in finding_ids]

    async def list_finding_replies(self, *, repo, pr_number, tenant_id):
        self.calls.append(("replies", (repo, pr_number, tenant_id)))
        return list(self.replies)

    async def get_pr_meta(self, *, repo, pr_number, tenant_id):
        return self.pr_meta

    async def list_inbox(self, filters, *, tenant_id):
        self.calls.append(("inbox", (filters, tenant_id)))
        return list(self.inbox_rows), self.inbox_total


class _FakeJobs:
    def __init__(self, jobs) -> None:
        self.jobs = jobs

    async def list_jobs(self, *, repo, pr_number, tenant_id):
        return list(self.jobs)


class _FakeBackfill:
    def __init__(self) -> None:
        self.scheduled: list[tuple[str, int]] = []

    def schedule(self, repo: str, pr_number: int) -> bool:
        self.scheduled.append((repo, pr_number))
        return True


def _client(
    repo,
    jobs=(),
    *,
    token: str | None = _VIEWER,
    backfill: _FakeBackfill | None = None,
    sessions=None,
    users=None,
) -> TestClient:
    app = FastAPI()
    app.include_router(reviews_panel_router)
    app.state.ctx = SimpleNamespace(
        review_repo=repo,
        review_jobs_reader=_FakeJobs(list(jobs)),
        db_pool=object(),
        review_pr_backfill=backfill,
        telemetry_session_repo=sessions,
        user_repo=users,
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
    assert body == {
        "repo": _REPO,
        "pr_number": 7,
        "run": None,
        "findings": [],
        "jobs": [],
        "pr": None,
        "review_count": 0,
        "narrative": None,
        "narrative_status": "unavailable",
    }


def test_full_panel_shape() -> None:
    f1 = _finding("f1", "0123456789abcdef", github_comment_id=555, last_seen_head_sha=_HEAD)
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
    assert first["anchor_head_sha"] == _HEAD
    assert second["anchor_head_sha"] is None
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


# ------------------------------------------------- widened finding + PR metadata


def _full_finding(fid: str, fp: str, **over: Any) -> dict[str, Any]:
    return _finding(
        fid,
        fp,
        side="RIGHT",
        existing_code="def parse(x):\n    return x.y",
        evidence=[{"kind": "code", "path": "pkg/core.py", "start_line": 3, "quote": "x.y"}],
        fix_prompt="Guard x before reading x.y in pkg/core.py:10.",
        suggestion="    return x.y if x else None",
        confidence=75,
        claims_to_check='[{"kind": "grep-absent", "args": [{"name": "pattern", "value": "x.y"}]}]',
        taxonomy_class="null-handling",
        verification="verified",
        **over,
    )


def test_panel_returns_the_full_finding_report() -> None:
    f1 = _full_finding("f1", "0123456789abcdef")
    repo = _FakeRepo([_run()], [f1], [])
    finding = _client(repo).get(_URL).json()["findings"][0]
    assert finding["side"] == "RIGHT"
    assert finding["body"] == "Body of f1"
    assert finding["existing_code"].startswith("def parse")
    assert finding["evidence"][0]["kind"] == "code"
    assert finding["fix_prompt"].startswith("Guard x")
    assert finding["suggestion"] == "    return x.y if x else None"
    assert finding["confidence"] == 75
    assert finding["claims_to_check"] == [
        {"kind": "grep-absent", "args": [{"name": "pattern", "value": "x.y"}]}
    ]
    assert finding["taxonomy_class"] == "null-handling"
    assert finding["verification"] == "verified"
    assert finding["replies"] == []


def test_older_rows_without_report_columns_still_render() -> None:
    body = _client(_FakeRepo([_run()], [_finding("f1", "0" * 16)], [])).get(_URL).json()
    finding = body["findings"][0]
    assert finding["evidence"] == [] and finding["claims_to_check"] == []
    assert finding["fix_prompt"] == "" and finding["confidence"] is None
    assert finding["side"] is None


def test_replies_attach_by_finding_comment_and_thread() -> None:
    f1 = _finding("f1", "1" * 16, github_comment_id=555)
    f2 = _finding("f2", "2" * 16, github_thread_id="PRRT_2")
    f3 = _finding("f3", "3" * 16)
    replies = [
        {
            "id": "i3",
            "kind": "thread_reply",
            "finding_id": None,
            "in_reply_to_id": 555,
            "actor_login": "dev",
            "actor_is_bot": False,
            "actor_is_pr_author": True,
            "body": "Fixed in abc1234.",
            "head_sha": _FIX,
            "github_comment_id": 901,
            "created_at": datetime(2026, 11, 1, tzinfo=UTC),
        },
        {
            "id": "i1",
            "kind": "thread_reply",
            "finding_id": "f1",
            "actor_login": "dev",
            "body": "Looking.",
            "created_at": _T0,
        },
        {
            "id": "i2",
            "kind": "mention",
            "github_thread_id": "PRRT_2",
            "actor_login": "lead",
            "body": "@bot why?",
            "created_at": _T0,
        },
        {"id": "i9", "kind": "thread_reply", "in_reply_to_id": 999, "body": "orphan"},
    ]
    repo = _FakeRepo([_run()], [f1, f2, f3], [], replies=replies)
    findings = {f["id"]: f for f in _client(repo).get(_URL).json()["findings"]}
    assert [r["id"] for r in findings["f1"]["replies"]] == ["i1", "i3"]
    fixed = findings["f1"]["replies"][1]
    assert fixed["author"] == "dev" and fixed["author_is_pr_author"] is True
    assert fixed["head_sha"] == _FIX and fixed["github_comment_id"] == 901
    assert [r["id"] for r in findings["f2"]["replies"]] == ["i2"]
    assert findings["f3"]["replies"] == []


def test_panel_carries_pr_metadata_and_review_count() -> None:
    runs = [
        _run(id="r3", status="queued"),
        _run(id="r2", status="completed"),
        _run(id="r1", status="degraded"),
        _run(id="r0", status="superseded"),
    ]
    meta = {
        "title": "feat: inbox",
        "body": "## Summary\nAdds the inbox.",
        "author_login": "dev",
        "head_branch": "feat/inbox",
        "base_branch": "main",
        "state": "closed",
        "draft": False,
        "additions": 120,
        "deletions": 4,
        "url": "https://github.com/abhirupghosh/neura-review-e2e/pull/7",
        "merged_at_remote": _T0,
        "updated_at_remote": _T0,
    }
    body = _client(_FakeRepo(runs, [], [], pr_meta=meta)).get(_URL).json()
    assert body["review_count"] == 2
    assert body["pr"]["title"] == "feat: inbox"
    assert body["pr"]["body"].startswith("## Summary")
    assert body["pr"]["state"] == "merged"
    assert (body["pr"]["additions"], body["pr"]["deletions"]) == (120, 4)
    assert body["pr"]["head_branch"] == "feat/inbox"


# ------------------------------------------------------------------- inbox route

_INBOX = "/api/reviews/inbox"


def _inbox_row(**over: Any) -> dict[str, Any]:
    base = {
        "repo": _REPO,
        "pr_number": 7,
        "run_id": "run-1",
        "run_status": "completed",
        "run_status_reason": None,
        "confidence_score": 3,
        "head_sha": _HEAD,
        "base_ref": "main",
        "run_created_at": _T0,
        "run_updated_at": _T0,
        "review_count": 5,
        "open_p0": 0,
        "open_p1": 6,
        "open_p2": 1,
        "open_p3": 0,
        "open_total": 7,
        "blocking_open": 6,
        "job_active": False,
        "title": "feat(email): IMAP poller",
        "author_login": "dev",
        "head_branch": "feat/imap",
        "base_branch": None,
        "draft": False,
        "additions": 3324,
        "deletions": 56,
        "url": None,
        "pr_state": "open",
        "activity_at": _T0,
        "total_count": 1,
    }
    return {**base, **over}


@pytest.mark.parametrize(
    ("token", "status"),
    [(None, 401), ("wrong", 401), (_SHARED, 401), (_INACTIVE, 403)],
)
def test_inbox_requires_an_active_user(token: str | None, status: int) -> None:
    repo = _FakeRepo([], [], [], inbox=([_inbox_row()], 1))
    assert _client(repo, token=token).get(_INBOX).status_code == status
    assert repo.calls == []


def test_inbox_shape() -> None:
    repo = _FakeRepo([], [], [], inbox=([_inbox_row()], 1))
    body = _client(repo).get(_INBOX).json()
    assert body["total"] == 1 and body["limit"] == 50 and body["offset"] == 0
    item = body["items"][0]
    assert item["repo"] == _REPO and item["pr_number"] == 7
    assert item["open_counts"] == {"P0": 0, "P1": 6, "P2": 1, "P3": 0}
    assert item["open_total"] == 7 and item["blocking_count"] == 6
    assert item["score"] == 3 and item["review_count"] == 5
    assert item["state"] == "open" and item["base_branch"] == "main"  # falls back to base_ref
    assert item["title"] == "feat(email): IMAP poller"
    assert (item["additions"], item["deletions"]) == (3324, 56)


def test_inbox_passes_filters_to_the_repository() -> None:
    repo = _FakeRepo([], [], [])
    url = (
        f"{_INBOX}?repo=abhirupghosh/Platform&author=dev&state=closed&min_score=2"
        "&max_score=4&severity=p1&severity=P0&severity=P1&limit=10&offset=20"
    )
    assert _client(repo).get(url).status_code == 200
    (_, (filters, tenant)) = repo.calls[0]
    assert filters.repo == "abhirupghosh/platform"
    assert filters.author == "dev" and filters.state == "closed"
    assert (filters.min_score, filters.max_score) == (2, 4)
    assert filters.severities == ("P1", "P0")
    assert (filters.limit, filters.offset) == (10, 20)
    assert tenant


def test_inbox_passes_search_words_lowercased_deduped_and_capped() -> None:
    repo = _FakeRepo([], [], [])
    words = " ".join(f"w{i}" for i in range(12))
    assert _client(repo).get(f"{_INBOX}?q=Fix%20fix%20{words}").status_code == 200
    (_, (filters, _tenant)) = repo.calls[0]
    assert filters.text[:2] == ("fix", "w0") and len(filters.text) == 8
    assert _client(repo).get(f"{_INBOX}?q={'x' * 300}").status_code == 200
    assert _client(repo).get(f"{_INBOX}?q={'x' * 301}").status_code == 422


def test_inbox_accepts_comma_separated_severities() -> None:
    repo = _FakeRepo([], [], [])
    assert _client(repo).get(f"{_INBOX}?severity=p2,P0&severity=P2").status_code == 200
    assert repo.calls[0][1][0].severities == ("P2", "P0")


@pytest.mark.parametrize(
    "query",
    [
        "severity=P9",
        "severity=P1,P7",
        "state=merged",
        "min_score=0",
        "max_score=6",
        "limit=0",
        "limit=101",
        "repo=not-a-repo",
        "repo=a/b/c",
        "offset=-1",
    ],
)
def test_inbox_rejects_bad_filters(query: str) -> None:
    repo = _FakeRepo([], [], [])
    assert _client(repo).get(f"{_INBOX}?{query}").status_code == 422
    assert repo.calls == []


# ------------------------------------------------- PR metadata backfill and bot replies


def test_panel_backfills_a_pr_the_github_cache_lacks() -> None:
    backfill = _FakeBackfill()
    _client(_FakeRepo([_run()], [], []), backfill=backfill).get(_URL)
    assert backfill.scheduled == [(_REPO, 7)]

    backfill = _FakeBackfill()
    _client(_FakeRepo([_run()], [], [], pr_meta={"title": "t"}), backfill=backfill).get(_URL)
    _client(_FakeRepo([], [], []), backfill=backfill).get(_URL)  # never reviewed
    assert backfill.scheduled == []


def test_inbox_backfills_rows_without_metadata_and_survives_a_broken_backfill() -> None:
    rows = [_inbox_row(pr_number=n, title=None) for n in range(1, 14)] + [_inbox_row(pr_number=99)]
    backfill = _FakeBackfill()
    body = _client(_FakeRepo([], [], [], inbox=(rows, 14)), backfill=backfill).get(_INBOX).json()
    assert len(body["items"]) == 14
    assert backfill.scheduled == [(_REPO, n) for n in range(1, 11)]  # capped per request

    class _Broken:
        def schedule(self, repo: str, pr_number: int) -> bool:
            raise RuntimeError("boom")

    resp = _client(_FakeRepo([], [], [], inbox=(rows, 14)), backfill=_Broken()).get(_INBOX)
    assert resp.status_code == 200


def test_inbox_and_panel_carry_the_prs_current_head() -> None:
    repo = _FakeRepo([], [], [], inbox=([_inbox_row(pr_head_sha="e" * 40)], 1))
    assert _client(repo).get(_INBOX).json()["items"][0]["pr_head_sha"] == "e" * 40
    meta = {"title": "t", "head_sha": "e" * 40, "state": "merged"}
    body = _client(_FakeRepo([_run()], [], [], pr_meta=meta)).get(_URL).json()
    assert body["pr"]["head_sha"] == "e" * 40 and body["pr"]["state"] == "merged"


def test_bot_replies_join_the_thread_once_and_in_order() -> None:
    f1 = _finding("f1", "1" * 16, github_comment_id=555)
    t1 = datetime(2026, 11, 1, 10, tzinfo=UTC)
    t2 = datetime(2026, 11, 1, 11, tzinfo=UTC)
    events = [
        {
            "finding_id": "f1",
            "seq": 1,
            "event": "replied",
            "actor": "neura[bot]",
            "payload": {
                "source": "bot",
                "tool": "reply",
                "body_md": "Here is why.",
                "comment_id": 902,
            },
            "created_at": t2,
        },
        # A retried job records the same comment again; it shows once.
        {
            "finding_id": "f1",
            "seq": 2,
            "event": "replied",
            "actor": "neura[bot]",
            "payload": {
                "source": "bot",
                "tool": "reply",
                "body_md": "Here is why.",
                "comment_id": 902,
            },
            "created_at": t2,
        },
        # A human's replied event (status bridge) has no body and is not a bot reply.
        {
            "finding_id": "f1",
            "seq": 3,
            "event": "replied",
            "actor": "dev",
            "payload": {"stance": "ack"},
        },
    ]
    replies = [
        {
            "id": "i1",
            "kind": "thread_reply",
            "finding_id": "f1",
            "actor_login": "dev",
            "body": "Why?",
            "github_comment_id": 901,
            "created_at": t1,
        }
    ]
    repo = _FakeRepo([_run()], [f1], events, replies=replies)
    thread = _client(repo).get(_URL).json()["findings"][0]["replies"]
    assert [(r["author"], r["body"], r["author_is_bot"]) for r in thread] == [
        ("dev", "Why?", False),
        ("neura[bot]", "Here is why.", True),
    ]
    assert thread[1]["kind"] == "bot_reply" and thread[1]["github_comment_id"] == 902


def test_inbox_backfill_budget_counts_only_pr_fetches_actually_queued() -> None:
    class _Cooling(_FakeBackfill):
        def schedule(self, repo: str, pr_number: int) -> bool:
            self.scheduled.append((repo, pr_number))
            return pr_number > 10  # the first ten are cooling down (e.g. unfetchable)

    rows = [_inbox_row(pr_number=n, title=None) for n in range(1, 31)]
    backfill = _Cooling()
    _client(_FakeRepo([], [], [], inbox=(rows, 30)), backfill=backfill).get(_INBOX)
    queued = [n for _, n in backfill.scheduled if n > 10]
    assert queued == list(range(11, 21))  # ten real fetches, past the cooling rows


def _bot_event(comment_id: int, body: str, at: datetime) -> dict:
    return {
        "finding_id": "f1",
        "seq": 1,
        "event": "replied",
        "actor": "neura[bot]",
        "payload": {"source": "bot", "tool": "reply", "body_md": body, "comment_id": comment_id},
        "created_at": at,
    }


def _bot_row(comment_id: int, body: str | None, at: datetime, **flags: bool) -> dict:
    return {
        "id": f"i{comment_id}",
        "kind": "comment",
        "in_reply_to_id": 555,
        "actor_login": "neura[bot]",
        "actor_is_bot": True,
        "body": body,
        "github_comment_id": comment_id,
        "created_at": at,
        **flags,
    }


@pytest.mark.parametrize(
    ("row_body", "flags", "shown"),
    [
        # Deleted on GitHub: neither the stored row nor the event copy shows.
        (None, {"comment_deleted": True}, []),
        # Edited on GitHub: the stored row's new text wins over the event copy.
        ("Corrected: not fixed.", {"comment_edited": True}, ["Corrected: not fixed."]),
        # Untouched: the clean event copy (posted first) is the one shown.
        ("**neura-review** Fixed.", {}, ["Fixed."]),
    ],
)
def test_github_edits_and_deletions_of_bot_replies_win_over_the_event_copy(
    row_body: str | None, flags: dict, shown: list[str]
) -> None:
    f1 = _finding("f1", "1" * 16, github_comment_id=555)
    t1 = datetime(2026, 11, 1, 10, tzinfo=UTC)
    t2 = datetime(2026, 11, 1, 10, 0, 5, tzinfo=UTC)
    repo = _FakeRepo(
        [_run()],
        [f1],
        [_bot_event(902, "Fixed.", t1)],
        replies=[_bot_row(902, row_body, t2, **flags)],
    )
    thread = _client(repo).get(_URL).json()["findings"][0]["replies"]
    assert [r["body"] for r in thread] == shown


@pytest.mark.parametrize(
    ("row_body", "flags", "shown"),
    [
        # Deleted, past the reply cap: the event copy still stays hidden.
        (None, {"comment_deleted": True, "change_only": True}, []),
        # Edited, past the cap: the event copy shows with the edited text.
        ("Corrected.", {"comment_edited": True, "change_only": True}, ["Corrected."]),
    ],
)
def test_changes_past_the_reply_cap_still_correct_the_bot_event_copy(
    row_body: str | None, flags: dict, shown: list[str]
) -> None:
    f1 = _finding("f1", "1" * 16, github_comment_id=555)
    t1 = datetime(2026, 11, 1, 10, tzinfo=UTC)
    t2 = datetime(2026, 11, 1, 10, 0, 5, tzinfo=UTC)
    repo = _FakeRepo(
        [_run()],
        [f1],
        [_bot_event(902, "Fixed.", t1)],
        replies=[_bot_row(902, row_body, t2, **flags)],
    )
    thread = _client(repo).get(_URL).json()["findings"][0]["replies"]
    assert [r["body"] for r in thread] == shown
    assert all(r["kind"] == "bot_reply" for r in thread)


# ------------------------------------------------- sessions involved in a PR


class _FakeSessions:
    def __init__(self, rows=(), error: Exception | None = None) -> None:
        self.rows = list(rows)
        self.error = error
        self.calls: list[tuple[list, int]] = []

    async def list_pr_sessions(self, prs, *, per_pr):
        self.calls.append((list(prs), per_pr))
        if self.error is not None:
            raise self.error
        return list(self.rows)


class _FakeUsers:
    async def list_profiles(self, user_ids):
        return [{"id": uid, "name": "Ada Lovelace", "email": "ada@x"} for uid in user_ids]


def _session_row(**over: Any) -> dict[str, Any]:
    base = {
        "repo_owner": "abhirupghosh",
        "repo_name": "neura",
        "pr_number": 7,
        "session_id": "sess-1",
        "user_id": "u1",
        "tool": "claude",
        "kind": "human_root",
        "parent_external_id": None,
        "started_at": _T0,
        "last_event_at": _T0,
        "first_prompt_preview": "fix the thing",
        "digest_title": "Fix the thing",
        "source": "url",
        "confidence": "high",
        "evidence": "gh_pr_create",
        "first_seen_at": _T0,
        "linked_session_count": 3,
        "session_count": 1,
    }
    return {**base, **over}


def test_pr_sessions_require_an_active_user() -> None:
    sessions = _FakeSessions()
    client = _client(_FakeRepo([], [], []), token=None, sessions=sessions)
    assert client.get("/api/reviews/pr-sessions?pr=a/b/1").status_code == 401
    assert sessions.calls == []


def test_pr_sessions_reject_a_bad_ref() -> None:
    client = _client(_FakeRepo([], [], []), sessions=_FakeSessions())
    assert client.get("/api/reviews/pr-sessions?pr=not-a-pr").status_code == 422
    assert client.get("/api/reviews/pr-sessions?pr=a/b/0").status_code == 422


def test_pr_sessions_are_unavailable_without_session_storage() -> None:
    body = _client(_FakeRepo([], [], [])).get("/api/reviews/pr-sessions?pr=a/b/1").json()
    assert body == {"available": False, "items": []}


def test_pr_sessions_group_a_family_root_and_name_its_owner() -> None:
    sessions = _FakeSessions([_session_row(), _session_row(pr_number=8, session_id="sess-2")])
    body = (
        _client(_FakeRepo([], [], []), sessions=sessions, users=_FakeUsers())
        .get(
            "/api/reviews/pr-sessions?pr=abhirupghosh/Neura/7&pr=abhirupghosh/neura/7&pr=a/b/8"
            "&per_pr=25"
        )
        .json()
    )
    assert sessions.calls == [([("abhirupghosh", "neura", 7), ("a", "b", 8)], 25)]
    assert body["available"] is True
    first, second = body["items"]
    assert first["repo"] == "abhirupghosh/neura"
    assert first["pr_number"] == 7
    assert first["session_count"] == 1
    assert first["sessions"][0]["session_id"] == "sess-1"
    assert first["sessions"][0]["owner_name"] == "Ada Lovelace"
    assert first["sessions"][0]["linked_session_count"] == 3
    assert first["sessions"][0]["digest_title"] == "Fix the thing"
    assert second["pr_number"] == 8
    assert second["sessions"][0]["session_id"] == "sess-2"


def test_pr_sessions_read_failure_hides_the_column_instead_of_failing_reviews() -> None:
    sessions = _FakeSessions(error=RuntimeError("telemetry down"))
    body = (
        _client(_FakeRepo([], [], []), sessions=sessions)
        .get("/api/reviews/pr-sessions?pr=a/b/1")
        .json()
    )
    assert body == {"available": False, "items": []}


def test_pr_session_query_keeps_family_roots_and_drops_prompt_only_links() -> None:
    from neura.db.repositories.telemetry_repo import _PR_SESSIONS_SQL

    assert "lineage_root_id" in _PR_SESSIONS_SQL
    assert "confidence <> 'low'" in _PR_SESSIONS_SQL
    assert "orphan_reason" in _PR_SESSIONS_SQL
    assert "'parent_not_captured'" in _PR_SESSIONS_SQL
    assert "'automated'" in _PR_SESSIONS_SQL


def test_pr_sessions_pass_through_an_agent_root_reason() -> None:
    sessions = _FakeSessions(
        [
            _session_row(
                orphan_reason="automated",
                digest_title=None,
                first_prompt_preview="<multi_agent_role>You are `/root`, the primary agent",
            )
        ]
    )
    body = (
        _client(_FakeRepo([], [], []), sessions=sessions, users=_FakeUsers())
        .get("/api/reviews/pr-sessions?pr=abhirupghosh/neura/7")
        .json()
    )
    row = body["items"][0]["sessions"][0]
    assert row["orphan_reason"] == "automated"
    assert row["owner_name"] == "Ada Lovelace"


def test_pr_sessions_leave_a_persons_session_without_an_orphan_reason() -> None:
    body = (
        _client(_FakeRepo([], [], []), sessions=_FakeSessions([_session_row()]), users=_FakeUsers())
        .get("/api/reviews/pr-sessions?pr=abhirupghosh/neura/7")
        .json()
    )
    assert body["items"][0]["sessions"][0]["orphan_reason"] is None
