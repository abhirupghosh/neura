"""Commit-based, tool-agnostic attribution of review comments (project 033).

Covers the pure helpers (:mod:`neura.telemetry.commit_attribution`), the new rules of
:func:`neura.telemetry.originating_sessions.resolve` (trailer → commit log → SHA in
output → created-PR / branch → fuzzy, plus line-level preference), the unattributed
reasons, the GitHub commit source, the derivation wiring, and that neither side's SQL
crosses databases.
"""

from __future__ import annotations

import inspect
import re
from datetime import timedelta
from typing import Any

import httpx
import pytest
import respx

from neura.github import comment_objective_derivation as cod
from neura.github.client import GitHubClient
from neura.github.pr_commit_source import (
    GitHubPrCommitSource,
    commit_from_api,
    line_in_ranges,
)
from neura.telemetry import originating_sessions as osess
from neura.telemetry.commit_attribution import (
    UNATTRIBUTED_REASONS,
    CommitLogRow,
    PrCommit,
    PrContext,
    match_prefixes,
    prefix_keys,
    trailer_session_refs,
    unattributed_reason,
)
from neura.telemetry.jev import EVALUATE_URL, JevClient
from neura.telemetry.originating_sessions import (
    AsyncpgTelemetryReader,
    SessionLink,
    explain_unattributed,
    resolve,
)
from tests.test_github_comment_objective import (
    PR_KEY,
    FakeReader,
    FakeStore,
    at,
    crow,
    jev_ok,
    prompt,
    sess,
)

REPO = "acme/app"
SHA_A = "a1" * 20
SHA_B = "b2" * 20
SHA_C = "c3" * 20


def commits(*shas: str, msgs: dict[str, str] | None = None) -> list[PrCommit]:
    msgs = msgs or {}
    return [
        PrCommit(sha=s, message=msgs.get(s, "fix"), committed_at=at(10 + i))
        for i, s in enumerate(shas)
    ]


def reader(*sessions: Any, prompts: dict | None = None, links: dict | None = None) -> FakeReader:
    ids = [s.id for s in sessions]
    return FakeReader(
        links or {},
        list(sessions),
        prompts if prompts is not None else {i: [prompt(i, 0, f"ask {i}")] for i in ids},
    )


def log_row(sha: str, sid: str | None, tool: str = "claude", **kw: Any) -> CommitLogRow:
    return CommitLogRow(
        sha=sha, user_id="u1", tool=tool, session_id=f"ext-{sid}" if sid else None, **kw
    )


# ---------------------------------------------------------------- pure helpers


def test_trailer_refs_all_forms():
    msg = (
        "feat: x\n\nbody\n\n"
        "Co-Authored-By: Claude <noreply@anthropic.com>\n"
        "Claude-Session: https://claude.ai/code/session_01Abc\n"
        "agent-session: codex:019a-uuid\n"
        "Agent-Session: plain-id.\n"
    )
    assert trailer_session_refs(msg) == [
        "https://claude.ai/code/session_01Abc",
        "session_01Abc",
        "codex:019a-uuid",
        "019a-uuid",
        "plain-id",
    ]
    assert trailer_session_refs("Claude-Session mentioned inline: no") == []
    assert trailer_session_refs(None) == []


def test_match_prefixes_unique_ambiguous_short_and_case():
    fulls = ["abcdef1" + "0" * 33, "abcdef2" + "0" * 33, "1234567" + "f" * 33]
    got = match_prefixes(["ABCDEF1", "abcdef", "1234567f", "abcde", "9999999"], fulls)
    # "abcdef" (6 chars) is below MIN_PREFIX and would be ambiguous anyway.
    assert got == {"ABCDEF1": fulls[0], "1234567f": fulls[2]}
    assert match_prefixes(["abcdef0"], ["abcdef0" + "1" * 33, "abcdef0" + "2" * 33]) == {}


def test_prefix_keys_are_seven_chars_deduped():
    assert prefix_keys([SHA_A, SHA_A.upper(), "short"]) == [SHA_A[:7]]


@pytest.mark.parametrize(
    ("ctx", "log", "has", "want"),
    [
        (PrContext(author_login="dependabot[bot]"), {}, True, "bot"),
        (
            PrContext(author_user_id="u1", commits=[PrCommit(SHA_A, author_login="renovate[bot]")]),
            {},
            True,
            "bot",
        ),
        (
            PrContext(author_user_id="u1", commits=commits(SHA_A)),
            {SHA_A: log_row(SHA_A, None, "human")},
            True,
            "written_by_hand",
        ),
        (
            PrContext(author_user_id="u1", commits=commits(SHA_A)),
            {SHA_A: log_row(SHA_A, "x", "cursor")},
            False,
            "tool_not_captured",
        ),
        (
            PrContext(
                author_user_id="u1",
                commits=commits(SHA_A, msgs={SHA_A: "x\n\nAgent-Session: gone"}),
            ),
            {},
            True,
            "tool_not_captured",
        ),
        (PrContext(author_user_id="u1", commits=commits(SHA_A)), {}, False, "author_no_telemetry"),
        (PrContext(author_user_id="u1", commits=commits(SHA_A)), {}, True, "no_match"),
        (None, {}, True, "no_match"),
    ],
)
def test_unattributed_reason_branches(ctx, log, has, want):
    assert unattributed_reason(ctx, log, author_has_telemetry=has) == want
    assert want in UNATTRIBUTED_REASONS


def test_unattributed_reason_prefers_the_commented_lines_commit():
    ctx = PrContext(author_user_id="u1", commits=commits(SHA_A, SHA_B), line_sha=SHA_B)
    log = {SHA_A: log_row(SHA_A, "x", "claude"), SHA_B: log_row(SHA_B, None, "human")}
    assert unattributed_reason(ctx, log, author_has_telemetry=True) == "written_by_hand"
    ctx.line_sha = None  # mixed human + agent commits: not all by hand
    assert unattributed_reason(ctx, log, author_has_telemetry=True) == "tool_not_captured"


# ---------------------------------------------------------------- rules, in precision order


async def test_trailer_beats_commit_log_sha_output_and_created_pr():
    r = reader(
        sess("t"),
        sess("l"),
        sess("o"),
        sess("c"),
        links={PR_KEY: [SessionLink("c", "url", "high", "gh_pr_create")]},
    )
    r.commit_rows[SHA_A] = log_row(SHA_A, "l")
    r.sightings.append(("o", SHA_A[:9], REPO))
    ctx = PrContext(
        author_user_id="u1", commits=commits(SHA_A, msgs={SHA_A: "x\n\nClaude-Session: ext-t"})
    )
    res = await resolve(r, "Acme/App", 7, context=ctx)
    assert (res.rule, res.session_ids, res.link_confidence) == ("trailer", ["t"], "high")
    assert res.provenance[0]["evidence"] == f"trailer:{SHA_A[:12]}"


async def test_commit_log_beats_sha_output():
    r = reader(sess("l"), sess("o"))
    r.commit_rows[SHA_A] = log_row(
        SHA_A,
        "l",
        "claude",
    )
    r.commit_rows[SHA_A] = CommitLogRow(SHA_A, "u1", "claude", "ext-l")
    r.sightings.append(("o", SHA_A[:7], REPO))
    res = await resolve(r, REPO, 7, context=PrContext(author_user_id="u1", commits=commits(SHA_A)))
    assert (res.rule, res.session_ids) == ("commit_log", ["l"])


async def test_commit_log_matches_user_and_tool_not_just_external_id():
    other_user = sess("l", user_id="u2")
    r = reader(other_user)
    r.commit_rows[SHA_A] = log_row(SHA_A, "l", "claude")  # user u1, tool claude
    assert (
        await resolve(r, REPO, 7, context=PrContext(author_user_id="u1", commits=commits(SHA_A)))
        is None
    )


async def test_human_commit_log_row_never_links_a_session():
    r = reader(sess("h"))
    r.commit_rows[SHA_A] = CommitLogRow(SHA_A, "u1", "human", "ext-h")
    assert (
        await resolve(r, REPO, 7, context=PrContext(author_user_id="u1", commits=commits(SHA_A)))
        is None
    )


async def test_sha_output_prefix_matches_full_pr_sha_in_repo_only():
    r = reader(sess("o"), sess("elsewhere"))
    r.sightings += [("o", SHA_A[:8], REPO), ("elsewhere", SHA_B[:7], "other/repo")]
    res = await resolve(
        r, REPO, 7, context=PrContext(author_user_id="u1", commits=commits(SHA_A, SHA_B))
    )
    assert (res.rule, res.session_ids) == ("sha_output", ["o"])
    assert res.provenance[0]["evidence"] == f"sha_output:{SHA_A[:12]}"


async def test_ambiguous_short_sha_is_not_guessed():
    a, b = "abcdef0" + "1" * 33, "abcdef0" + "2" * 33
    r = reader(sess("o"))
    r.sightings.append(("o", "abcdef0", REPO))
    assert (
        await resolve(r, REPO, 7, context=PrContext(author_user_id="u1", commits=commits(a, b)))
        is None
    )


async def test_commit_rules_fall_through_to_created_pr_then_branch():
    r = reader(
        sess("c"),
        sess("b"),
        links={
            PR_KEY: [
                SessionLink("c", "url", "high", "gh_pr_create"),
                SessionLink("b", "branch", "medium", "head_branch=x"),
            ]
        },
    )
    res = await resolve(r, REPO, 7, context=PrContext(author_user_id="u1", commits=commits(SHA_A)))
    assert (res.rule, res.session_ids) == ("created_pr", ["c"])
    r2 = reader(sess("b"), links={PR_KEY: [SessionLink("b", "branch", "medium", "hb")]})
    res2 = await resolve(
        r2, REPO, 7, context=PrContext(author_user_id="u1", commits=commits(SHA_A))
    )
    assert (res2.rule, res2.link_confidence) == ("head_branch", "medium")


async def test_fuzzy_is_last_and_medium():
    r = reader(sess("f"), sess("b"), links={PR_KEY: [SessionLink("b", "branch", "low", "hb")]})
    r.near.append(("u1", REPO, None, at(5), sess("f")))
    ctx = PrContext(commits=commits(SHA_A), author_user_id="u1")
    res = await resolve(r, REPO, 7, context=ctx)
    assert res.rule == "head_branch"  # a PR-level link still beats a fuzzy guess
    r.links = {}
    r._links = {}
    res = await resolve(r, REPO, 7, context=ctx)
    assert (res.rule, res.session_ids, res.link_confidence) == ("fuzzy", ["f"], "medium")


async def test_fuzzy_uses_commit_log_user_and_cwd_and_skips_human_commits():
    r = reader(sess("f"))
    r.near.append(("u9", "x/other", "/code/app", at(9), sess("f")))
    ctx = PrContext(author_user_id="u9", commits=commits(SHA_A))
    r.commit_rows[SHA_A] = CommitLogRow(
        SHA_A, "u9", "cursor", None, cwd="/code/app", committed_at=at(10)
    )
    res = await resolve(r, REPO, 7, context=ctx)
    assert (res.rule, res.session_ids) == ("fuzzy", ["f"])
    r.commit_rows[SHA_A] = CommitLogRow(
        SHA_A, "u9", "human", None, cwd="/code/app", committed_at=at(10)
    )
    assert await resolve(osess.MemoReader(r), REPO, 7, context=ctx) is None


async def test_fuzzy_window_excludes_sessions_idle_for_too_long():
    r = reader(sess("f"))
    r.near.append(("u1", REPO, None, at(10) - timedelta(minutes=31), sess("f")))
    ctx = PrContext(commits=commits(SHA_A), author_user_id="u1")  # SHA_A committed at(10)
    assert await resolve(r, REPO, 7, context=ctx) is None


async def test_line_level_prefers_the_session_behind_the_commented_line():
    r = reader(sess("s1"), sess("s2"))
    r.commit_rows[SHA_A] = log_row(SHA_A, "s1")
    r.commit_rows[SHA_B] = log_row(SHA_B, "s2")
    ctx = PrContext(author_user_id="u1", commits=commits(SHA_A, SHA_B), line_sha=SHA_B)
    res = await resolve(r, REPO, 7, context=ctx)
    assert (res.rule, res.session_ids) == ("commit_log@line", ["s2"])
    # Without the line, every PR commit's session is an originating session.
    res = await resolve(
        r, REPO, 7, context=PrContext(author_user_id="u1", commits=commits(SHA_A, SHA_B))
    )
    assert res.rule == "commit_log" and sorted(res.session_ids) == ["s1", "s2"]


async def test_line_level_falls_back_to_all_commits_when_line_commit_has_no_session():
    r = reader(sess("s1"))
    r.commit_rows[SHA_A] = log_row(SHA_A, "s1")
    res = await resolve(
        r,
        REPO,
        7,
        context=PrContext(author_user_id="u1", commits=commits(SHA_A, SHA_B), line_sha=SHA_B),
    )
    assert (res.rule, res.session_ids) == ("commit_log", ["s1"])


async def test_line_sha_outside_the_pr_is_ignored():
    r = reader(sess("s1"))
    r.commit_rows[SHA_A] = log_row(SHA_A, "s1")
    res = await resolve(
        r, REPO, 7, context=PrContext(author_user_id="u1", commits=commits(SHA_A), line_sha=SHA_C)
    )
    assert res.rule == "commit_log"


async def test_commit_session_rolls_up_to_its_human_root():
    child = sess(
        "sub",
        kind="spawned_subagent",
        parent_external_id="ext-root",
        session_class="subagent_session",
    )
    r = reader(child, sess("root"))
    r.commit_rows[SHA_A] = log_row(SHA_A, "sub", "claude")
    res = await resolve(r, REPO, 7, context=PrContext(author_user_id="u1", commits=commits(SHA_A)))
    assert res.session_ids == ["root"] and res.provenance[0]["session"] == "sub"


async def test_commit_session_steered_after_the_comment_falls_through():
    late = sess("late", started_at=at(120))
    r = reader(late, sess("c"), links={PR_KEY: [SessionLink("c", "url", "high", "gh_pr_create")]})
    r.commit_rows[SHA_A] = log_row(SHA_A, "late")
    res = await resolve(
        r, REPO, 7, before=at(60), context=PrContext(author_user_id="u1", commits=commits(SHA_A))
    )
    assert res.rule == "created_pr"


async def test_no_context_keeps_the_pr_level_behaviour_and_skips_commit_reads():
    r = reader(sess("c"), links={PR_KEY: [SessionLink("c", "url", "high", "gh_pr_create")]})
    res = await resolve(r, REPO, 7)
    assert res.rule == "created_pr" and r.calls == []


async def test_explain_unattributed_checks_author_telemetry():
    r = reader()
    ctx = PrContext(commits=commits(SHA_A), author_user_id="u1")
    assert await explain_unattributed(r, REPO, ctx) == "author_no_telemetry"
    r.users_with_sessions.add("u1")
    assert await explain_unattributed(r, REPO, ctx) == "no_match"
    assert await explain_unattributed(r, REPO, PrContext()) == "author_no_telemetry"


# ---------------------------------------------------------------- derivation wiring


class FakeSource:
    def __init__(self, commits_: list[PrCommit] | None, blame: dict | None = None) -> None:
        self._commits = commits_
        self._blame = blame or {}
        self.blamed: list[tuple[str, str, int]] = []

    async def commits(self, repo, number):  # type: ignore[no-untyped-def]
        return self._commits

    async def line_commit(self, repo, ref, path, line):  # type: ignore[no-untyped-def]
        self.blamed.append((ref, path, line))
        return self._blame.get((ref, path, line))

    async def aclose(self) -> None:
        return None


def inline(cid: str, **kw: Any) -> dict:
    row = crow(cid) | {
        "line": 12,
        "original_line": 10,
        "side": "RIGHT",
        "commit_id": "head",
        "original_commit_id": "orig",
        "pr_author_login": "alice",
        "author_user_id": "u1",
    }
    row.update(kw)
    return row


@respx.mock
async def test_process_batch_uses_line_blame_and_records_rules():
    respx.post(EVALUATE_URL).mock(return_value=httpx.Response(200, json=jev_ok()))
    r = reader(sess("s1"), sess("s2"))
    r.commit_rows[SHA_A] = log_row(SHA_A, "s1")
    r.commit_rows[SHA_B] = log_row(SHA_B, "s2")
    source = FakeSource(commits(SHA_A, SHA_B), {("orig", "a.py", 10): SHA_B})
    store = FakeStore([inline("c1")])
    stats = cod.RunStats()
    rows = await store.candidates("k", after_id=None, limit=10)
    await cod.process_batch(
        rows, store, r, JevClient("k", max_attempts=1), stats, commit_source=source
    )
    saved = store.saved["c1"]
    assert saved.originating_session_ids == ["s2"] and saved.link_rule == "commit_log@line"
    assert stats.rules == {"commit_log@line": 1}
    assert source.blamed == [("orig", "a.py", 10)]


async def test_process_batch_queues_reason_and_falls_back_to_stored_commits():
    r = reader()
    store = FakeStore([inline("c1")])
    store.commits[(REPO, 7)] = [PrCommit(SHA_A)]
    r.commit_rows[SHA_A] = CommitLogRow(SHA_A, "u1", "human")
    stats = cod.RunStats()
    rows = await store.candidates("k", after_id=None, limit=10)
    await cod.process_batch(
        rows, store, r, JevClient("k", max_attempts=1), stats, commit_source=FakeSource(None)
    )
    assert store.queue["c1"]["state"] == "no_session"
    assert store.queue["c1"]["reason"] == "written_by_hand"
    assert stats.unattributed == {"written_by_hand": 1}


def test_line_anchor_rules():
    assert cod._line_anchor(inline("c")) == ("orig", 10)
    assert cod._line_anchor(inline("c", original_commit_id=None)) == ("head", 12)
    assert cod._line_anchor(inline("c", side="LEFT")) is None
    assert cod._line_anchor(inline("c", path=None)) is None
    assert cod._line_anchor(inline("c", original_line=None, line=None)) is None


def test_run_stats_expose_rules_and_reasons():
    d = cod.RunStats(unattributed={"bot": 2}, rules={"trailer": 1}).as_dict()
    assert d["unattributed"] == {"bot": 2} and d["rules"] == {"trailer": 1}


# ---------------------------------------------------------------- GitHub source


def test_commit_from_api_keeps_full_message():
    item = {
        "sha": SHA_A.upper(),
        "author": {"login": "alice"},
        "commit": {
            "message": "x\n\nAgent-Session: s",
            "committer": {"date": "2026-09-20T10:00:00Z"},
            "author": {"email": "a@x"},
        },
        "parents": [{}],
    }
    c = commit_from_api(item)
    assert c.sha == SHA_A and c.author_login == "alice" and "Agent-Session" in c.message
    assert c.committed_at is not None
    assert commit_from_api({"sha": ""}) is None


def test_line_in_ranges():
    ranges = [(1, 9, SHA_A), (10, 12, SHA_B)]
    assert line_in_ranges(ranges, 10) == SHA_B and line_in_ranges(ranges, 13) is None


class _FakeClient:
    def __init__(self) -> None:
        self.blames = 0
        self.closed = False

    async def list_pr_commits(self, owner, repo, number):  # type: ignore[no-untyped-def]
        from neura.github.client import PaginatedResult

        return PaginatedResult(items=[{"sha": SHA_A, "commit": {"message": "m"}}], has_more=False)

    async def get_blame_ranges(self, owner, repo, ref, path):  # type: ignore[no-untyped-def]
        self.blames += 1
        if path == "boom.py":
            raise RuntimeError("graphql")
        return [(1, 50, SHA_A)]

    async def close(self) -> None:
        self.closed = True


async def test_github_source_caches_blames_degrades_and_closes():
    client = _FakeClient()

    async def resolve_client(owner):  # type: ignore[no-untyped-def]
        return client

    src = GitHubPrCommitSource(resolve_client, max_blames=2)
    assert [c.sha for c in await src.commits("Acme/App", 7)] == [SHA_A]
    assert await src.line_commit("acme/app", "ref", "a.py", 3) == SHA_A
    assert await src.line_commit("acme/app", "ref", "a.py", 40) == SHA_A
    assert client.blames == 1  # cached per (repo, ref, path)
    assert await src.line_commit("acme/app", "ref", "boom.py", 3) is None
    assert await src.line_commit("acme/app", "ref", "c.py", 3) is None  # over the cap
    assert client.blames == 2
    await src.aclose()
    assert client.closed


async def test_github_source_without_installation_returns_none():
    async def none(owner):  # type: ignore[no-untyped-def]
        return None

    src = GitHubPrCommitSource(none)
    assert await src.commits("acme/app", 1) is None
    assert await src.line_commit("acme/app", "r", "a.py", 1) is None


@respx.mock
async def test_client_blame_ranges_graphql():
    route = respx.post("https://api.github.com/graphql").mock(
        return_value=httpx.Response(
            200,
            json={
                "data": {
                    "repository": {
                        "object": {
                            "blame": {
                                "ranges": [
                                    {
                                        "startingLine": 1,
                                        "endingLine": 4,
                                        "commit": {"oid": SHA_A.upper()},
                                    },
                                    {
                                        "startingLine": 5,
                                        "endingLine": None,
                                        "commit": {"oid": SHA_B},
                                    },
                                ]
                            }
                        }
                    }
                }
            },
        )
    )
    async with GitHubClient(token="t") as gh:
        got = await gh.get_blame_ranges("acme", "app", "orig", "a.py")
    assert got == [(1, 4, SHA_A)]
    sent = route.calls[0].request.content.decode()
    assert "blame(path: $path)" in sent and '"ref":"orig"' in sent.replace(" ", "")


# ---------------------------------------------------------------- no cross-DB joins

_MAIN_TABLES = re.compile(r"\b(github_\w+|user_identity_links|users)\b")
_TELEMETRY_TABLES = re.compile(r"\btelemetry_\w+\b")


def test_telemetry_reader_sql_never_names_main_db_tables():
    src = inspect.getsource(AsyncpgTelemetryReader)
    sql = " ".join(re.findall(r'"([^"]*)"', src))
    assert "telemetry_commits" in sql and "telemetry_session_commits" in sql
    assert not _MAIN_TABLES.search(sql)


def test_main_store_sql_never_names_telemetry_tables():
    src = inspect.getsource(cod.MainStore) + cod._CANDIDATES_SQL + cod._ENQUEUE_SQL
    assert "github_pr_commits" in src
    assert not _TELEMETRY_TABLES.search(src)


def test_migration_078_chains_and_constrains_reasons(monkeypatch: pytest.MonkeyPatch) -> None:
    import importlib.util
    from pathlib import Path
    from unittest.mock import MagicMock

    path = (
        Path(__file__).resolve().parents[1]
        / "src/neura/db/migrations/versions/078_comment_unattributed_reason.py"
    )
    spec = importlib.util.spec_from_file_location("m078", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    op = MagicMock()
    op.get_bind.return_value.dialect.name = "postgresql"
    monkeypatch.setattr(module, "op", op)
    assert module.down_revision == "077_github_pr_comment_objective"
    assert len(module.revision) <= 32
    module.upgrade()
    sql = [str(c.args[0]) for c in op.method_calls if c[0] == "execute"]
    assert sql[0].startswith("SET LOCAL lock_timeout")
    assert all(r in sql[1] for r in UNATTRIBUTED_REASONS)


# ---------------------------------------------------------------- review round 1 regressions


async def test_trailer_cannot_select_another_users_session():
    r = reader(sess("victim", user_id="u2"))
    ctx = PrContext(
        commits=commits(SHA_A, msgs={SHA_A: "x\n\nAgent-Session: ext-victim"}),
        author_user_id="u1",
    )
    assert await resolve(r, REPO, 7, context=ctx) is None
    ctx.author_user_id = "u2"  # the author's own session: accepted
    assert (await resolve(r, REPO, 7, context=ctx)).rule == "trailer"


async def test_unlinked_author_fails_closed_on_every_commit_rule():
    r = reader(sess("t"))
    r.commit_rows[SHA_A] = CommitLogRow(SHA_A, "u1", "claude", "ext-t")
    r.sightings.append(("t", SHA_A[:7], REPO))
    ctx = PrContext(commits=commits(SHA_A, msgs={SHA_A: "x\n\nClaude-Session: ext-t"}))
    assert await resolve(r, REPO, 7, context=ctx) is None
    r.commit_rows[SHA_A] = CommitLogRow(SHA_A, "u1", "human")
    # The unverified hook row cannot claim "by hand"; the trailer still says an agent made it.
    assert await explain_unattributed(r, REPO, ctx) == "tool_not_captured"


async def test_commits_after_the_comment_are_ignored():
    r = reader(sess("orig"), sess("fix"))
    r.commit_rows[SHA_A] = log_row(SHA_A, "orig")
    r.commit_rows[SHA_B] = log_row(SHA_B, "fix")
    ctx = PrContext(
        author_user_id="u1",
        commits=[PrCommit(SHA_A, committed_at=at(10)), PrCommit(SHA_B, committed_at=at(90))],
    )
    res = await resolve(r, REPO, 7, before=at(60), context=ctx)
    assert res.session_ids == ["orig"]
    ctx.line_sha = SHA_B  # blame pointing at a post-comment commit is ignored too
    assert (await resolve(r, REPO, 7, before=at(60), context=ctx)).rule == "commit_log"


async def test_human_line_commit_is_terminal():
    r = reader(sess("s1"))
    r.commit_rows[SHA_A] = log_row(SHA_A, "s1")
    r.commit_rows[SHA_B] = CommitLogRow(SHA_B, "u1", "human")
    ctx = PrContext(commits=commits(SHA_A, SHA_B), line_sha=SHA_B, author_user_id="u1")
    assert await resolve(r, REPO, 7, context=ctx) is None
    r.users_with_sessions.add("u1")
    assert await explain_unattributed(r, REPO, ctx) == "written_by_hand"


async def test_line_scope_keeps_prefix_uniqueness_across_all_pr_commits():
    a, b = "abcdef0" + "1" * 33, "abcdef0" + "2" * 33
    r = reader(sess("o"))
    r.sightings.append(("o", "abcdef0", REPO))
    ctx = PrContext(author_user_id="u1", commits=commits(a, b), line_sha=b)
    assert await resolve(r, REPO, 7, context=ctx) is None


async def test_commit_log_row_from_another_reporter_is_ignored():
    r = reader(sess("evil", user_id="u9"), sess("mine"))
    r.commit_rows[SHA_A] = CommitLogRow(SHA_A, "u9", "claude", "ext-evil")
    ctx = PrContext(commits=commits(SHA_A), author_user_id="u1")
    assert await resolve(r, REPO, 7, context=ctx) is None
    r.commit_rows[SHA_A] = CommitLogRow(SHA_A, "u9", "human")  # forged "by hand"
    r.users_with_sessions.add("u1")
    assert await explain_unattributed(r, REPO, ctx) == "no_match"


async def test_sha_output_from_another_users_session_is_ignored():
    r = reader(sess("evil", user_id="u9"))
    r.sightings.append(("evil", SHA_A[:7], REPO))
    ctx = PrContext(commits=commits(SHA_A), author_user_id="u1")
    assert await resolve(r, REPO, 7, context=ctx) is None
    ctx.author_user_id = "u9"
    assert (await resolve(r, REPO, 7, context=ctx)).rule == "sha_output"


@respx.mock
async def test_reattribute_refreshes_sessions_without_re_asking_jev():
    route = respx.post(EVALUATE_URL).mock(return_value=httpx.Response(200, json=jev_ok()))
    r = reader(sess("b"), links={PR_KEY: [SessionLink("b", "branch", "medium", "hb")]})
    r._prompts["c"] = list(r._prompts["b"])  # same prompts reached via a stronger rule
    store = FakeStore([inline("c1")])
    jev = JevClient("k", max_attempts=1)
    await cod.run(store, r, jev)
    assert store.saved["c1"].link_rule == "head_branch" and route.call_count == 1
    r._sessions["c"] = sess("c")
    r.commit_rows[SHA_A] = log_row(SHA_A, "c")
    store.commits[(REPO, 7)] = [PrCommit(SHA_A, committed_at=at(1))]
    await cod.run(store, r, jev)  # without the flag: not a candidate
    assert store.saved["c1"].link_rule == "head_branch"
    await cod.run(store, r, jev, reattribute=True)
    assert store.saved["c1"].originating_session_ids == ["c"]
    assert store.saved["c1"].link_rule == "commit_log"


@respx.mock
async def test_reattribution_to_no_session_drops_the_stale_evaluation():
    respx.post(EVALUATE_URL).mock(return_value=httpx.Response(200, json=jev_ok()))
    r = reader(sess("b"), links={PR_KEY: [SessionLink("b", "branch", "medium", "hb")]})
    store = FakeStore([inline("c1")])
    jev = JevClient("k", max_attempts=1)
    await cod.run(store, r, jev)
    assert "c1" in store.saved
    r._links = {}
    await cod.run(store, r, jev, reattribute=True)
    assert "c1" not in store.saved and store.queue["c1"]["state"] == "no_session"


async def test_main_store_no_session_enqueue_deletes_objective_in_one_transaction():
    class Conn:
        def __init__(self) -> None:
            self.sql: list[str] = []

        def transaction(self):  # type: ignore[no-untyped-def]
            conn = self

            class T:
                async def __aenter__(self):  # type: ignore[no-untyped-def]
                    conn.sql.append("BEGIN")

                async def __aexit__(self, *a):  # type: ignore[no-untyped-def]
                    conn.sql.append("COMMIT")

            return T()

        async def execute(self, sql, *args):  # type: ignore[no-untyped-def]
            self.sql.append(sql.split()[0])

    c = Conn()
    await cod.MainStore(c).enqueue("x", "no_session", None, "bot")
    assert c.sql == ["BEGIN", "DELETE", "INSERT", "COMMIT"]
    c.sql.clear()
    await cod.MainStore(c).enqueue("x", "retry", "e")
    assert c.sql == ["BEGIN", "INSERT", "COMMIT"]
