"""Tests for addressed detection, fact derivation and the facts backfill."""

from __future__ import annotations

import importlib.util
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock

import pytest

from neura.db.repositories.github_pr_comment_repo import GitHubPRCommentRepository
from neura.github import comment_classifier
from neura.github.comment_facts import (
    CommentFactsDeriver,
    detect_addressed,
    parse_patch_ranges,
    ranges_touch,
    reply_says_addressed,
)

T0 = datetime(2026, 9, 1, tzinfo=UTC)


def _load_backfill() -> Any:
    path = Path(__file__).resolve().parents[1] / "scripts" / "backfill_comment_facts.py"
    spec = importlib.util.spec_from_file_location("backfill_comment_facts", path)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    sys.modules["backfill_comment_facts"] = mod
    spec.loader.exec_module(mod)
    return mod


# ---------------------------------------------------------------------------
# Pure addressed detection
# ---------------------------------------------------------------------------


def _detect(**kw: Any) -> Any:
    base: dict[str, Any] = {
        "kind": "review_comment",
        "comment_class": "defect",
        "is_root": True,
        "is_resolved": False,
        "is_outdated": False,
        "reply_bodies": [],
        "later_commit_count": 0,
        "commit_touch": None,
    }
    base.update(kw)
    return detect_addressed(**base)


def test_resolved_evidence() -> None:
    r = _detect(is_resolved=True)
    assert r.addressed is True and r.evidence == ("resolved",)


def test_outdated_evidence() -> None:
    r = _detect(is_outdated=True)
    assert r.addressed is True and "outdated" in r.evidence


def test_commit_touch_evidence() -> None:
    r = _detect(commit_touch=True, later_commit_count=1)
    assert r.addressed is True and r.evidence == ("commit_touch",)


def test_reply_evidence_and_negation() -> None:
    assert _detect(reply_bodies=["Done in abc123"]).evidence == ("reply",)
    assert _detect(reply_bodies=["not fixed yet, will look"]).addressed is False
    assert _detect(reply_bodies=["> fixed?\nno, disagree"]).addressed is False  # quoted


def test_unverified_later_commit_is_informational_only() -> None:
    r = _detect(later_commit_count=2, commit_touch=None)
    assert r.addressed is False
    assert r.evidence == ("later_commit_unverified",)


def test_no_thread_state_recorded() -> None:
    r = _detect(is_resolved=None, is_outdated=None)
    assert r.addressed is False and r.evidence == ("no_thread_state",)


@pytest.mark.parametrize(
    "kw",
    [
        {"kind": "issue_comment"},
        {"kind": "review"},
        {"is_root": False},
        {"comment_class": "ack"},
        {"comment_class": "excluded"},
    ],
)
def test_not_applicable(kw: dict[str, Any]) -> None:
    r = _detect(is_resolved=True, **kw)
    assert r.addressed is None and r.evidence == ()


def test_ranges_and_patch_parsing() -> None:
    ranges = parse_patch_ranges("@@ -10,3 +40,5 @@ def f():\n+x\n@@ -1 +100 @@\n")
    assert ranges == [(40, 44), (100, 100)]
    assert ranges_touch(ranges, 54)  # 44 + 10
    assert not ranges_touch(ranges, 55)
    assert ranges_touch(ranges, 30)  # 40 - 10


def test_reply_says_addressed_word_boundary() -> None:
    assert reply_says_addressed("Updated, thanks")
    assert not reply_says_addressed("undone")


# ---------------------------------------------------------------------------
# Deriver + backfill against an in-memory facts repo
# ---------------------------------------------------------------------------


class FakeFactsRepo:
    def __init__(self) -> None:
        self.comments: dict[str, dict[str, Any]] = {}
        self.commits: list[dict[str, Any]] = []
        self.facts: dict[str, dict[str, Any]] = {}
        self.upserts = 0

    def add(self, cid: str, **kw: Any) -> dict[str, Any]:
        row = {
            "id": cid,
            "pr_id": "pr-1",
            "github_comment_id": int(cid.split("-")[1]),
            "kind": "review_comment",
            "reviewer_kind": "human",
            "author_login": "rev",
            "pr_author_login": "author",
            "in_reply_to_id": None,
            "is_resolved": None,
            "is_outdated": None,
            "path": "a.py",
            "line": 20,
            "original_line": 20,
            "original_commit_id": "c0",
            "created_at_remote": T0,
            "updated_at": T0,
            "body": "",
        }
        row.update(kw)
        self.comments[cid] = row
        return row

    async def load_context(self, comment_id: str) -> dict[str, Any] | None:
        c = self.comments.get(comment_id)
        if c is None:
            return None
        ctx = dict(c)
        ctx["replies"] = [
            r
            for r in self.comments.values()
            if r["in_reply_to_id"] == c["github_comment_id"] and r["pr_id"] == c["pr_id"]
        ]
        ctx["commits"] = list(self.commits)
        return ctx

    async def find_roots(self, pr_id: str, gid: int) -> list[dict[str, Any]]:
        return [
            c
            for c in self.comments.values()
            if c["pr_id"] == pr_id and c["github_comment_id"] == gid
        ]

    async def upsert(self, **kw: Any) -> dict[str, Any]:
        self.upserts += 1
        fact = dict(kw, classified_at=datetime.now(UTC))
        self.facts[kw["comment_id"]] = fact
        return fact

    async def list_pending(
        self, *, rule_version: int, after_id: str | None, limit: int, force: bool = False
    ) -> list[dict[str, Any]]:
        out = []
        for cid in sorted(self.comments):
            if after_id is not None and cid <= after_id:
                continue
            f = self.facts.get(cid)
            stale = (
                f is None
                or f["rule_version"] < rule_version
                or self.comments[cid]["updated_at"] > f["classified_at"]
            )
            if force or stale:
                out.append(self.comments[cid])
        return out[:limit]


async def test_deriver_classifies_and_records_evidence() -> None:
    repo = FakeFactsRepo()
    repo.add("c-1", body="This will crash on None", is_resolved=True, is_outdated=False)
    fact = await CommentFactsDeriver(repo).derive(repo.comments["c-1"])
    assert fact is not None
    assert fact["comment_class"] == "defect"
    assert fact["addressed"] is True
    assert fact["addressed_evidence"] == ["resolved"]
    assert fact["rule_version"] == comment_classifier.RULE_VERSION


async def test_deriver_commit_touch_via_lookup() -> None:
    repo = FakeFactsRepo()
    repo.add("c-1", body="nit: rename", is_resolved=False, is_outdated=False)
    repo.commits = [
        {"sha": "c0", "committed_at": T0 - timedelta(hours=1)},  # before comment
        {"sha": "c2", "committed_at": T0 + timedelta(hours=1)},
    ]
    seen: list[str] = []

    async def touched(sha: str, path: str) -> list[tuple[int, int]] | None:
        seen.append(sha)
        return [(25, 27)]

    fact = await CommentFactsDeriver(repo, touched_lines=touched).derive(repo.comments["c-1"])
    assert seen == ["c2"]
    assert fact["addressed"] is True and fact["addressed_evidence"] == ["commit_touch"]

    async def far(sha: str, path: str) -> list[tuple[int, int]] | None:
        return [(200, 210)]

    fact = await CommentFactsDeriver(repo, touched_lines=far).derive(repo.comments["c-1"])
    assert fact["addressed"] is False and fact["addressed_evidence"] == []


async def test_deriver_falls_back_without_diffs() -> None:
    repo = FakeFactsRepo()
    repo.add("c-1", body="Why?", is_resolved=False, is_outdated=False)
    repo.commits = [{"sha": "c2", "committed_at": T0 + timedelta(hours=1)}]
    fact = await CommentFactsDeriver(repo).derive(repo.comments["c-1"])
    assert fact["addressed"] is False
    assert fact["addressed_evidence"] == ["later_commit_unverified"]


async def test_new_reply_rederives_root() -> None:
    repo = FakeFactsRepo()
    repo.add("c-1", body="This leaks the handle", is_resolved=False, is_outdated=False)
    deriver = CommentFactsDeriver(repo)
    await deriver.safe_derive(repo.comments["c-1"])
    assert repo.facts["c-1"]["addressed"] is False
    reply = repo.add(
        "c-2",
        body="Fixed in 1a2b3c",
        author_login="author",
        in_reply_to_id=1,
        created_at_remote=T0 + timedelta(minutes=5),
    )
    await deriver.safe_derive(reply)
    assert repo.facts["c-2"]["comment_class"] == "excluded"  # PR author's reply
    assert repo.facts["c-2"]["addressed"] is None
    assert repo.facts["c-1"]["addressed"] is True
    assert repo.facts["c-1"]["addressed_evidence"] == ["reply"]


async def test_safe_derive_swallows_errors() -> None:
    repo = AsyncMock()
    repo.load_context.side_effect = RuntimeError("db down")
    await CommentFactsDeriver(repo).safe_derive({"id": "x", "pr_id": "p"})


async def test_comment_repo_upsert_triggers_derivation() -> None:
    db = AsyncMock()
    db.dialect = "postgres"
    db.execute.side_effect = [[], [{"id": "c-9", "pr_id": "pr-1", "kind": "issue_comment"}]]
    facts = AsyncMock()
    repo = GitHubPRCommentRepository(db, facts=facts)
    await repo.upsert(github_comment_id=9, kind="issue_comment", pr_id="pr-1", body="LGTM")
    facts.safe_derive.assert_awaited_once()
    assert facts.safe_derive.await_args.args[0]["id"] == "c-9"


async def test_backfill_idempotent_and_resumable() -> None:
    mod = _load_backfill()
    repo = FakeFactsRepo()
    for i in range(1, 6):
        repo.add(f"c-{i}", body="nit: spacing")
    first = await mod.run_backfill(repo, batch_size=2, max_rows=3)
    assert first["derived"] == 3 and first["complete"] is False
    second = await mod.run_backfill(repo, batch_size=2)
    assert second["derived"] == 2 and second["complete"] is True
    upserts = repo.upserts
    third = await mod.run_backfill(repo, batch_size=2)
    assert third["derived"] == 0 and repo.upserts == upserts


async def test_backfill_reclassifies_on_rule_version_bump(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    mod = _load_backfill()
    repo = FakeFactsRepo()
    repo.add("c-1", body="nit: spacing")
    await mod.run_backfill(repo)
    assert repo.facts["c-1"]["rule_version"] == comment_classifier.RULE_VERSION

    bumped = comment_classifier.RULE_VERSION + 1
    monkeypatch.setattr(comment_classifier, "RULE_VERSION", bumped)
    monkeypatch.setattr(mod, "RULE_VERSION", bumped)
    summary = await mod.run_backfill(repo)
    assert summary["derived"] == 1
    assert repo.facts["c-1"]["rule_version"] == bumped


async def test_backfill_picks_up_stale_thread_state() -> None:
    mod = _load_backfill()
    repo = FakeFactsRepo()
    repo.add("c-1", body="This crashes", is_resolved=False, is_outdated=False)
    await mod.run_backfill(repo)
    assert repo.facts["c-1"]["addressed"] is False
    # GraphQL pass resolves the thread later -> updated_at trigger bumps.
    repo.comments["c-1"].update(is_resolved=True, updated_at=datetime.now(UTC) + timedelta(1))
    await mod.run_backfill(repo)
    assert repo.facts["c-1"]["addressed"] is True


# ---------------------------------------------------------------------------
# Codex review finding 4: negated / interrogative replies
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "body",
    [
        "This hasn't been fixed.",
        "This hasn’t been fixed.",
        "not fixed yet",
        "Haven't fixed yet",
        "Is this fixed?",
        "Has it been addressed",
        "fixed?",
        "Will be fixed in a follow-up.",
        "I'll get it done tomorrow",
        "I don't think this is fixed",
    ],
)
def test_reply_negated_or_question_not_addressed(body: str) -> None:
    assert not reply_says_addressed(body)


@pytest.mark.parametrize(
    "body",
    ["Done", "Fixed in 1a2b3c", "Updated, thanks", "Good catch. Fixed!", "Why? Fixed now."],
)
def test_reply_affirmative_addressed(body: str) -> None:
    assert reply_says_addressed(body)


def test_unverified_later_commit_never_counts_as_addressed() -> None:
    r = detect_addressed(
        kind="review_comment",
        comment_class="defect",
        is_root=True,
        is_resolved=False,
        is_outdated=False,
        reply_bodies=["not fixed yet"],
        later_commit_count=5,
        commit_touch=None,
    )
    assert r.addressed is False
    assert r.evidence == ("later_commit_unverified",)


# ---------------------------------------------------------------------------
# Codex review finding 3: thread-state / reply changes re-derive roots
# ---------------------------------------------------------------------------


def _row(cid: str, gid: int, parent: int | None = None) -> dict[str, Any]:
    return {
        "id": cid,
        "pr_id": "pr-1",
        "kind": "review_comment",
        "in_reply_to_id": parent,
        "github_comment_id": gid,
    }


class _RecordingDB:
    """Minimal ``execute`` double: records SQL, answers the rederive SELECTs."""

    dialect = "postgres"

    def __init__(self, rows: list[dict[str, Any]]) -> None:
        self.rows = rows
        self.sql: list[tuple[str, tuple[Any, ...]]] = []

    async def execute(self, sql: str, args: tuple[Any, ...] = ()) -> list[dict[str, Any]]:
        self.sql.append((sql, args))
        if sql.startswith("SELECT DISTINCT in_reply_to_id"):
            return [
                {"in_reply_to_id": r["in_reply_to_id"]}
                for r in self.rows
                if r["github_comment_id"] == args[0] and r["in_reply_to_id"]
            ]
        if sql.startswith("SELECT id, pr_id, kind, in_reply_to_id"):
            return [r for r in self.rows if r["github_comment_id"] == args[0]]
        return []


async def test_update_thread_state_rederives_review_comment() -> None:
    facts = AsyncMock()
    repo = GitHubPRCommentRepository(_RecordingDB([_row("c-1", 1)]), facts=facts)
    await repo.update_thread_state(github_comment_id=1, kind="review_comment", is_resolved=True)
    facts.safe_derive.assert_awaited_once()
    assert facts.safe_derive.await_args.args[0]["id"] == "c-1"

    facts.reset_mock()
    await repo.update_thread_state(github_comment_id=1, kind="issue_comment", is_minimized=True)
    facts.safe_derive.assert_not_awaited()


async def test_update_thread_replies_rederives_root() -> None:
    facts = AsyncMock()
    repo = GitHubPRCommentRepository(_RecordingDB([_row("c-1", 1)]), facts=facts)
    await repo.update_thread_replies(root_comment_id=1, is_resolved=True)
    facts.safe_derive.assert_awaited_once()
    assert facts.safe_derive.await_args.args[0]["id"] == "c-1"


async def test_reply_deletion_touches_and_rederives_root() -> None:
    db = _RecordingDB([_row("c-1", 1), _row("c-2", 2, parent=1)])
    facts = AsyncMock()
    repo = GitHubPRCommentRepository(db, facts=facts)
    await repo.delete(2, "review_comment")
    touched = [a for s, a in db.sql if s.startswith("UPDATE") and "updated_at = now()" in s]
    assert touched == [(1,)]
    assert [c.args[0]["id"] for c in facts.safe_derive.await_args_list] == ["c-1"]


async def test_rederive_failure_never_blocks_write() -> None:
    failing = AsyncMock()
    failing.load_context.side_effect = RuntimeError("db down")
    db = _RecordingDB([_row("c-1", 1), _row("c-2", 2, parent=1)])
    repo = GitHubPRCommentRepository(db, facts=CommentFactsDeriver(failing))
    await repo.update_thread_state(github_comment_id=1, kind="review_comment", is_resolved=True)
    await repo.update_thread_replies(root_comment_id=1, is_resolved=True)
    await repo.delete(2, "review_comment")
    assert any(s.startswith("DELETE") for s, _ in db.sql)


async def test_resolution_flips_addressed_inline() -> None:
    """The GraphQL overlay resolving a thread re-derives addressed=True at once."""
    facts_repo = FakeFactsRepo()
    root = facts_repo.add("c-1", body="This crashes", is_resolved=False, is_outdated=False)
    deriver = CommentFactsDeriver(facts_repo)
    await deriver.derive(root)
    assert facts_repo.facts["c-1"]["addressed"] is False

    class _DB(_RecordingDB):
        async def execute(self, sql: str, args: tuple[Any, ...] = ()) -> list[dict[str, Any]]:
            if sql.startswith("UPDATE"):
                root["is_resolved"] = True
            return await super().execute(sql, args)

    repo = GitHubPRCommentRepository(_DB([root]), facts=deriver)
    await repo.update_thread_state(github_comment_id=1, kind="review_comment", is_resolved=True)
    assert facts_repo.facts["c-1"]["addressed"] is True


async def test_list_pending_sql_covers_reply_staleness() -> None:
    from neura.db.repositories.github_pr_comment_fact_repo import (
        GitHubPRCommentFactRepository,
    )

    db = _RecordingDB([])
    await GitHubPRCommentFactRepository(db).list_pending(rule_version=2, after_id=None, limit=5)
    sql = db.sql[0][0]
    assert "r.in_reply_to_id = c.github_comment_id" in sql
    assert "r.updated_at > f.classified_at" in sql


async def test_backfill_picks_up_root_after_reply_deletion() -> None:
    mod = _load_backfill()
    repo = FakeFactsRepo()
    repo.add("c-1", body="This crashes", is_resolved=False, is_outdated=False)
    repo.add(
        "c-2",
        body="Fixed",
        author_login="author",
        in_reply_to_id=1,
        created_at_remote=T0 + timedelta(minutes=5),
    )
    await mod.run_backfill(repo)
    assert repo.facts["c-1"]["addressed"] is True
    # Reply deleted: delete() touches the root's updated_at -> stale -> rederived.
    del repo.comments["c-2"]
    repo.facts.pop("c-2")
    repo.comments["c-1"]["updated_at"] = datetime.now(UTC) + timedelta(1)
    await mod.run_backfill(repo)
    assert repo.facts["c-1"]["addressed"] is False
