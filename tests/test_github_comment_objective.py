"""Project 033 §6: could the prompt have prevented this review comment?

Covers the question set / state (``neura.github.comment_objective``), the
originating-session resolver (``neura.telemetry.originating_sessions``) against
an in-memory reader, and the evaluation driver
(``neura.github.comment_objective_derivation``) against an in-memory store with
jev mocked by respx.
"""

from __future__ import annotations

import importlib
import json
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import pytest
import respx

from neura.github import comment_objective_derivation as cod
from neura.github.comment_objective import (
    ELIGIBLE_CLASSES,
    QUESTION_SET_V1,
    CommentInput,
    PrInput,
    Prompt,
    build_state,
    is_eligible,
    select_prompts,
    to_row,
)
from neura.queue.jobs import comment_objective as job
from neura.telemetry.commit_attribution import CommitLogRow, PrCommit
from neura.telemetry.jev import EVALUATE_URL, JevClient, JevResult
from neura.telemetry.originating_sessions import (
    SessionLink,
    SessionMeta,
    human_prompts_from_rows,
    resolve,
)

T0 = datetime(2026, 9, 20, 10, 0, tzinfo=UTC)


def at(minutes: float) -> datetime:
    return T0 + timedelta(minutes=minutes)


# ---------------------------------------------------------------- fakes


class FakeReader:
    def __init__(
        self,
        links: dict[tuple[str, str, int], list[SessionLink]],
        sessions: Sequence[SessionMeta],
        prompts: dict[str, list[Prompt]],
    ) -> None:
        self._links = links
        self._sessions = {s.id: s for s in sessions}
        self._prompts = prompts
        self.prompt_loads: list[str] = []
        self.fail = False
        # Commit evidence (project 033 commit attribution).
        self.commit_rows: dict[str, CommitLogRow] = {}
        self.sightings: list[tuple[str, str, str]] = []  # (session_id, short_sha, repo)
        self.near: list[tuple[str, str, str | None, datetime, SessionMeta]] = []
        self.users_with_sessions: set[str] = set()
        self.calls: list[str] = []

    async def links_for_pr(self, owner: str, name: str, number: int) -> list[SessionLink]:
        if self.fail:
            raise RuntimeError("telemetry down")
        return list(self._links.get((owner, name, number), []))

    async def sessions(self, ids: Sequence[str]) -> dict[str, SessionMeta]:
        return {i: self._sessions[i] for i in ids if i in self._sessions}

    async def sessions_by_external(self, keys):  # type: ignore[no-untyped-def]
        out = {}
        for k in keys:
            for s in self._sessions.values():
                if (s.user_id, s.tool, s.external_session_id) == k:
                    out[k] = s
        return out

    async def prompts(self, sessions: Sequence[SessionMeta]) -> dict[str, list[Prompt]]:
        self.prompt_loads += [s.id for s in sessions]
        return {s.id: list(self._prompts.get(s.id, [])) for s in sessions}

    async def commit_log(self, repo, shas, user_id=None):  # type: ignore[no-untyped-def]
        self.calls.append("commit_log")
        return {
            s: self.commit_rows[s]
            for s in shas
            if s in self.commit_rows and user_id in (None, self.commit_rows[s].user_id)
        }

    async def session_commit_sightings(self, repo, prefixes):  # type: ignore[no-untyped-def]
        self.calls.append("sightings")
        return [
            (sid, short) for sid, short, r in self.sightings if r == repo and short[:7] in prefixes
        ]

    async def sessions_by_external_id(self, external_ids):  # type: ignore[no-untyped-def]
        out: dict[str, list[SessionMeta]] = {}
        for e in external_ids:
            hits = [s for s in self._sessions.values() if s.external_session_id == e]
            if hits:
                out[e] = hits
        return out

    async def sessions_near(self, user_id, repo, cwd, at_, window):  # type: ignore[no-untyped-def]
        return [
            m
            for u, r, c, last, m in self.near
            if u == user_id
            and (r == repo or (cwd is not None and c == cwd))
            and at_ - window <= last
            and (m.started_at is None or m.started_at <= at_)
        ]

    async def user_has_sessions(self, user_id: str) -> bool:
        return user_id in self.users_with_sessions


def sess(sid: str, **kw: Any) -> SessionMeta:
    base: dict[str, Any] = {
        "id": sid,
        "user_id": "u1",
        "tool": "claude",
        "external_session_id": f"ext-{sid}",
        "kind": "human_root",
        "family_id": f"ext-{sid}",
        "session_class": "interactive",
        "last_event_at": T0,
    }
    base.update(kw)
    return SessionMeta(**base)


def prompt(sid: str, minutes: float, text: str) -> Prompt:
    return Prompt(session_id=sid, occurred_at=at(minutes), text=text)


PR_KEY = ("acme", "app", 7)


# ---------------------------------------------------------------- question set


def test_eligibility_skips_nits_acks_questions_and_ci_bots() -> None:
    assert {"spec_mismatch", "defect", "missing_tests", "design"} == ELIGIBLE_CLASSES
    assert is_eligible("defect", "ai_reviewer")
    assert is_eligible("spec_mismatch", "human")
    assert is_eligible("design", None)
    for klass in ("nit", "ack", "question", "other", "docs", "excluded"):
        assert not is_eligible(klass, "human")
    assert not is_eligible("defect", "ci_bot")


def test_question_set_v1_shape() -> None:
    q = QUESTION_SET_V1.questions
    assert QUESTION_SET_V1.key == "comment_objective.v1"
    assert {k: v["type"] for k, v in q.items()} == {
        "issue_unspecified": "boolean",
        "preventable_by_prompt": "boolean",
        "missing": "choice",
        "agent_error_despite_spec": "boolean",
    }
    assert set(q["missing"]["criteria"]) == {
        "requirement",
        "constraint",
        "verification",
        "context",
        "none",
    }


def test_select_prompts_keeps_ask_first_then_newest_and_drops_later_ones() -> None:
    ps = [
        prompt("s", 0, "build the export endpoint"),
        prompt("s", 5, "also add csv"),
        prompt("s", 10, "also add csv"),  # duplicate collapses
        prompt("s", 20, "run the tests"),
        prompt("s", 90, "fix the review comment"),  # after the comment
    ]
    out = select_prompts(ps, before=at(60))
    assert [p.text for p in out] == ["build the export endpoint", "run the tests", "also add csv"]


def test_select_prompts_bounds_count_and_chars() -> None:
    ps = [prompt("s", i, f"p{i} " + "x" * 3000) for i in range(30)]
    out = select_prompts(ps, max_prompts=5)
    assert len(out) == 5 and out[0].text.startswith("p0 ") and out[1].text.startswith("p29 ")
    out = select_prompts(ps, max_total_chars=7000)
    assert len(out) == 2


def test_build_state_contains_prompts_pr_and_comment() -> None:
    state = build_state(
        [prompt("s", 0, "add retries to the client")],
        PrInput("pr1", "acme/app", 7, "Add retries", "Body <!-- hidden -->"),
        CommentInput("c1", "pr1", "This swallows 4xx errors", "src/client.py", "defect", "human"),
    )
    assert "add retries to the client" in state and "acme/app#7: Add retries" in state
    assert "File: src/client.py" in state and "swallows 4xx" in state
    assert "class: defect" in state and "hidden" not in state


def test_to_row_maps_answers() -> None:
    result = JevResult(
        answers={
            "issue_unspecified": {"type": "boolean", "probability": 0.8},
            "preventable_by_prompt": {"type": "boolean", "probability": 0.7},
            "missing": {
                "type": "choice",
                "choice": "constraint",
                "probabilities": {"constraint": 0.6, "requirement": 0.3, "none": 0.1},
                "confidence": 0.6,
            },
            "agent_error_despite_spec": {"type": "boolean", "probability": 0.1},
        },
        input_tokens=321,
    )
    row = to_row(
        CommentInput("c", "p", "b", None, "design", "human"),
        ["s1"],
        "high",
        result,
        QUESTION_SET_V1,
    )
    assert (row.issue_unspecified_p, row.preventable_p, row.agent_error_p) == (0.8, 0.7, 0.1)
    assert row.missing == "constraint" and row.missing_probs["requirement"] == 0.3
    assert row.question_set == "comment_objective.v1" and row.input_tokens == 321


def test_to_row_drops_unknown_choice() -> None:
    result = JevResult(answers={"missing": {"choice": "vibes", "probabilities": {}}})
    row = to_row(
        CommentInput("c", "p", "b", None, "design", "human"), [], "low", result, QUESTION_SET_V1
    )
    assert row.missing is None and row.preventable_p is None


# ---------------------------------------------------------------- resolver


async def test_gh_pr_create_link_wins_over_branch() -> None:
    reader = FakeReader(
        {
            PR_KEY: [
                SessionLink("branchy", "branch", "medium", "head_branch=feat/x"),
                SessionLink("creator", "url", "high", "gh_pr_create"),
            ]
        },
        [sess("branchy", last_event_at=at(100)), sess("creator")],
        {"creator": [prompt("creator", 0, "ship it")], "branchy": [prompt("branchy", 0, "hi")]},
    )
    res = await resolve(reader, "Acme/App", 7)
    assert res is not None
    assert res.session_ids == ["creator"] and res.rule == "created_pr"
    assert res.link_confidence == "high" and [p.text for p in res.prompts] == ["ship it"]


async def test_non_create_high_links_do_not_count_as_created() -> None:
    reader = FakeReader(
        {PR_KEY: [SessionLink("s", "url", "high", "git_push_existing_pr")]},
        [sess("s")],
        {"s": [prompt("s", 0, "x")]},
    )
    assert await resolve(reader, "acme/app", 7) is None


async def test_tried_create_beats_branch_but_loses_to_created() -> None:
    links = [
        SessionLink("tried", "url", "high", "gh_pr_create_existing"),
        SessionLink("brancher", "branch", "medium", "head_branch=feat/x"),
    ]
    prompts = {"tried": [prompt("tried", 0, "open a pr")], "brancher": [prompt("brancher", 0, "x")]}
    reader = FakeReader({PR_KEY: links}, [sess("tried"), sess("brancher")], prompts)
    res = await resolve(reader, "acme/app", 7)
    assert res is not None and res.rule == "tried_create_pr" and res.session_ids == ["tried"]

    links2 = [*links, SessionLink("creator", "url", "high", "gh_pr_create")]
    reader2 = FakeReader(
        {PR_KEY: links2},
        [sess("tried"), sess("brancher"), sess("creator")],
        {**prompts, "creator": [prompt("creator", 0, "ship")]},
    )
    res2 = await resolve(reader2, "acme/app", 7)
    assert res2 is not None and res2.rule == "created_pr" and res2.session_ids == ["creator"]


async def test_branch_fallback_picks_interactive_root_only() -> None:
    reader = FakeReader(
        {
            PR_KEY: [
                SessionLink("human", "branch", "medium", "head_branch=feat/x"),
                SessionLink("headless", "branch", "medium", "head_branch=feat/x"),
            ]
        },
        [sess("human"), sess("headless", session_class="headless_agent")],
        {"human": [prompt("human", 0, "do the thing")], "headless": [prompt("headless", 0, "x")]},
    )
    res = await resolve(reader, "acme/app", 7)
    assert res is not None and res.session_ids == ["human"] and res.rule == "head_branch"
    assert res.link_confidence == "medium"
    assert "headless" not in reader.prompt_loads


async def test_created_by_headless_root_falls_through_to_branch() -> None:
    reader = FakeReader(
        {
            PR_KEY: [
                SessionLink("bot", "url", "high", "gh_pr_create"),
                SessionLink("human", "branch", "low", "head_branch=feat/x"),
            ]
        },
        [sess("bot", session_class="headless_agent"), sess("human")],
        {"human": [prompt("human", 0, "fix login")]},
    )
    res = await resolve(reader, "acme/app", 7)
    assert res is not None and res.rule == "head_branch" and res.link_confidence == "low"


async def test_subagent_rolls_up_to_root_via_parent_then_family() -> None:
    root = sess("root", external_session_id="R")
    child = sess(
        "child",
        kind="spawned_subagent",
        external_session_id="C",
        parent_external_id="MID",
        family_id="R",
        session_class="subagent_session",
    )
    mid = sess(
        "mid",
        kind="spawned_subagent",
        external_session_id="MID",
        parent_external_id="R",
        session_class="subagent_session",
    )
    reader = FakeReader(
        {PR_KEY: [SessionLink("child", "url", "high", "gh_pr_create")]},
        [root, child, mid],
        {"root": [prompt("root", 0, "implement NEURA-1")], "child": [prompt("child", 0, "no")]},
    )
    res = await resolve(reader, "acme/app", 7)
    assert res is not None and res.session_ids == ["root"]
    assert res.provenance[0] == {
        "root": "root",
        "session": "child",
        "source": "url",
        "confidence": "high",
        "evidence": "gh_pr_create",
    }


async def test_claude_subagent_transcript_rolls_up_by_family() -> None:
    root = sess("root", external_session_id="R")
    side = sess(
        "side",
        kind=None,
        external_session_id="agent-abc",
        family_id="R",
        session_class="claude_subagent_transcript",
    )
    reader = FakeReader(
        {PR_KEY: [SessionLink("side", "branch", "medium", "head_branch=b")]},
        [root, side],
        {"root": [prompt("root", 0, "task")]},
    )
    res = await resolve(reader, "acme/app", 7)
    assert res is not None and res.session_ids == ["root"]


async def test_orphan_subagent_is_skipped() -> None:
    orphan = sess(
        "o", kind="spawned_subagent", parent_external_id="gone", session_class="subagent_session"
    )
    reader = FakeReader(
        {PR_KEY: [SessionLink("o", "url", "high", "gh_pr_create")]},
        [orphan],
        {"o": [prompt("o", 0, "x")]},
    )
    assert await resolve(reader, "acme/app", 7) is None


async def test_no_link_or_no_prompts_skips() -> None:
    assert await resolve(FakeReader({}, [], {}), "acme/app", 7) is None
    reader = FakeReader(
        {PR_KEY: [SessionLink("s", "url", "high", "gh_pr_create")]}, [sess("s")], {}
    )
    assert await resolve(reader, "acme/app", 7) is None


async def test_multiple_roots_ordered_by_recency_and_bounded() -> None:
    links = [SessionLink(f"s{i}", "branch", "medium", "head_branch=b") for i in range(6)]
    metas = [sess(f"s{i}", last_event_at=at(i)) for i in range(6)]
    prompts = {f"s{i}": [prompt(f"s{i}", i, f"p{i}")] for i in range(6)}
    res = await resolve(FakeReader({PR_KEY: links}, metas, prompts), "acme/app", 7, max_roots=3)
    assert res is not None and res.session_ids == ["s5", "s4", "s3"]


def test_human_prompts_from_rows_filters_injected_and_tool_results() -> None:
    rows = [
        {
            "occurred_at": at(0),
            "payload": {"userType": "external", "message": {"content": "Add pagination"}},
        },
        {
            "occurred_at": at(1),
            "payload": {"userType": "external", "message": {"content": "<task-notification>x"}},
        },
        {
            "occurred_at": at(2),
            "payload": {"message": {"content": [{"type": "tool_result", "content": "ok"}]}},
        },
        {
            "occurred_at": at(3),
            "payload": '{"userType": "external", "message": {"content": "and tests"}}',
        },
    ]
    out = human_prompts_from_rows("claude", "s", rows)
    assert [p.text for p in out] == ["Add pagination", "and tests"]


# ---------------------------------------------------------------- driver


class FakeStore:
    """In-memory stand-in for :class:`MainStore` with the same selection semantics."""

    def __init__(self, rows: list[dict[str, Any]]) -> None:
        self.rows = sorted(rows, key=lambda r: r["comment_id"])
        self.saved: dict[str, Any] = {}
        self.queue: dict[str, dict[str, Any]] = {}
        self.touched: list[str] = []
        self.locked = False
        self.commits: dict[tuple[str, int], list[PrCommit]] = {}

    async def try_lock(self) -> bool:
        if self.locked:
            return False
        self.locked = True
        return True

    async def unlock(self) -> None:
        self.locked = False

    async def candidates(self, qs_key, *, after_id, limit, include_queued=False, reattribute=False):  # type: ignore[no-untyped-def]
        out = []
        for r in self.rows:
            if after_id is not None and r["comment_id"] <= after_id:
                continue
            if not is_eligible(r["class"], r["reviewer_kind"]):
                continue
            saved = self.saved.get(r["comment_id"])
            if (
                saved is not None
                and saved.question_set == qs_key
                and not r.get("changed")
                and not reattribute
            ):
                continue
            q = self.queue.get(r["comment_id"])
            if q is not None and not include_queued and not q.get("due"):
                continue
            out.append(
                dict(r)
                | {
                    "prev_question_set": saved.question_set if saved else None,
                    "prev_input_hash": saved.input_hash if saved else None,
                }
            )
        return out[:limit]

    async def save(self, row) -> None:  # type: ignore[no-untyped-def]
        self.saved[row.comment_id] = row
        self.queue.pop(row.comment_id, None)
        for r in self.rows:
            if r["comment_id"] == row.comment_id:
                r.pop("changed", None)

    async def touch(  # type: ignore[no-untyped-def]
        self, comment_id, session_ids=None, confidence=None, rule=None, question_set=None
    ):
        self.touched.append(comment_id)
        if session_ids is not None and comment_id in self.saved:
            self.saved[comment_id].originating_session_ids = list(session_ids)
            self.saved[comment_id].link_rule = rule
        self.queue.pop(comment_id, None)
        for r in self.rows:
            if r["comment_id"] == comment_id:
                r.pop("changed", None)

    async def enqueue(
        self, comment_id: str, state: str, error: str | None, reason: str | None = None
    ) -> None:
        if state == "no_session":
            self.saved.pop(comment_id, None)
        prev = self.queue.get(comment_id)
        attempts = prev["attempts"] + 1 if prev and prev["state"] == state else 1
        self.queue[comment_id] = {
            "state": state,
            "error": error,
            "attempts": attempts,
            "reason": reason,
        }

    async def pr_commits(self, repo: str, number: int) -> list[PrCommit]:
        return list(self.commits.get((repo.lower(), number), []))


def crow(cid: str, klass: str = "defect", kind: str = "ai_reviewer", pr: int = 7) -> dict:
    return {
        "comment_id": cid,
        "pr_id": f"pr-{pr}",
        "body": f"comment {cid}",
        "path": "a.py",
        "comment_created_at": at(60),
        "class": klass,
        "reviewer_kind": kind,
        "repo_full_name": "acme/app",
        "pr_number": pr,
        "title": "t",
        "pr_body": "",
        "head_branch": "feat/x",
    }


def jev_ok(p: float = 0.75) -> dict:
    return {
        "answers": {
            "issue_unspecified": {"type": "boolean", "probability": p},
            "preventable_by_prompt": {"type": "boolean", "probability": p},
            "missing": {
                "type": "choice",
                "choice": "verification",
                "probabilities": {"verification": 0.7, "none": 0.3},
                "confidence": 0.7,
            },
            "agent_error_despite_spec": {"type": "boolean", "probability": 0.2},
            # v2 booleans: requirement + constraint stated, verification would catch it.
            "requirement_stated_in_prompt": {"type": "boolean", "probability": 0.8},
            "constraint_stated_in_prompt": {"type": "boolean", "probability": 0.9},
            "verification_would_catch": {"type": "boolean", "probability": 0.7},
            "comment_valid": {"type": "boolean", "probability": 0.9},
        },
        "usage": {"inputTokens": 100},
        "providerMetadata": {"gateway": {"routing": {"finalProvider": "typesafe-ai"}}},
    }


def linked_reader() -> FakeReader:
    return FakeReader(
        {PR_KEY: [SessionLink("s", "url", "high", "gh_pr_create")]},
        [sess("s")],
        {"s": [prompt("s", 0, "add export")]},
    )


@respx.mock
async def test_run_evaluates_only_eligible_and_is_idempotent() -> None:
    route = respx.post(EVALUATE_URL).mock(return_value=httpx.Response(200, json=jev_ok()))
    store = FakeStore(
        [
            crow("c1"),
            crow("c2", "nit"),
            crow("c3", "missing_tests", "human"),
            crow("c4", "defect", "ci_bot"),
            crow("c5", "ack"),
        ]
    )
    reader = linked_reader()
    out = await cod.run(store, reader, JevClient("k"))
    assert out["status"] == "ok" and out["evaluated"] == 2 and out["input_tokens"] == 200
    assert set(store.saved) == {"c1", "c3"} and route.call_count == 2
    row = store.saved["c1"]
    assert row.originating_session_ids == ["s"] and row.link_confidence == "high"
    assert row.link_rule == "created_pr" and row.prompt_count == 1
    assert row.missing == "verification" and row.preventable_p == 0.75
    assert out["pr_resolutions"] == 1  # one PR resolved once for both comments
    assert b"add export" in route.calls[0].request.read()

    again = await cod.run(store, reader, JevClient("k"))
    assert again["evaluated"] == 0 and route.call_count == 2
    assert not store.locked


@respx.mock
async def test_changed_comment_is_re_evaluated() -> None:
    route = respx.post(EVALUATE_URL).mock(return_value=httpx.Response(200, json=jev_ok()))
    store = FakeStore([crow("c1")])
    await cod.run(store, linked_reader(), JevClient("k"))
    store.rows[0]["changed"] = True
    store.rows[0]["body"] = "edited: also cover the empty case"
    route.mock(return_value=httpx.Response(200, json=jev_ok(0.2)))
    out = await cod.run(store, linked_reader(), JevClient("k"))
    assert out["evaluated"] == 1 and store.saved["c1"].preventable_p == 0.2
    assert route.call_count == 2


@respx.mock
async def test_touched_but_identical_comment_is_not_re_asked() -> None:
    """``updated_at`` / ``classified_at`` bumps with the same evaluation input cost no jev call."""
    route = respx.post(EVALUATE_URL).mock(return_value=httpx.Response(200, json=jev_ok()))
    store = FakeStore([crow("c1")])
    await cod.run(store, linked_reader(), JevClient("k"))
    first_hash = store.saved["c1"].input_hash
    assert first_hash and route.call_count == 1
    store.rows[0]["changed"] = True  # e.g. reactions synced, fact re-classified to same class
    out = await cod.run(store, linked_reader(), JevClient("k"))
    assert route.call_count == 1 and out["evaluated"] == 0 and out["unchanged"] == 1
    assert store.touched == ["c1"] and store.saved["c1"].input_hash == first_hash
    assert "changed" not in store.rows[0]


@respx.mock
async def test_no_originating_session_is_queued_not_evaluated() -> None:
    route = respx.post(EVALUATE_URL).mock(return_value=httpx.Response(200, json=jev_ok()))
    store = FakeStore([crow("c1", pr=8)])
    out = await cod.run(store, linked_reader(), JevClient("k"))
    assert out["no_session"] == 1 and out["evaluated"] == 0 and route.call_count == 0
    assert store.queue["c1"]["state"] == "no_session"


@respx.mock
async def test_prompts_after_the_comment_do_not_count() -> None:
    respx.post(EVALUATE_URL).mock(return_value=httpx.Response(200, json=jev_ok()))
    row = crow("c1")
    row["comment_created_at"] = at(-5)
    store = FakeStore([row])
    out = await cod.run(store, linked_reader(), JevClient("k"))
    assert out["no_session"] == 1


@respx.mock
async def test_jev_failure_is_queued_then_retried() -> None:
    route = respx.post(EVALUATE_URL).mock(return_value=httpx.Response(400, json={"error": {}}))
    store = FakeStore([crow("c1"), crow("c2")])
    out = await cod.run(store, linked_reader(), JevClient("k"))
    assert out["failed"] == 2 and store.queue["c1"]["state"] == "retry"
    assert "jev" in store.queue["c1"]["error"]

    # Not due yet: the next tick leaves it alone.
    out = await cod.run(store, linked_reader(), JevClient("k"))
    assert out["failed"] == 0 and route.call_count == 2

    store.queue["c1"]["due"] = True
    route.mock(return_value=httpx.Response(200, json=jev_ok()))
    out = await cod.run(store, linked_reader(), JevClient("k"))
    assert out["evaluated"] == 1 and "c1" in store.saved and "c1" not in store.queue
    assert store.queue["c2"]["state"] == "retry"


@respx.mock
async def test_non_zdr_answer_is_a_failure() -> None:
    body = jev_ok()
    body["providerMetadata"]["gateway"]["routing"]["finalProvider"] = "other"
    respx.post(EVALUATE_URL).mock(return_value=httpx.Response(200, json=body))
    store = FakeStore([crow("c1")])
    out = await cod.run(store, linked_reader(), JevClient("k"))
    assert out["failed"] == 1 and not store.saved


async def test_telemetry_failure_queues_retry() -> None:
    reader = linked_reader()
    reader.fail = True
    store = FakeStore([crow("c1")])
    out = await cod.run(store, reader, JevClient("k"))
    assert out["failed"] == 1 and store.queue["c1"]["error"].startswith("resolve:")


@respx.mock
async def test_run_respects_max_comments_and_resumes() -> None:
    respx.post(EVALUATE_URL).mock(return_value=httpx.Response(200, json=jev_ok()))
    store = FakeStore([crow(f"c{i}") for i in range(5)])
    out = await cod.run(store, linked_reader(), JevClient("k"), max_comments=2, batch_size=1)
    assert out["evaluated"] == 2
    out = await cod.run(store, linked_reader(), JevClient("k"), max_comments=None)
    assert out["evaluated"] == 3 and len(store.saved) == 5


async def test_run_skips_when_locked() -> None:
    store = FakeStore([crow("c1")])
    store.locked = True
    assert (await cod.run(store, linked_reader(), JevClient("k")))["status"] == "locked"


class RecordingConn:
    def __init__(self) -> None:
        self.calls: list[tuple[str, tuple[Any, ...]]] = []

    async def fetch(self, sql: str, *args: Any) -> list[Any]:
        self.calls.append((sql, args))
        return []


async def test_main_store_candidate_query_filters_eligible_classes() -> None:
    conn = RecordingConn()
    await cod.MainStore(conn).candidates("comment_objective.v1", after_id=None, limit=10)
    sql, args = conn.calls[0]
    assert args[0] == ["defect", "design", "missing_tests", "spec_mismatch"]
    assert args[1] == ["ci_bot"] and args[2] == "comment_objective.v1"
    # Only the current version's row counts as evaluated (v1 rows stay, keyed per version).
    assert "o.question_set = $3" in sql and "next_attempt_at <= now()" in sql
    assert "o.input_hash AS prev_input_hash" in sql


# ---------------------------------------------------------------- job gating


async def test_job_disabled_without_flag(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("TELEMETRY_ROLLUPS_ENABLED", raising=False)
    assert await job.process_comment_objective({}) == {"status": "disabled"}


async def test_job_needs_pools_and_jev(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TELEMETRY_ROLLUPS_ENABLED", "1")
    out = await job.process_comment_objective({})
    assert out == {"status": "unavailable", "reason": "db_pool_missing"}

    class Pool:
        pool = object()

    async def no_pool(ctx: dict) -> None:
        return None

    monkeypatch.setattr(job, "_resolve_telemetry_pool", no_pool)
    out = await job.process_comment_objective({"db_pool": Pool()})
    assert out["reason"] == "telemetry_pool_missing"

    async def some_pool(ctx: dict) -> Any:
        return Pool()

    monkeypatch.setattr(job, "_resolve_telemetry_pool", some_pool)
    monkeypatch.setattr(job, "client_from_settings", lambda s: None)
    out = await job.process_comment_objective({"db_pool": Pool()})
    assert out == {"status": "disabled", "reason": "jev_unavailable"}


def test_worker_registers_hourly_cron() -> None:
    from neura.queue.worker import WorkerSettings

    names = [getattr(c, "name", "") for c in WorkerSettings.cron_jobs]
    assert any("process_comment_objective" in n for n in names)


# ---------------------------------------------------------------- migration


def test_migration_077_chains_and_sets_lock_timeout(monkeypatch: pytest.MonkeyPatch) -> None:
    from tests.db.test_github_pr_details_migration import _Recorder

    module = importlib.import_module("neura.db.migrations.versions.077_github_pr_comment_objective")
    assert module.down_revision == "076_github_pr_comment_facts"
    recorder = _Recorder()
    monkeypatch.setattr(module, "op", recorder)
    module.upgrade()
    events = [(k, p) for k, _a, p in recorder.events]
    assert events[0][0] == "sql" and "lock_timeout" in str(events[0][1])
    assert sum(1 for k, _ in events if k == "create_table") == 2
    assert any("github_pr_comment_objective_rollup" in str(p) for k, p in events if k == "sql")


@respx.mock
async def test_jev_error_queued_without_echoed_prompt_text() -> None:
    def echo(request: httpx.Request) -> httpx.Response:
        state = json.loads(request.content)["state"]
        return httpx.Response(400, json={"error": {"message": state}})

    respx.post(EVALUATE_URL).mock(side_effect=echo)
    store = FakeStore([crow("c1")])
    await cod.run(store, linked_reader(), JevClient("k"))
    err = store.queue["c1"]["error"]
    assert "add export" not in err and "status=400" in err


# ---------------------------------------------------------------- temporal eligibility


def _late_fix_sessions() -> FakeReader:
    """The origin (``s0``, prompts at t=0) plus five later review/fix sessions (t=100+)."""
    links = [SessionLink(f"s{i}", "branch", "medium", "head_branch=b") for i in range(6)]
    metas = [sess("s0", last_event_at=at(10), started_at=at(0))] + [
        sess(f"s{i}", last_event_at=at(100 + i), started_at=None) for i in range(1, 6)
    ]
    prompts = {"s0": [prompt("s0", 0, "add the csv export")]} | {
        f"s{i}": [prompt(f"s{i}", 100 + i, f"address review {i}")] for i in range(1, 6)
    }
    return FakeReader({PR_KEY: links}, metas, prompts)


async def test_later_sessions_do_not_displace_the_origin() -> None:
    res = await resolve(_late_fix_sessions(), "acme/app", 7, before=at(60), max_roots=4)
    assert res is not None and res.session_ids == ["s0"]
    assert [p.text for p in res.prompts] == ["add the csv export"]


async def test_sessions_started_after_the_comment_are_skipped_without_loading() -> None:
    reader = _late_fix_sessions()
    for i in range(1, 6):
        reader._sessions[f"s{i}"] = sess(f"s{i}", last_event_at=at(100 + i), started_at=at(90))
    res = await resolve(reader, "acme/app", 7, before=at(60), max_roots=2)
    assert res is not None and res.session_ids == ["s0"] and reader.prompt_loads == ["s0"]


@respx.mock
async def test_run_links_the_comment_to_the_origin_not_later_fix_sessions() -> None:
    route = respx.post(EVALUATE_URL).mock(return_value=httpx.Response(200, json=jev_ok()))
    store = FakeStore([crow("c1"), crow("c2")])  # both comments at t=60
    reader = _late_fix_sessions()
    out = await cod.run(store, reader, JevClient("k"))
    assert out["evaluated"] == 2 and out["no_session"] == 0
    assert store.saved["c1"].originating_session_ids == ["s0"]
    assert b"add the csv export" in route.calls[0].request.read()
    assert len(reader.prompt_loads) == len(set(reader.prompt_loads))  # memoised per run
