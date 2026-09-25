"""Comment objective question set v2 (project 033): state, answers, aftermath, versions."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import respx

from neura.github import comment_objective_derivation as cod
from neura.github.comment_objective import (
    LATEST_OBJECTIVE_SQL,
    MAX_PRIOR_COMMENTS,
    QUESTION_SET,
    QUESTION_SET_V1,
    QUESTION_SET_V2,
    QUESTION_SETS,
    V2_BOOLEANS,
    V2_BUDGETS,
    CommentInput,
    ObjectiveRow,
    PrInput,
    PriorComment,
    Prompt,
    SessionPlan,
    aftermath_from_row,
    build_state_v2,
    compute_aftermath,
    derive_missing,
    question_set_version,
    to_row,
)
from neura.telemetry import insights as ins
from neura.telemetry.jev import EVALUATE_URL, MAX_STATE_CHARS, JevClient, JevResult
from neura.telemetry.originating_sessions import MemoReader, assistant_summary_from_rows
from tests.test_github_comment_objective import FakeStore, crow, jev_ok, linked_reader

T0 = datetime(2026, 9, 20, 10, 0, tzinfo=UTC)
COMMENT = CommentInput("c1", "pr1", "This swallows 4xx errors", "src/client.py", "defect", "human")
PR = PrInput("pr1", "acme/app", 7, "Add retries", "Body")


def at(minutes: float) -> datetime:
    return T0 + timedelta(minutes=minutes)


# ---------------------------------------------------------------- question sets


def test_v2_is_current_all_boolean_and_v1_still_registered() -> None:
    assert QUESTION_SET is QUESTION_SET_V2 and QUESTION_SET.key == "comment_objective.v2"
    assert set(QUESTION_SETS) == {"comment_objective.v1", "comment_objective.v2"}
    qs = QUESTION_SET_V2.questions
    assert "missing" not in qs
    assert {v["type"] for v in qs.values()} == {"boolean"}
    assert set(V2_BOOLEANS) <= set(qs)
    # Reliable v1 questions are carried over verbatim.
    for name in ("issue_unspecified", "preventable_by_prompt", "agent_error_despite_spec"):
        assert qs[name] == QUESTION_SET_V1.questions[name]
    assert "comment_valid" in qs and "knowable_before_coding" in qs


def test_question_set_version_parses_keys() -> None:
    assert question_set_version("comment_objective.v2") == 2
    assert question_set_version("comment_objective.v10") == 10
    assert question_set_version(None) == 0 and question_set_version("junk") == 0


def test_latest_objective_sql_orders_by_numeric_version() -> None:
    assert "::int, 0) DESC" in LATEST_OBJECTIVE_SQL and "LIMIT 1" in LATEST_OBJECTIVE_SQL
    assert "lo.comment_id = f.comment_id" in LATEST_OBJECTIVE_SQL


# ---------------------------------------------------------------- state


def _prompts(n: int = 1, size: int = 50) -> list[Prompt]:
    return [Prompt("s", at(i), f"prompt {i} " + "p" * size) for i in range(n)]


def test_state_order_comment_hunk_prompts_plan() -> None:
    state = build_state_v2(
        _prompts(),
        PR,
        COMMENT,
        diff_hunk="@@ -1,2 +1,3 @@\n+retry()",
        plan=SessionPlan(("Plan:\nadd retries with backoff",)),
        aftermath=compute_aftermath(is_resolved=True, is_outdated=False, line=3, original_line=3),
        prior=[PriorComment("Handle 4xx separately", 3)],
    )
    idx = [
        state.index(s)
        for s in (
            "swallows 4xx",
            "+retry()",
            "prompt 0",
            "add retries with backoff",
            "acme/app#7",
            "thread resolved: yes",
            "Handle 4xx separately (PR #3)",
        )
    ]
    assert idx == sorted(idx)
    assert "File: src/client.py" in state


def test_each_part_is_clipped_to_its_own_budget_and_total_bounded() -> None:
    huge = "x" * 200_000
    state = build_state_v2(
        _prompts(30, 5_000),
        PrInput("pr1", "acme/app", 7, huge, huge),
        CommentInput("c1", "pr1", "C" * 50_000, "a.py", "defect", "human"),
        diff_hunk="H" * 50_000 + "ANCHOR",
        plan=SessionPlan(tuple("L" * 50_000 for _ in range(5))),
        aftermath=None,
        prior=[PriorComment("Q" * 5_000) for _ in range(10)],
    )
    assert len(state) <= MAX_STATE_CHARS
    assert state.count("C") <= V2_BUDGETS["comment"] + 50
    # The hunk keeps its tail (the anchored line) and respects its budget.
    assert "ANCHOR" in state and state.count("H") <= V2_BUDGETS["diff_hunk"]
    assert state.count("L") <= V2_BUDGETS["plan"]
    # Huge prompts cannot evict the later parts.
    assert "## Agent plan" in state and "## Earlier comments" in state
    assert state.count("Q") <= MAX_PRIOR_COMMENTS * 200


def test_state_without_optional_parts() -> None:
    state = build_state_v2(_prompts(), PR, COMMENT)
    assert "Diff hunk" not in state and "Agent plan" not in state
    assert "Earlier comments" not in state and "Aftermath" not in state


# ---------------------------------------------------------------- answers


def _v2_result(**probs: float) -> JevResult:
    return JevResult(
        answers={k: {"type": "boolean", "probability": v} for k, v in probs.items()},
        input_tokens=42,
    )


def test_to_row_v2_maps_booleans_to_columns() -> None:
    result = _v2_result(
        issue_unspecified=0.8,
        preventable_by_prompt=0.7,
        agent_error_despite_spec=0.1,
        requirement_stated_in_prompt=0.2,
        constraint_stated_in_prompt=0.9,
        convention_documented_in_repo=0.6,
        knowable_before_coding=0.8,
        agent_ignored_instruction=0.05,
        verification_would_catch=0.3,
        comment_valid=0.95,
    )
    row = to_row(COMMENT, ["s1"], "high", result)
    assert row.question_set == "comment_objective.v2" and row.input_tokens == 42
    assert (row.issue_unspecified_p, row.preventable_p, row.agent_error_p) == (0.8, 0.7, 0.1)
    assert row.v2_probs["requirement_stated_p"] == 0.2
    assert row.v2_probs["comment_valid_p"] == 0.95
    assert set(row.v2_probs) == set(V2_BOOLEANS.values())
    assert row.missing == "requirement" and row.missing_probs == {}


def test_to_row_v2_missing_answers_are_none() -> None:
    row = to_row(COMMENT, [], "low", JevResult(answers={}))
    assert row.preventable_p is None and row.missing is None
    assert all(v is None for v in row.v2_probs.values())


def test_derive_missing() -> None:
    assert derive_missing(None, {}) is None
    assert derive_missing(0.2, {"requirement_stated_p": 0.0}) == "none"
    # The less-likely-stated of requirement / constraint wins.
    assert (
        derive_missing(0.8, {"requirement_stated_p": 0.4, "constraint_stated_p": 0.1})
        == "constraint"
    )
    both = {"requirement_stated_p": 0.9, "constraint_stated_p": 0.9}
    assert derive_missing(0.8, both | {"verification_would_catch_p": 0.7}) == "verification"
    assert derive_missing(0.8, both | {"knowable_before_coding_p": 0.2}) == "context"
    assert derive_missing(0.8, both | {"convention_documented_p": 0.7}) == "context"
    assert derive_missing(0.8, both) is None


# ---------------------------------------------------------------- aftermath


def test_aftermath_signals() -> None:
    a = compute_aftermath(is_resolved=True, is_outdated=None, line=None, original_line=None)
    assert a.addressed is True and a.evidence == ("resolved",)
    a = compute_aftermath(is_resolved=False, is_outdated=True, line=None, original_line=4)
    assert a.addressed is True and a.lines_changed is True
    a = compute_aftermath(is_resolved=False, is_outdated=False, line=4, original_line=4)
    assert a.addressed is False and a.lines_changed is False
    # REST only: no thread state, but the anchor says the line moved away.
    a = compute_aftermath(is_resolved=None, is_outdated=None, line=None, original_line=4)
    assert a.addressed is True and a.lines_changed is True
    a = compute_aftermath(is_resolved=None, is_outdated=None, line=4, original_line=4)
    assert a.addressed is False
    # Nothing known → unknown, not "not addressed".
    a = compute_aftermath(is_resolved=None, is_outdated=None, line=None, original_line=None)
    assert a.addressed is None
    # Facts evidence counts (reply / commit_touch), informational tokens do not.
    a = compute_aftermath(
        is_resolved=None,
        is_outdated=None,
        line=None,
        original_line=None,
        facts_evidence=["reply", "no_thread_state"],
    )
    assert a.addressed is True and a.reply_addressed is True
    a = compute_aftermath(
        is_resolved=None,
        is_outdated=None,
        line=None,
        original_line=None,
        facts_evidence=["later_commit_unverified"],
        later_commits=3,
    )
    assert a.addressed is None and a.later_commits == 3


def test_aftermath_from_row_reads_candidate_columns() -> None:
    a = aftermath_from_row(
        {"is_resolved": None, "is_outdated": True, "later_commits": 2, "addressed_evidence": None}
    )
    assert a.addressed is True and a.as_dict()["later_commits"] == 2


# ---------------------------------------------------------------- prior same-theme


def _pool_row(gid: int, body: str, path: str, minutes: float, pr: int = 1) -> dict[str, Any]:
    return {
        "github_comment_id": gid,
        "body": body,
        "path": path,
        "rule_id": None,
        "class": "defect",
        "created_at": at(minutes),
        "pr_number": pr,
    }


def test_prior_same_theme_filters_theme_area_time_and_dedupes() -> None:
    row = {
        "body": "This can be None here, add a null check",
        "path": "src/neura/server/api.py",
        "class": "defect",
        "rule_id": None,
        "comment_created_at": at(100),
        "github_comment_id": 99,
    }
    pool = [
        _pool_row(99, "value may be None", "src/neura/server/api.py", 90),  # itself
        _pool_row(1, "Possible None dereference\nsecond line details", "src/neura/x/y.py", 80, 5),
        _pool_row(2, "Possible None dereference", "src/neura/z/q.py", 70),  # dup first line
        _pool_row(3, "None is not handled", "src/neura/a.py", 60),
        _pool_row(4, "handle null input", "src/neura/b.py", 50),
        _pool_row(5, "undefined here", "src/neura/c.py", 40),  # beyond the limit
        _pool_row(6, "None again", "src/neura/d.py", 200),  # after the comment
        _pool_row(7, "None in a ts file", "src/neura/e.ts", 30),  # other area
        _pool_row(8, "Race condition on the lock", "src/neura/f.py", 20),  # other theme
    ]
    pool.sort(key=lambda r: r["created_at"], reverse=True)
    out = cod.prior_same_theme(row, pool)
    assert [p.first_line for p in out] == [
        "Possible None dereference",
        "None is not handled",
        "handle null input",
    ]
    assert out[0].pr_number == 5
    assert all("details" not in p.first_line for p in out)


def test_prior_same_theme_none_for_unthemed() -> None:
    row = {"body": "hmm", "path": "a.py", "class": "design", "comment_created_at": at(9)}
    assert cod.prior_same_theme(row, [_pool_row(1, "hmm", "a.py", 1)]) == []


# ---------------------------------------------------------------- plan extraction


def test_assistant_summary_keeps_text_and_plan_only() -> None:
    long = "Summary: added retries with exponential backoff and tests for 4xx handling. " * 2
    rows = [
        {
            "occurred_at": at(1),
            "payload": {
                "message": {
                    "content": [
                        {"type": "thinking", "thinking": "SECRET THOUGHT " * 20},
                        {
                            "type": "tool_use",
                            "name": "ExitPlanMode",
                            "input": {"plan": "1. add retry\n2. test"},
                        },
                    ]
                }
            },
        },
        {
            "occurred_at": at(2),
            "payload": {
                "message": {
                    "content": [
                        {"type": "tool_use", "name": "Bash", "input": {"command": "RAW TOOL"}},
                        {"type": "tool_result", "content": "RAW OUTPUT " * 20},
                    ]
                }
            },
        },
        {
            "occurred_at": at(3),
            "payload": {"message": {"content": [{"type": "text", "text": "ok"}]}},
        },
        {
            "occurred_at": at(4),
            "payload": json.dumps(
                {"payload": {"type": "message", "content": [{"type": "output_text", "text": long}]}}
            ),
        },
    ]
    out = assistant_summary_from_rows(rows)
    assert out == ["Plan:\n1. add retry\n2. test", long.strip()]
    joined = "\n".join(out)
    assert "SECRET" not in joined and "RAW" not in joined


async def test_memo_reader_tolerates_inner_without_assistant_texts() -> None:
    memo = MemoReader(linked_reader())
    assert await memo.assistant_texts(["s"], None) == []


# ---------------------------------------------------------------- driver


class PlanReader:
    """``linked_reader`` + plan texts, recording the ``before`` bound."""

    def __init__(self) -> None:
        self.inner = linked_reader()
        self.befores: list[datetime | None] = []

    def __getattr__(self, name: str) -> Any:
        return getattr(self.inner, name)

    async def assistant_texts(self, ids: list[str], before: datetime | None) -> list[str]:
        self.befores.append(before)
        return ["Plan:\nship the export endpoint"]


class V2Store(FakeStore):
    def __init__(self, rows: list[dict[str, Any]], pool: list[dict[str, Any]]) -> None:
        super().__init__(rows)
        self.pool = pool
        self.pool_loads = 0

    async def repo_comments(self, repo: str) -> list[dict[str, Any]]:
        self.pool_loads += 1
        return list(self.pool)


def _v2_row(cid: str) -> dict[str, Any]:
    return crow(cid) | {
        "body": "This can be None here",
        "path": "src/neura/server/api.py",
        "diff_hunk": "@@ -1 +1 @@\n+value = get()",
        "is_resolved": False,
        "is_outdated": True,
        "line": None,
        "original_line": 1,
        "later_commits": 1,
        "addressed_evidence": ["outdated"],
        "github_comment_id": int(cid[1:]) + 1000,
        "pr_created_at": at(30),
        "rule_id": None,
    }


@respx.mock
async def test_run_v2_builds_rich_state_and_stores_aftermath() -> None:
    route = respx.post(EVALUATE_URL).mock(return_value=httpx.Response(200, json=jev_ok()))
    pool = [_pool_row(1, "None deref here\nmore", "src/neura/db/x.py", 10)]
    store = V2Store([_v2_row("c1"), _v2_row("c2")], pool)
    reader = PlanReader()
    out = await cod.run(store, reader, JevClient("k"))
    assert out["evaluated"] == 2 and out["question_set"] == "comment_objective.v2"
    assert store.pool_loads == 1  # one pool load per repo per run
    body = json.loads(route.calls[0].request.content)
    assert set(body["questions"]) == set(QUESTION_SET_V2.questions)
    state = body["state"]
    assert "+value = get()" in state and "ship the export endpoint" in state
    assert "None deref here" in state and "more" not in state.split("Earlier comments")[1]
    assert "commented lines changed by a later push: yes" in state
    row: ObjectiveRow = store.saved["c1"]
    assert row.question_set == "comment_objective.v2" and row.comment_addressed is True
    assert row.aftermath["lines_changed"] is True and row.missing == "verification"
    assert row.v2_probs["comment_valid_p"] == 0.9
    # The plan is bounded by the comment time, like the prompts.
    assert reader.befores and all(b == at(60) for b in reader.befores)


@respx.mock
async def test_v1_row_does_not_satisfy_v2_selection() -> None:
    respx.post(EVALUATE_URL).mock(return_value=httpx.Response(200, json=jev_ok()))
    store = V2Store([_v2_row("c1")], [])
    store.saved["c1"] = ObjectiveRow(
        "c1", "pr-7", QUESTION_SET_V1.key, ["s"], "high", 0.1, 0.1, "none"
    )
    out = await cod.run(store, PlanReader(), JevClient("k"))
    assert out["evaluated"] == 1 and store.saved["c1"].question_set == QUESTION_SET_V2.key
    # Second run: current version stored, nothing pending.
    out = await cod.run(store, PlanReader(), JevClient("k"))
    assert out["evaluated"] == 0


async def test_main_store_writes_v2_columns_and_touches_current_version() -> None:
    class Conn:
        def __init__(self) -> None:
            self.calls: list[tuple[str, tuple[Any, ...]]] = []

        def transaction(self) -> Any:
            class _T:
                async def __aenter__(self) -> None:
                    return None

                async def __aexit__(self, *a: Any) -> None:
                    return None

            return _T()

        async def execute(self, sql: str, *args: Any) -> None:
            self.calls.append((sql, args))

    conn = Conn()
    store = cod.MainStore(conn)
    row = ObjectiveRow("c", "p", QUESTION_SET.key, ["s"], "high", 0.1, 0.2, "none")
    row.v2_probs = {col: 0.5 for col in V2_BOOLEANS.values()}
    row.comment_addressed = False
    row.aftermath = {"addressed": False}
    await store.save(row)
    sql, args = conn.calls[0]
    assert "ON CONFLICT (comment_id, question_set)" in sql and "comment_valid_p" in sql
    assert len(args) == 23 and args[-2] is False and json.loads(args[-1]) == {"addressed": False}
    await store.touch("c", ["s"], "high", "trailer")
    sql, args = conn.calls[-2]
    assert "question_set = $5" in sql and args[-1] == QUESTION_SET.key


# ---------------------------------------------------------------- insights


def _comment(**kw: Any) -> dict[str, Any]:
    base = {
        "evaluated": True,
        "originating_session_ids": ["s"],
        "preventable_p": 0.8,
        "missing": "requirement",
        "class": "defect",
        "is_resolved": True,
    }
    return base | kw


def test_annotate_marks_invalid_and_not_acted_on_as_noise() -> None:
    valid = ins.annotate_comment(_comment(comment_valid_p=0.9))
    assert valid["cause"] == "spec_gap" and valid["comment_addressed"] is True
    invalid = ins.annotate_comment(_comment(comment_valid_p=0.2))
    assert invalid["cause"] == "noise" and invalid["noise"] is True
    ignored = ins.annotate_comment(
        _comment(is_resolved=False, is_outdated=False, line=3, original_line=3, pr_final=True)
    )
    assert ignored["comment_addressed"] is False and ignored["cause"] == "noise"
    # v1 row, unknown aftermath: kept.
    v1 = ins.annotate_comment(_comment(is_resolved=None))
    assert v1["comment_addressed"] is None and v1["cause"] == "spec_gap"
    # Unlinked comments are never "noise".
    unlinked = ins.annotate_comment(_comment(evaluated=False, comment_valid_p=0.1))
    assert unlinked["cause"] == "not_linked" and unlinked["noise"] is False


def test_review_core_excludes_noise_from_preventable_rates() -> None:
    comments = [
        ins.annotate_comment(_comment(comment_valid_p=0.9)),  # preventable
        ins.annotate_comment(_comment(comment_valid_p=0.9, preventable_p=0.1)),  # slip
        ins.annotate_comment(_comment(comment_valid_p=0.1)),  # noise
        ins.annotate_comment(_comment(comment_valid_p=0.1)),  # noise
    ]
    core = ins.review_core(comments, "preventable")
    assert core.headline == 50.0 and core.headline_n == 2
    causes = {r.key: r.n for r in ins.review_core(comments, "causes").rows}
    assert causes["noise"] == 2 and causes["spec_gap"] == 1
    assert ins.CAUSE_LABELS["noise"].endswith("(excluded)")
    assert "valid" in ins.HEADLINES[("review", "preventable")][1]


def test_plan_survives_three_final_messages() -> None:
    texts = ("Plan:\nKEEP_ME", "a" * 100, "b" * 100, "c" * 100)
    state = build_state_v2(_prompts(), PR, COMMENT, plan=SessionPlan(texts))
    assert "KEEP_ME" in state and "c" * 100 in state


def test_flat_plan_tool_call_is_extracted() -> None:
    rows = [{"occurred_at": at(1), "payload": {"tool": "ExitPlanMode", "args": {"plan": "P1"}}}]
    assert assistant_summary_from_rows(rows) == ["Plan:\nP1"]


def test_unaddressed_comment_on_open_pr_stays_in_the_denominator() -> None:
    open_pr = dict(is_resolved=False, is_outdated=False, line=3, original_line=3)
    kept = ins.annotate_comment(_comment(**open_pr, pr_final=False, comment_valid_p=0.9))
    assert kept["comment_addressed"] is False and kept["noise"] is False
    assert kept["cause"] == "spec_gap"
    # Missing PR state counts as open.
    assert ins.annotate_comment(_comment(**open_pr))["cause"] == "spec_gap"
    # jev says the reviewer is wrong: excluded even on an open PR.
    invalid = ins.annotate_comment(_comment(**open_pr, pr_final=False, comment_valid_p=0.2))
    assert invalid["cause"] == "noise"
    # Same comment once the PR is merged or closed: excluded.
    done = ins.annotate_comment(_comment(**open_pr, pr_final=True, comment_valid_p=0.9))
    assert done["cause"] == "noise"
    core = ins.review_core([kept, done], "preventable")
    assert core.headline_n == 1


def test_plan_query_matches_plan_tool_calls_only() -> None:
    import inspect

    from neura.telemetry.originating_sessions import AsyncpgTelemetryReader

    src = inspect.getsource(AsyncpgTelemetryReader.assistant_texts)
    assert "jsonb_path_exists" in src and "exists(@.input.plan)" in src
    assert "LIKE '%ExitPlanMode%'" not in src
