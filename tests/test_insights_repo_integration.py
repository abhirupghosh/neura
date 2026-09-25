"""Integration tests for the project-033 insight queries (live Postgres, opt-in).

* Telemetry half: ``TELEMETRY_TEST_DATABASE_URL`` (Timescale, telemetry migrations at head).
  Seeds sessions, jev prompt scores, outcomes and failure modes, then checks
  :class:`ProductivityRepository`'s insight reads.
* Main-DB half: ``GITHUB_CACHE_TEST_DATABASE_URL`` (main migrations at head, >= 077).
  Seeds PRs, comments, facts and objective rows, then checks
  :class:`ProductivityGithubRepository`'s review reads.

Both halves TRUNCATE the tables they seed — point them at throwaway databases.
"""

from __future__ import annotations

import json
import os
import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from urllib.parse import unquote, urlparse

import asyncpg
import pytest
import pytest_asyncio

from neura.db.connection import DatabasePool
from neura.db.repositories.productivity_repo import (
    ProductivityGithubRepository,
    ProductivityRepository,
)

_TEL = os.environ.get("TELEMETRY_TEST_DATABASE_URL")
_MAIN = os.environ.get("GITHUB_CACHE_TEST_DATABASE_URL")

T0 = datetime(2026, 9, 10, 12, tzinfo=UTC)
START, END = T0 - timedelta(days=5), T0 + timedelta(days=5)


async def _pool(dsn: str) -> DatabasePool:
    url = urlparse(dsn.replace("postgresql+asyncpg://", "postgresql://", 1))
    pool = DatabasePool(
        host=url.hostname or "localhost",
        port=url.port or 5432,
        user=unquote(url.username or ""),
        password=unquote(url.password or ""),
        db=url.path.lstrip("/"),
        minsize=1,
        maxsize=2,
    )
    await pool.connect()
    return pool


# ---------------------------------------------------------------- telemetry


@pytest_asyncio.fixture
async def tel() -> AsyncIterator[tuple[ProductivityRepository, asyncpg.Pool]]:
    assert _TEL is not None
    pool = await _pool(_TEL)
    assert pool.pool is not None
    async with pool.pool.acquire() as c:
        await c.execute("TRUNCATE telemetry_sessions, telemetry_devices CASCADE")
    try:
        yield ProductivityRepository(pool), pool.pool
    finally:
        await pool.disconnect()


async def _seed_session(c, user: str, *, outcome: str | None, modes: dict[str, float]) -> str:
    sid = await c.fetchval(
        "INSERT INTO telemetry_sessions (user_id, tool, external_session_id, started_at, "
        "last_event_at) VALUES ($1, 'claude', $2, $3, $4) RETURNING id::text",
        user,
        f"ext-{uuid.uuid4()}",
        T0 - timedelta(hours=1),
        T0,
    )
    await c.execute(
        "INSERT INTO telemetry_fact_productivity_sessions (session_id, user_id, tool, "
        "session_class, repo_label, first_active_at, last_active_at, active_minutes, "
        "active_minute_list, human_prompts, prompt_chars) "
        "VALUES ($1::uuid, $2, 'claude', 'interactive', 'neura', $3, $4, 0, '{}', 2, 20)",
        sid,
        user,
        T0 - timedelta(hours=1),
        T0,
    )
    if outcome:
        await c.execute(
            "INSERT INTO telemetry_fact_session_outcomes (session_id, question_set, input_hash, "
            "outcome, outcome_probs, outcome_confidence) VALUES ($1::uuid, 'q', 'h', $2, "
            "'{}'::jsonb, 0.8)",
            sid,
            outcome,
        )
    for mode, prob in modes.items():
        await c.execute(
            "INSERT INTO telemetry_fact_session_failure_modes (session_id, mode, rule_version, "
            "user_id, tool, repo_label, count, jev_prob) "
            "VALUES ($1::uuid, $2, 'v1', $3, 'claude', 'neura', 1, $4)",
            sid,
            mode,
            user,
            prob,
        )
    return sid


async def _seed_prompt(
    c, sid, user, idx, *, spec, probs, task="bugfix", kind="human", words=12, text=None
):
    """``words`` defaults to the task-prompt minimum so later prompts count unless set."""
    at = T0 - timedelta(minutes=30 - idx)
    await c.execute(
        "INSERT INTO telemetry_fact_prompts (session_id, prompt_index, user_id, occurred_at, "
        "tool, repo_label, kind, chars, words, length_bucket, agent_run_sec, preview) "
        "VALUES ($1::uuid, $2, $3, $4, 'claude', 'neura', $5, 10, $6, 'b', 60, $7)",
        sid,
        idx,
        user,
        at,
        kind,
        words,
        text if text is not None else f"prompt {idx}",
    )
    await c.execute(
        "INSERT INTO telemetry_fact_prompt_features (session_id, prompt_index, user_id, "
        "occurred_at, tool, repo_label, kind, rule_version, chars, words, length_bin, mood, "
        "specificity_score, matches) VALUES ($1::uuid, $2, $3, $4, 'claude', 'neura', $5, "
        "'v', 10, 2, 'b', 'imperative', 10, $6::jsonb)",
        sid,
        idx,
        user,
        at,
        kind,
        json.dumps({"path_ref": ["src/a.py"]}),
    )
    await c.execute(
        "INSERT INTO telemetry_fact_prompt_jev (session_id, prompt_index, question_set, "
        "input_hash, answers, spec_score, spec_criteria_probs, task_type) "
        "VALUES ($1::uuid, $2, 'q', 'h', '{}'::jsonb, $3, $4::jsonb, $5)",
        sid,
        idx,
        spec,
        json.dumps(probs),
        task,
    )


@pytest.mark.skipif(_TEL is None, reason="Set TELEMETRY_TEST_DATABASE_URL to opt in.")
async def test_telemetry_insight_queries(tel):
    repo, pool = tel
    async with pool.acquire() as c:
        s1 = await _seed_session(c, "u1", outcome="satisfied", modes={"search_loop": 0.9})
        s2 = await _seed_session(c, "u1", outcome=None, modes={"retry_spiral": 0.1})
        s3 = await _seed_session(c, "u2", outcome="partial", modes={})
        await _seed_prompt(c, s1, "u1", 0, spec=0.8, probs={"says_how_to_verify": 0.9})
        await _seed_prompt(c, s1, "u1", 1, spec=0.4, probs={"says_how_to_verify": 0.1},
                           task="feature")  # fmt: skip
        await _seed_prompt(c, s1, "u1", 2, spec=0.9, probs={}, kind="slash")
        await _seed_prompt(c, s2, "u1", 0, spec=0.2, probs={"gives_context": 0.7})
        await _seed_prompt(c, s3, "u2", 0, spec=0.6, probs={})

    rows = await repo.insight_prompt_rows(["u1"], START, END)
    by = {(r["session_id"], r["task_type"]): r for r in rows}
    assert set(by) == {(s1, "bugfix"), (s1, "feature"), (s2, "bugfix")}
    assert by[(s1, "bugfix")]["n"] == 1 and by[(s1, "bugfix")]["c_says_how_to_verify"] == 1
    assert by[(s2, "bugfix")]["c_gives_context"] == 1
    assert len(await repo.insight_prompt_rows(None, START, END)) == 4

    sessions = {r["session_id"]: r for r in await repo.insight_sessions(["u1"], START, END)}
    assert sessions[s1]["outcome"] == "satisfied" and list(sessions[s1]["modes"]) == ["search_loop"]
    assert sessions[s2]["outcome"] is None and list(sessions[s2]["modes"]) == []

    page = await repo.insight_prompt_examples(
        ["u1"], START, END, missing_criterion=None, task_type=None, descending=False,
        cursor=None, limit=2,
    )  # fmt: skip
    assert [(r["session_id"], r["prompt_index"]) for r in page] == [(s2, 0), (s1, 1)]
    assert page[0]["preview"] == "prompt 0"
    nxt = await repo.insight_prompt_examples(
        ["u1"], START, END, missing_criterion=None, task_type=None, descending=False,
        cursor=(page[-1]["spec_score"], page[-1]["session_id"], page[-1]["prompt_index"]),
        limit=5,
    )  # fmt: skip
    assert [(r["session_id"], r["prompt_index"]) for r in nxt] == [(s1, 0)]
    missing = await repo.insight_prompt_examples(
        ["u1"], START, END, missing_criterion="says_how_to_verify", task_type="bugfix",
        descending=True, cursor=None, limit=5,
    )  # fmt: skip
    assert [(r["session_id"], r["prompt_index"]) for r in missing] == [(s2, 0)]

    previews = await repo.first_prompt_previews([s1, s2, "not-a-uuid"])
    assert previews == {s1: "prompt 0", s2: "prompt 0"}

    hourly = await repo.insight_hourly(["u1"], START, END)
    prompts = [r for r in hourly if r["kind"] == "prompts"]
    sess = [r for r in hourly if r["kind"] == "sessions"]
    assert sum(r["jev_prompts"] for r in prompts) == 3
    assert sum(r["verify_prompts"] for r in prompts) == 1
    assert sum(r["rated_sessions"] for r in sess) == 1
    assert sum(r["satisfied_sessions"] for r in sess) == 1
    assert sum(r["confirmed_modes"] for r in sess) == 1
    assert all(r["hour"].tzinfo is not None for r in hourly)

    # Full text: user_message events near a stored prompt time, tool results dropped in SQL.
    async with pool.acquire() as c:
        for seq, (sid, at, content) in enumerate(
            [
                (s1, T0 - timedelta(minutes=30), "the full first prompt, much longer"),
                (s1, T0 - timedelta(minutes=30), [{"type": "tool_result", "content": "x"}]),
                (s1, T0 - timedelta(minutes=10), "far away in time"),
                (s3, T0 - timedelta(minutes=30), "other user's prompt"),
            ]
        ):
            await c.execute(
                "INSERT INTO telemetry_events (session_id, seq, idempotency_key, type, payload, "
                "occurred_at) VALUES ($1::uuid, $2, $3, 'user_message', $4::jsonb, $5)",
                sid,
                seq,
                f"k-{uuid.uuid4()}",
                json.dumps({"userType": "external", "message": {"content": content}}),
                at,
            )
    ev = await repo.prompt_event_rows([(s1, T0 - timedelta(minutes=30)), ("bad", T0)])
    assert len(ev) == 1 and ev[0]["session_id"] == s1
    payload = ev[0]["payload"]
    payload = json.loads(payload) if isinstance(payload, str) else payload
    assert payload["message"]["content"] == "the full first prompt, much longer"

    before = await repo.session_prompts([s1, s2], T0 - timedelta(minutes=29, seconds=30))
    assert [(r["session_id"], r["prompt_index"]) for r in before] == [(s1, 0), (s2, 0)]
    assert len(await repo.session_prompts([s1], None)) == 2  # the slash prompt is excluded
    # Scoped to the prompt owner; owners resolve without reading any text.
    assert await repo.session_owners([s1, s3, "bad"]) == {s1: "u1", s3: "u2"}
    assert await repo.session_prompts([s1, s3], None, user_ids=["u2"]) == [
        r for r in await repo.session_prompts([s3], None)
    ]
    assert await repo.session_prompts([s1], None, user_ids=["u2"]) == []


@pytest.mark.skipif(_TEL is None, reason="Set TELEMETRY_TEST_DATABASE_URL to opt in.")
async def test_clarity_reads_count_only_task_prompts(tel):
    repo, pool = tel
    long_ask = "please also add a regression test for the empty cursor case in the drawer"
    long_ok = "ok ok ok yes yes yes lgtm lgtm ship it ship it thanks!"
    async with pool.acquire() as c:
        sid = await _seed_session(c, "u1", outcome="satisfied", modes={})
        # First prompt counts even though it is short.
        await _seed_prompt(c, sid, "u1", 0, spec=0.9, probs={}, words=3, text="fix the bug")
        await _seed_prompt(c, sid, "u1", 1, spec=0.1, probs={}, words=1, text="continue")
        await _seed_prompt(c, sid, "u1", 2, spec=0.1, probs={}, words=5,
                           text="ok go ahead and push")  # fmt: skip
        await _seed_prompt(c, sid, "u1", 3, spec=0.1, probs={}, words=12, text=long_ok)
        await _seed_prompt(c, sid, "u1", 4, spec=0.5, probs={}, words=15, text=long_ask)

    rows = await repo.insight_prompt_rows(["u1"], START, END)
    assert sum(r["n"] for r in rows) == 2
    assert sum(float(r["spec_sum"]) for r in rows) == pytest.approx(1.4)

    hourly = [r for r in await repo.insight_hourly(["u1"], START, END) if r["kind"] == "prompts"]
    assert sum(r["jev_prompts"] for r in hourly) == 2

    page = await repo.insight_prompt_examples(
        ["u1"], START, END, missing_criterion=None, task_type=None, descending=False,
        cursor=None, limit=10,
    )  # fmt: skip
    assert [r["prompt_index"] for r in page] == [4, 0]
    assert {r["preview"] for r in page} == {"fix the bug", long_ask}


# ---------------------------------------------------------------- main DB


@pytest_asyncio.fixture
async def main_db() -> AsyncIterator[tuple[ProductivityGithubRepository, asyncpg.Pool]]:
    assert _MAIN is not None
    pool = await _pool(_MAIN)
    assert pool.pool is not None
    async with pool.pool.acquire() as c:
        await c.execute("TRUNCATE github_prs CASCADE")
    try:
        yield ProductivityGithubRepository(pool), pool.pool
    finally:
        await pool.disconnect()


async def _pr(c, number: int, author: str, created: datetime) -> str:
    return await c.fetchval(
        "INSERT INTO github_prs (repo_full_name, pr_number, title, author_login, url, "
        "created_at_remote) VALUES ('org/neura', $1, $2, $3, $4, $5) RETURNING id::text",
        number,
        f"PR {number}",
        author,
        f"https://github.com/org/neura/pull/{number}",
        created,
    )


async def _comment(c, pr_id: str, gh_id: int, cls: str, kind: str = "human", **obj) -> str:
    cid = await c.fetchval(
        "INSERT INTO github_pr_comments (pr_id, github_comment_id, kind, author_login, body, "
        "path, created_at_remote) VALUES ($1::uuid, $2, 'review_comment', 'rev', $3, "
        "'src/a.py', $4) RETURNING id::text",
        pr_id,
        gh_id,
        f"comment {gh_id}",
        T0,
    )
    await c.execute(
        "INSERT INTO github_pr_comment_facts (comment_id, pr_id, class, rule_id, rule_version, "
        "reviewer_kind) VALUES ($1::uuid, $2::uuid, $3, 'r', 2, $4)",
        cid,
        pr_id,
        cls,
        kind,
    )
    if obj:
        await c.execute(
            "INSERT INTO github_pr_comment_objective (comment_id, pr_id, question_set, "
            "originating_session_ids, link_confidence, preventable_p, missing) "
            "VALUES ($1::uuid, $2::uuid, 'q', $3, 'high', $4, $5)",
            cid,
            pr_id,
            obj["sessions"],
            obj["p"],
            obj["missing"],
        )
    return cid


@pytest.mark.skipif(_MAIN is None, reason="Set GITHUB_CACHE_TEST_DATABASE_URL to opt in.")
async def test_review_insight_queries(main_db):
    repo, pool = main_db
    async with pool.acquire() as c:
        p1 = await _pr(c, 1, "Me-GH", T0)
        p2 = await _pr(c, 2, "someone", T0)
        await _pr(c, 3, "me-gh", T0 - timedelta(days=1))
        linked = await _comment(c, p1, 11, "defect", sessions=["s-1"], p=0.8, missing="context")
        await _comment(c, p1, 12, "design")
        await _comment(c, p1, 13, "nit")  # ineligible class
        await _comment(c, p1, 14, "defect", kind="ci_bot")  # ineligible reviewer
        await _comment(c, p2, 21, "defect")  # someone else's PR

    rows = await repo.review_comments(["me-gh"], START, END)
    assert len(rows) == 2
    by_id = {r["comment_id"]: r for r in rows}
    r = by_id[linked]
    assert r["evaluated"] is True and r["preventable_p"] == 0.8 and r["missing"] == "context"
    assert list(r["originating_session_ids"]) == ["s-1"]
    assert r["pr_author"] == "me-gh" and r["pr_number"] == 1 and r["class"] == "defect"
    other = next(v for k, v in by_id.items() if k != linked)
    assert other["evaluated"] is False and list(other["originating_session_ids"]) == []

    counts = {r["pr_number"]: r for r in await repo.eligible_comment_counts(["ME-GH"], START, END)}
    assert counts[1]["eligible_comments"] == 2 and counts[3]["eligible_comments"] == 0
    assert 2 not in counts


@pytest.mark.skipif(_MAIN is None, reason="Set GITHUB_CACHE_TEST_DATABASE_URL to opt in.")
async def test_review_comments_dedupe_project_fanout(main_db):
    repo, pool = main_db
    async with pool.acquire() as c:
        await c.execute("DELETE FROM projects WHERE project_id IN ('proj-a', 'proj-b')")
        for pid in ("proj-a", "proj-b"):
            await c.execute(
                "INSERT INTO projects (project_id, project_slug, linear_project_id, "
                "notion_root_page_id) VALUES ($1, $1, '', '')",
                pid,
            )
        # The same PR cached once per linked project, and the comment once per PR row.
        rows = []
        for pid in ("proj-a", "proj-b"):
            rows.append(await _pr(c, 7, "me-gh", T0))
            await c.execute(
                "UPDATE github_prs SET project_id = $1 WHERE id = $2::uuid", pid, rows[-1]
            )
        await _comment(c, rows[0], 71, "defect")
        evaluated = await _comment(c, rows[1], 71, "defect", sessions=["s-7"], p=0.9,
                                   missing="context")  # fmt: skip

    got = await repo.review_comments(["me-gh"], START, END)
    assert len(got) == 1
    assert got[0]["comment_id"] == evaluated and got[0]["evaluated"] is True


@pytest.mark.skipif(_MAIN is None, reason="Set GITHUB_CACHE_TEST_DATABASE_URL to opt in.")
async def test_review_comments_take_the_latest_question_set_version(main_db):
    """v1 and v2 rows coexist (migration 079); readers see v2, the job skips it."""
    from neura.github.comment_objective_derivation import MainStore

    repo, pool = main_db
    async with pool.acquire() as c:
        p1 = await _pr(c, 1, "me-gh", T0)
        cid = await _comment(c, p1, 11, "defect", sessions=["s-1"], p=0.1, missing="none")
        await c.execute(
            "UPDATE github_pr_comment_objective SET question_set = 'comment_objective.v1' "
            "WHERE comment_id = $1::uuid",
            cid,
        )
        for qs, p in (("comment_objective.v2", 0.8), ("comment_objective.v10", 0.6)):
            await c.execute(
                "INSERT INTO github_pr_comment_objective (comment_id, pr_id, question_set, "
                "originating_session_ids, link_confidence, preventable_p, missing, "
                "comment_valid_p, evaluated_at) VALUES ($1::uuid, $2::uuid, $3, '{s-1}', "
                "'high', $4, 'context', 0.9, now() - interval '1 day')",
                cid,
                p1,
                qs,
                p,
            )
        await c.execute(
            "UPDATE github_pr_comments SET is_resolved = true, diff_hunk = '@@ +1 @@' "
            "WHERE id = $1::uuid",
            cid,
        )
        pending_v10 = await MainStore(c).candidates(
            "comment_objective.v10", after_id=None, limit=10
        )
        pending_v3 = await MainStore(c).candidates("comment_objective.v3", after_id=None, limit=10)
        rollup = await c.fetch("SELECT comments_evaluated, preventable_count FROM "
                               "github_pr_comment_objective_rollup")  # fmt: skip

    rows = await repo.review_comments(["me-gh"], START, END)
    assert len(rows) == 1
    r = rows[0]
    # Numeric version order: v10 beats v2 beats v1.
    assert r["question_set"] == "comment_objective.v10" and r["preventable_p"] == 0.6
    assert r["comment_valid_p"] == 0.9 and r["is_resolved"] is True
    assert r["later_commits"] == 0 and r["pr_final"] is False
    assert [p["comment_id"] for p in pending_v3] == [cid]
    assert pending_v3[0]["diff_hunk"] == "@@ +1 @@"
    assert pending_v3[0]["prev_question_set"] is None
    # The comment row was touched after the v10 evaluation (UPDATE above): still pending,
    # with the current version's hash available for the no-op check.
    assert pending_v10 and pending_v10[0]["prev_question_set"] == "comment_objective.v10"
    # Rollup counts one row per comment (latest version).
    assert [(x["comments_evaluated"], x["preventable_count"]) for x in rollup] == [(1, 1)]
    async with pool.acquire() as c:
        await c.execute(
            "UPDATE github_pr_comment_objective SET comment_valid_p = 0.1 "
            "WHERE question_set = 'comment_objective.v10'"
        )
        r2 = await c.fetchrow("SELECT preventable_count, noise_count FROM "
                              "github_pr_comment_objective_rollup")  # fmt: skip
    assert (r2["preventable_count"], r2["noise_count"]) == (0, 1)


@pytest.mark.skipif(_MAIN is None, reason="Set GITHUB_CACHE_TEST_DATABASE_URL to opt in.")
async def test_fanout_copy_with_newer_version_wins(main_db):
    repo, pool = main_db
    async with pool.acquire() as c:
        await c.execute("DELETE FROM projects WHERE project_id IN ('proj-a', 'proj-b')")
        ids = []
        for pid in ("proj-a", "proj-b"):
            await c.execute(
                "INSERT INTO projects (project_id, project_slug, linear_project_id, "
                "notion_root_page_id) VALUES ($1, $1, '', '')",
                pid,
            )
            ids.append(await _pr(c, 8, "me-gh", T0))
            await c.execute(
                "UPDATE github_prs SET project_id = $1 WHERE id = $2::uuid", pid, ids[-1]
            )
        a = await _comment(c, ids[0], 81, "defect", sessions=["s"], p=0.1, missing="none")
        b = await _comment(c, ids[1], 81, "defect", sessions=["s"], p=0.9, missing="context")
        for cid, qs in ((a, "comment_objective.v1"), (b, "comment_objective.v2")):
            await c.execute(
                "UPDATE github_pr_comment_objective SET question_set = $2 "
                "WHERE comment_id = $1::uuid",
                cid,
                qs,
            )
    got = await repo.review_comments(["me-gh"], START, END)
    assert len(got) == 1 and got[0]["question_set"] == "comment_objective.v2"
