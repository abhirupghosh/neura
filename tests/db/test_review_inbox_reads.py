"""Unit tests for the Reviews inbox reads on :mod:`neura.db.repositories.review_repo`.

The SQL builder and the reply grouping are pure; ``list_inbox`` runs against a
fake pool. The live-Postgres behaviour is covered in
``tests/test_review_repo_integration.py`` (opt-in, ``REVIEW_TEST_DATABASE_URL``).
"""

from __future__ import annotations

from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any
from unittest.mock import patch

import pytest

from neura.db.connection import translate_placeholders
from neura.db.repositories.review_repo import (
    InboxFilters,
    ReviewRepository,
    attach_replies,
    inbox_query,
    pr_state,
)

_T = "tenant-a"


def _placeholders(sql: str) -> int:
    return sql.count("%s")


def test_default_query_scopes_every_table_to_the_tenant() -> None:
    sql, args = inbox_query(_T, InboxFilters())
    assert _placeholders(sql) == len(args)
    translate_placeholders(sql, len(args))  # the asyncpg rewrite accepts it
    # latest, reviews, open_findings, live_jobs each bind the tenant first.
    assert args[:4] == [_T, _T, _T, _T]
    assert args[-2:] == [50, 0]
    assert "(pr_state IS NULL OR pr_state = 'open')" in sql
    assert "(r.status = 'superseded'), r.created_at DESC" in sql
    assert "status IN ('open', 'disputed')" in sql
    assert "status IN ('completed', 'degraded')" in sql
    assert "kind = 'review' AND status IN ('pending', 'claimed', 'running')" in sql
    assert "ORDER BY activity_at DESC NULLS LAST" in sql


def test_filters_add_clauses_and_arguments_in_order() -> None:
    filters = InboxFilters(
        repo="abhirupghosh/Neura",
        author="dev_1%",
        state="closed",
        min_score=2,
        max_score=4,
        severities=("P0", "P2"),
        limit=10,
        offset=30,
    )
    sql, args = inbox_query(_T, filters)
    assert _placeholders(sql) == len(args)
    assert args.count("abhirupghosh/platform") == 4
    assert args[-5:] == ["%dev\\_1\\%%", 2, 4, 10, 30]
    assert "pr_state IN ('closed', 'merged')" in sql
    assert "author_login ILIKE %s ESCAPE" in sql
    assert "(open_p0 > 0 OR open_p2 > 0)" in sql
    assert "confidence_score >= %s" in sql and "confidence_score <= %s" in sql


def test_text_words_each_add_an_escaped_clause_before_paging() -> None:
    sql, args = inbox_query(_T, InboxFilters(text=("fix", "50%"), limit=5))
    assert _placeholders(sql) == len(args)
    assert sql.count("COALESCE(title, '')") == 2
    assert args[-4:] == ["%fix%", "%50\\%%", 5, 0]


def test_state_all_has_no_state_clause() -> None:
    sql, _ = inbox_query(_T, InboxFilters(state="all"))
    assert "pr_state IS NULL OR" not in sql and "pr_state IN" not in sql


@pytest.mark.parametrize(
    "kwargs",
    [
        {"state": "merged"},
        {"severities": ("P5",)},
        {"severities": ("p1",)},
        {"limit": 0},
        {"offset": -1},
    ],
)
def test_filters_reject_bad_values(kwargs: dict[str, Any]) -> None:
    with pytest.raises(ValueError):
        InboxFilters(**kwargs)


def test_pr_state() -> None:
    assert pr_state({"state": "closed", "merged_at_remote": datetime.now(UTC)}) == "merged"
    assert pr_state({"state": "closed", "merged_at_remote": None}) == "closed"
    assert pr_state({"state": "open"}) == "open"
    assert pr_state({"state": "weird"}) is None
    assert pr_state({}) is None


def test_attach_replies_links_by_id_comment_and_thread_and_sorts() -> None:
    findings = [
        {"id": "f1", "github_comment_id": 10},
        {"id": "f2", "github_thread_id": "T2"},
        {"id": "f3"},
    ]
    t1, t2 = datetime(2026, 1, 1, tzinfo=UTC), datetime(2026, 1, 2, tzinfo=UTC)
    replies = [
        {"id": "b", "finding_id": None, "in_reply_to_id": 10, "created_at": t2},
        {"id": "a", "finding_id": "f1", "created_at": t1},
        {"id": "c", "github_thread_id": "T2", "created_at": None},
        {"id": "d", "finding_id": "gone", "in_reply_to_id": 99},
    ]
    out = attach_replies(findings, replies)
    assert [r["id"] for r in out["f1"]] == ["a", "b"]
    assert [r["id"] for r in out["f2"]] == ["c"]
    assert "f3" not in out and "gone" not in out


def test_attach_replies_places_bot_replies_but_not_the_findings_own_comment() -> None:
    findings = [{"id": "f1", "github_comment_id": 10}]
    replies = [
        # The finding's posted comment, linked by the inbox: not a reply.
        {"id": "root", "kind": "comment", "finding_id": "f1", "github_comment_id": 10},
        {"id": "bot", "kind": "comment", "in_reply_to_id": 10, "github_comment_id": 11},
    ]
    assert [r["id"] for r in attach_replies(findings, replies)["f1"]] == ["bot"]


class _Conn:
    def __init__(self, results: list[list[dict[str, Any]]]) -> None:
        self.results = results
        self.queries: list[tuple[str, tuple[Any, ...]]] = []

    def transaction(self) -> _Ctx:
        return _Ctx(None)

    async def fetch(self, query: str, *args: Any) -> list[dict[str, Any]]:
        self.queries.append((query, args))
        return self.results.pop(0)


class _Ctx:
    def __init__(self, value: Any) -> None:
        self.value = value

    async def __aenter__(self) -> Any:
        return self.value

    async def __aexit__(self, *exc: object) -> bool:
        return False


class _Pool:
    def __init__(self, conn: _Conn) -> None:
        self.conn = conn

    def acquire(self) -> _Ctx:
        return _Ctx(self.conn)


def _repo(results: list[list[dict[str, Any]]]) -> tuple[ReviewRepository, _Conn]:
    conn = _Conn(results)
    repo = ReviewRepository.__new__(ReviewRepository)
    repo._db = SimpleNamespace(pool=_Pool(conn))
    return repo, conn


async def test_list_inbox_returns_rows_and_total() -> None:
    row = {"repo": "o/r", "pr_number": 1, "run_id": "u", "total_count": 7}
    repo, conn = _repo([[row]])
    with patch("neura.db.repositories.review_repo.tenant_scope", return_value=_Ctx(None)):
        rows, total = await repo.list_inbox(InboxFilters(limit=1), tenant_id=_T)
    assert total == 7 and rows[0]["repo"] == "o/r"
    assert "$1" in conn.queries[0][0] and "%s" not in conn.queries[0][0]


async def test_list_inbox_past_the_last_page_still_reports_the_total() -> None:
    repo, conn = _repo([[], [{"repo": "o/r", "pr_number": 1, "total_count": 3}]])
    with patch("neura.db.repositories.review_repo.tenant_scope", return_value=_Ctx(None)):
        rows, total = await repo.list_inbox(InboxFilters(offset=50), tenant_id=_T)
    assert rows == [] and total == 3
    assert conn.queries[1][1][-2:] == (1, 0)


async def test_list_inbox_empty_first_page_is_zero_without_a_recount() -> None:
    repo, conn = _repo([[]])
    with patch("neura.db.repositories.review_repo.tenant_scope", return_value=_Ctx(None)):
        rows, total = await repo.list_inbox(InboxFilters(), tenant_id=_T)
    assert (rows, total) == ([], 0) and len(conn.queries) == 1
