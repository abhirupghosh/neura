"""Unit tests for jev ingestion scoring (project 033): question sets, windows, scoring, gating."""

from __future__ import annotations

import json
from contextlib import asynccontextmanager
from types import SimpleNamespace

import httpx
import pytest
import respx

import neura.queue.jobs.prompt_quality as job
from neura.config import Settings
from neura.telemetry import jev_scoring
from neura.telemetry.jev import EVALUATE_URL, JevClient, client_from_settings
from neura.telemetry.jev_questions import (
    CONFIRMABLE_MODES,
    CURRENT_KEYS,
    FAILURE_MODE_CONFIRM,
    OUTCOMES,
    PROMPT_BOOLEAN_FEATURES,
    PROMPT_SEMANTIC,
    SESSION_OUTCOME,
    SPEC_CRITERIA,
    TASK_TYPES,
    failure_mode_set,
)
from neura.telemetry.jev_scoring import ModeCandidate, SessionJevInput, score_session
from neura.telemetry.jev_windows import (
    WINDOW_MAX_CHARS,
    failure_window,
    input_hash,
    outcome_state,
    prompt_state,
)
from neura.telemetry.session_failure_modes import (
    CANDIDATE_THRESHOLDS,
    Detection,
    PromptRef,
    Step,
    detect_failure_mode_candidates,
    detect_retry_spiral,
)

# ---------------------------------------------------------------- jev mock


def jev_answer(question: dict, name: str) -> dict:
    """The response shape jev returns for one question (per the gateway's model listing)."""
    if question["type"] == "boolean":
        return {"type": "boolean", "probability": 0.8}
    if question["type"] == "choice":
        labels = list(question["criteria"])
        pick = "bugfix" if "bugfix" in labels else "partial"
        rest = (1 - 0.7) / (len(labels) - 1)
        return {
            "type": "choice",
            "choice": pick,
            "probabilities": {k: (0.7 if k == pick else rest) for k in labels},
            "confidence": 0.7,
        }
    n = len(question["criteria"])
    return {
        "type": "score",
        "score": 0.6,
        "probabilities": {str(i): 1 / (n + 1) for i in range(n + 1)},
        "confidence": 0.5,
    }


def jev_handler(tokens: int = 100, fail_names: frozenset[str] = frozenset()):
    def handle(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        assert body["providerOptions"] == {"gateway": {"zeroDataRetention": True}}
        qs = body["questions"]
        if fail_names & set(qs):
            return httpx.Response(400, json={"error": "bad"})
        return httpx.Response(
            200,
            json={
                "answers": {name: jev_answer(q, name) for name, q in qs.items()},
                "usage": {"inputTokens": tokens},
                "providerMetadata": {"gateway": {"routing": {"finalProvider": "typesafe-ai"}}},
            },
        )

    return handle


class FakeConn:
    """Records writes; answers the two existence reads ``score_session`` makes."""

    def __init__(self, prompts: dict | None = None, outcome: tuple | None = None) -> None:
        self.prompts = prompts or {}
        self.outcome = outcome
        self.executed: list[tuple[str, tuple]] = []

    async def fetch(self, sql: str, *args):
        assert "telemetry_fact_prompt_jev" in sql
        return [
            {"prompt_index": i, "question_set": k, "input_hash": h}
            for i, (k, h) in self.prompts.items()
        ]

    async def fetchrow(self, sql: str, *args):
        if self.outcome is None:
            return None
        seen = self.outcome[2] if len(self.outcome) > 2 else None
        return {
            "question_set": self.outcome[0],
            "input_hash": self.outcome[1],
            "session_last_event_at": seen,
        }

    async def execute(self, sql: str, *args):
        self.executed.append((sql, args))

    def writes(self, table: str) -> list[tuple]:
        return [a for s, a in self.executed if table in s]


# ---------------------------------------------------------------- question sets


def test_question_sets_have_the_shapes_jev_expects():
    q = PROMPT_SEMANTIC.questions
    for f in PROMPT_BOOLEAN_FEATURES:
        assert q[f]["type"] == "boolean" and q[f]["instructions"]
    # Spec completeness is five independent booleans; jev ``score`` criteria are ordered LEVELS.
    assert list(SPEC_CRITERIA) == [
        "names_components",
        "states_done_criteria",
        "says_how_to_verify",
        "states_constraints",
        "gives_context",
    ]
    for c in SPEC_CRITERIA:
        assert q[c]["type"] == "boolean" and SPEC_CRITERIA[c] in q[c]["instructions"]
    assert not [n for n, v in q.items() if v["type"] == "score"]
    assert "spec_completeness" not in q and PROMPT_SEMANTIC.key == "prompt_semantic.v2"
    assert q["task_type"]["type"] == "choice" and q["task_type"]["criteria"] == TASK_TYPES
    assert set(TASK_TYPES) == {
        "bugfix",
        "feature",
        "refactor",
        "investigation",
        "ops",
        "docs",
        "other",
    }
    assert SESSION_OUTCOME.questions["outcome"]["criteria"] == OUTCOMES
    assert SESSION_OUTCOME.questions["beyond_ask"]["type"] == "boolean"
    assert set(FAILURE_MODE_CONFIRM.questions) == set(CONFIRMABLE_MODES)
    assert "interruption" not in CONFIRMABLE_MODES and "tool_denial" not in CONFIRMABLE_MODES
    assert CURRENT_KEYS == {
        "prompt_semantic": "prompt_semantic.v2",
        "failure_mode_confirm": "failure_mode_confirm.v1",
        "session_outcome": "session_outcome.v1",
    }


def test_failure_mode_set_asks_one_question_under_the_parent_key():
    qs = failure_mode_set("thrashing")
    assert list(qs.questions) == ["thrashing"] and qs.key == FAILURE_MODE_CONFIRM.key


# ---------------------------------------------------------------- windows


def _call(i: int, cmd: str, failed: bool | None = None, eid: str | None = None) -> Step:
    return Step(
        "call",
        float(i),
        i,
        eid or f"e{i}",
        command=cmd,
        tool_name="Bash",
        category="shell",
        failed=failed,
    )


def _timeline(n: int, text_len: int = 400) -> list[Step]:
    steps: list[Step] = [Step("prompt", 0.0, -1, None, text="Fix the retry loop", prompt_index=1)]
    for i in range(1, n):
        if i % 3 == 0:
            steps.append(Step("agent_text", float(i), i, f"e{i}", text="x" * text_len))
        else:
            steps.append(_call(i, f"cat src/file_{i}.py " + "y" * text_len, failed=False))
    return steps


def test_failure_window_is_bounded_and_marks_anchors():
    steps = _timeline(3000)
    d = Detection("retry_spiral", 1, 1500.0, ["e1500", "e1501"], {"commands": ["pytest"]})
    text = failure_window(steps, d)
    assert len(text) <= WINDOW_MAX_CHARS
    assert text.startswith("Candidate failure mode: retry_spiral")
    assert "First human prompt: Fix the retry loop" in text
    marked = [line for line in text.splitlines() if line.startswith(">>> ")]
    assert len(marked) == 2 and "file_1501" in marked[1]
    assert text.count("  …") == 2  # skipped timeline before and after the excerpt
    small = failure_window(steps, d, limit=3000)
    assert len(small) <= 3000 and ">>> " in small


def test_failure_window_anchors_correction_prompts_and_falls_back_to_first_ts():
    steps = _timeline(50, 20) + [
        Step("prompt", 60.0, -1, None, text="no, I meant the other file", prompt_index=2)
    ]
    text = failure_window(steps, Detection("correction_loop", 1, 60.0, [], {"prompt_indexes": [2]}))
    assert ">>> [HUMAN #2] no, I meant the other file" in text
    near = failure_window(steps, Detection("bad_outcome", 1, 31.2, [], {}))
    assert "file_31" in near.split(">>> ")[1].splitlines()[0]
    assert failure_window([], Detection("bad_outcome", 1, None)).startswith("Candidate")


def test_outcome_state_has_ask_final_message_files_and_checks():
    steps = [
        Step("prompt", 0.0, -1, None, text="/implement", prompt_index=1, tool_name="slash"),
        Step("prompt", 1.0, -1, None, text="Add a --jev flag", prompt_index=2, tool_name="human"),
        Step("result", 2.0, 2, "r1", check="tests", failed=True),
        Step("result", 3.0, 3, "r2", check="tests", failed=False),
        Step("result", 4.0, 4, "r3", check="lint", failed=True),
        Step("agent_text", 5.0, 5, "a1", text="Done: added the flag."),
    ]
    state = outcome_state(steps, ["scripts/b.py", "scripts/a.py", "scripts/a.py"])
    assert state is not None
    assert "Add a --jev flag" in state and "/implement" not in state
    assert "Done: added the flag." in state
    assert "Files changed (2):\nscripts/a.py\nscripts/b.py" in state
    assert "tests: passed" in state and "lint: FAILED" in state and "build: did not run" in state
    assert outcome_state([Step("agent_text", 0.0, 0, "a", text="hi")], []) is None


def test_prompt_state_is_clipped_and_hash_depends_on_key():
    assert len(prompt_state("z" * 100_000)) < 12_100
    assert input_hash("a.v1", "s") != input_hash("a.v2", "s")
    assert input_hash("a.v1", "s") == input_hash("a.v1", "s")


# ---------------------------------------------------------------- candidates


def test_widened_thresholds_generate_candidates_the_strict_rule_misses():
    steps = [
        Step("prompt", 0.0, -1, None, text="run the tests", prompt_index=1),
        _call(1, "pytest -x", failed=True),
        _call(2, "pytest -x", failed=True),
    ]
    assert detect_retry_spiral(steps).count == 0
    cands = detect_failure_mode_candidates(steps, [PromptRef(1, 0.0, "run the tests")])
    assert [d.mode for d in cands] == ["retry_spiral"]
    assert cands[0].details["candidate_threshold"] == CANDIDATE_THRESHOLDS["retry_spiral"] == 2
    assert cands[0].evidence == ["e1", "e2"]


# ---------------------------------------------------------------- scoring


def _input(**kw) -> SessionJevInput:
    base = dict(
        session_id="s1",
        prompts=[(1, "human", "Fix src/a.py"), (2, "slash", "/compact"), (3, "human", "yes")],
        modes=[
            ModeCandidate("retry_spiral", "window A"),
            ModeCandidate("scope_creep", "window B", jev_prob=0.9),  # carried: not re-asked
            ModeCandidate("interruption", "window C"),  # not confirmable
        ],
        outcome_state="state",
        last_event_at=None,
        idle=True,
    )
    base.update(kw)
    return SessionJevInput(**base)


@respx.mock
async def test_score_session_parses_all_three_shapes_and_counts_tokens():
    route = respx.post(EVALUATE_URL).mock(side_effect=jev_handler(tokens=100))
    conn = FakeConn()
    jev = JevClient("k")
    stats = await score_session(conn, jev, _input())
    # 2 eligible prompts + 1 confirmable uncached mode + 1 outcome
    assert route.call_count == 4 and stats.calls == 4
    assert stats.tokens == 400 == jev.tokens_used
    assert (stats.prompts, stats.modes, stats.outcomes, stats.errors) == (2, 1, 1, 0)
    assert stats.succeeded == {"s1"} and not stats.failed

    # Written in completion order: find prompt 1 rather than assume it came back first.
    prompt = next(w for w in conn.writes("INSERT INTO telemetry_fact_prompt_jev") if w[1] == 1)
    assert prompt[0:3] == ("s1", 1, "prompt_semantic.v2")
    assert prompt[3] == input_hash(PROMPT_SEMANTIC.key, prompt_state("Fix src/a.py"))
    answers = json.loads(prompt[4])
    assert answers["states_constraints"]["probability"] == 0.8
    assert set(answers["task_type"]["probabilities"]) == set(TASK_TYPES)
    assert prompt[5] == pytest.approx(0.8)  # spec_score = mean of the five criterion booleans
    assert prompt[6:8] == ("bugfix", 0.7)  # task_type, confidence
    assert prompt[8 : 8 + len(PROMPT_BOOLEAN_FEATURES)] == (0.8,) * len(PROMPT_BOOLEAN_FEATURES)
    assert prompt[-2] == 100
    assert json.loads(prompt[-1]) == dict.fromkeys(SPEC_CRITERIA, 0.8)

    mode = conn.writes("UPDATE telemetry_fact_session_failure_modes")[0]
    assert mode[:4] == ("s1", "retry_spiral", 0.8, "failure_mode_confirm.v1")
    assert mode[4] == input_hash(FAILURE_MODE_CONFIRM.key, "window A")
    asked = [json.loads(c.request.content)["questions"] for c in route.calls]
    assert {"retry_spiral"} in [set(q) for q in asked]

    outcome = conn.writes("INSERT INTO telemetry_fact_session_outcomes")[0]
    assert outcome[1] == "session_outcome.v1" and outcome[3] == "partial"
    assert json.loads(outcome[4])["partial"] == 0.7 and outcome[6] == 0.8

    stamp = conn.writes("UPDATE telemetry_prompt_quality_sessions")[0]
    assert json.loads(stamp[1]) == CURRENT_KEYS and stamp[2] == 400


@respx.mock
async def test_unchanged_inputs_are_not_re_asked():
    route = respx.post(EVALUATE_URL).mock(side_effect=jev_handler())
    digest = input_hash(PROMPT_SEMANTIC.key, prompt_state("Fix src/a.py"))
    conn = FakeConn(
        prompts={1: (PROMPT_SEMANTIC.key, digest)},
        outcome=(SESSION_OUTCOME.key, input_hash(SESSION_OUTCOME.key, "state")),
    )
    stats = await score_session(
        conn, JevClient("k"), _input(modes=[ModeCandidate("thrashing", "w", 0.2)])
    )
    assert route.call_count == 1 and stats.prompts == 1  # only prompt 3 ("yes")
    assert not conn.writes("telemetry_fact_session_outcomes")


@respx.mock
async def test_not_idle_skips_outcome_and_leaves_its_key_unstamped():
    respx.post(EVALUATE_URL).mock(side_effect=jev_handler())
    conn = FakeConn()
    await score_session(conn, JevClient("k"), _input(idle=False, modes=[]))
    assert not conn.writes("telemetry_fact_session_outcomes")
    stamp = conn.writes("UPDATE telemetry_prompt_quality_sessions")[0]
    assert "session_outcome" not in json.loads(stamp[1])


@respx.mock
async def test_failed_request_keeps_other_answers_and_marks_session_failed():
    respx.post(EVALUATE_URL).mock(side_effect=jev_handler(fail_names=frozenset({"retry_spiral"})))
    conn = FakeConn()
    stats = await score_session(conn, JevClient("k"), _input())
    assert "s1" in stats.failed and "mode:retry_spiral" in stats.failed["s1"]
    assert stats.errors == 1 and not stats.succeeded
    assert len(conn.writes("telemetry_fact_prompt_jev")) == 2
    assert not conn.writes("UPDATE telemetry_prompt_quality_sessions")  # no complete pass


@respx.mock
async def test_unknown_outcome_label_is_an_error_not_a_bad_row():
    def handle(request: httpx.Request) -> httpx.Response:
        resp = jev_handler()(request)
        body = resp.json()
        if "outcome" in body["answers"]:
            body["answers"]["outcome"]["choice"] = "great"
        return httpx.Response(200, json=body)

    respx.post(EVALUATE_URL).mock(side_effect=handle)
    conn = FakeConn()
    stats = await score_session(conn, JevClient("k"), _input(modes=[]))
    assert "outcome" in stats.failed["s1"] and not conn.writes("telemetry_fact_session_outcomes")


# ---------------------------------------------------------------- disabled by default


def _settings(**kw) -> SimpleNamespace:
    return SimpleNamespace(**{"JEV_ENABLED": False, "AI_GATEWAY_API_KEY": "", **kw})


def test_jev_is_disabled_by_default_even_with_a_key():
    assert Settings.model_fields["JEV_ENABLED"].default is False
    assert client_from_settings(_settings(AI_GATEWAY_API_KEY="k")) is None
    assert client_from_settings(_settings(JEV_ENABLED=True)) is None
    on = client_from_settings(_settings(JEV_ENABLED=True, AI_GATEWAY_API_KEY="k"))
    assert isinstance(on, JevClient)


class _Pool:
    def __init__(self) -> None:
        self.pool = SimpleNamespace(acquire=self._acquire)

    @asynccontextmanager
    async def _acquire(self):
        yield "conn"


@pytest.mark.parametrize("enabled", [False, True])
async def test_job_passes_a_client_only_when_enabled(monkeypatch, enabled):
    seen = {}

    async def fake_run(conn, *, lookback_hours, jev):
        seen["jev"] = jev
        return {"status": "completed"}

    async def fake_pool(ctx):
        return _Pool()

    settings = _settings(JEV_ENABLED=enabled, AI_GATEWAY_API_KEY="k")
    monkeypatch.setattr(job, "get_settings", lambda: settings)
    monkeypatch.setattr(job, "_resolve_telemetry_pool", fake_pool)
    monkeypatch.setattr(job, "run_incremental", fake_run)
    assert await job.process_prompt_quality({}, force=True) == {"status": "completed"}
    assert isinstance(seen["jev"], JevClient) is enabled


def test_stats_counters_line_up():
    s = jev_scoring.JevStats(calls=1, tokens=5)
    assert s.as_dict()["jev_tokens"] == 5 and set(s.as_dict()) == {
        f"jev_{k}" for k in jev_scoring.JevStats.COUNTERS
    }


@respx.mock
async def test_failed_session_error_never_contains_prompt_text():
    """A 400 echoing the state must not reach the persisted retry row (``stats.failed``)."""

    def echo(request: httpx.Request) -> httpx.Response:
        state = json.loads(request.content)["state"]
        return httpx.Response(400, json={"error": {"message": f"invalid: {state}"}})

    respx.post(EVALUATE_URL).mock(side_effect=echo)
    conn = FakeConn()
    stats = await score_session(
        conn, JevClient("k"), _input(prompts=[(1, "human", "TOP-SECRET prompt text")], modes=[])
    )
    assert "s1" in stats.failed and "TOP-SECRET" not in stats.failed["s1"]
    assert "status=400" in stats.failed["s1"]


def test_spec_score_is_the_mean_of_criterion_probabilities():
    from neura.telemetry.jev_questions import spec_probabilities, spec_score

    probs = dict(zip(SPEC_CRITERIA, (1.0, 0.0, 0.5, 0.25, 0.75), strict=True))
    answers = {c: {"type": "boolean", "probability": p} for c, p in probs.items()}
    assert spec_score(answers) == pytest.approx(0.5)
    assert spec_probabilities(answers) == probs
    del answers["gives_context"]
    assert spec_score(answers) is None  # partial answers never produce a misleading mean


# ---------------------------------------------------------------- durability + run budget


async def test_answers_are_written_as_they_arrive_so_cancellation_keeps_them():
    """A cron timeout mid-session must not discard answers that already came back."""
    import asyncio

    class SlowOutcomeJev:
        tokens_used = 0

        async def evaluate(self, state, qs):
            if qs.name == SESSION_OUTCOME.name:
                await asyncio.sleep(3600)  # never returns before the "timeout"
            answers = {name: jev_answer(q, name) for name, q in qs.questions.items()}
            return jev_scoring.JevResult(answers, 10, "typesafe-ai")

    conn = FakeConn()
    task = asyncio.ensure_future(score_session(conn, SlowOutcomeJev(), _input()))
    for _ in range(50):
        await asyncio.sleep(0)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert len(conn.writes("INSERT INTO telemetry_fact_prompt_jev")) == 2
    assert len(conn.writes("UPDATE telemetry_fact_session_failure_modes")) == 1
    assert not conn.writes("UPDATE telemetry_prompt_quality_sessions")


@respx.mock
async def test_run_budget_caps_calls_and_defers_the_rest():
    route = respx.post(EVALUATE_URL).mock(side_effect=jev_handler())
    budget = jev_scoring.JevBudget(max_calls=3)
    conn = FakeConn()
    first = await score_session(conn, JevClient("k"), _input(), budget)
    assert route.call_count == 3 and budget.calls == 3 and budget.exhausted()
    assert first.deferred == {"s1"} and first.deferred_calls == 1 and not first.failed
    assert not first.succeeded and not conn.writes("UPDATE telemetry_prompt_quality_sessions")

    second = await score_session(FakeConn(), JevClient("k"), _input(session_id="s2"), budget)
    assert route.call_count == 3 and second.deferred == {"s2"} and second.deferred_calls == 4


def test_budget_wall_time(monkeypatch):
    b = jev_scoring.JevBudget(max_seconds=10, started=100.0)
    monkeypatch.setattr(jev_scoring.time, "monotonic", lambda: 105.0)
    assert b.take() and b.calls == 1
    monkeypatch.setattr(jev_scoring.time, "monotonic", lambda: 111.0)
    assert not b.take() and b.as_dict() == {"jev_budget_calls": 1, "jev_budget_exhausted": True}
    s = SimpleNamespace(JEV_RUN_MAX_CALLS=7, JEV_RUN_MAX_SECONDS=9)
    b = jev_scoring.JevBudget.from_settings(s)
    assert (b.max_calls, b.max_seconds) == (7, 9)
    fields = Settings.model_fields
    assert fields["JEV_RUN_MAX_CALLS"].default > 0
    assert fields["JEV_RUN_MAX_SECONDS"].default < 1800  # inside the job's arq timeout


class _TxConn(FakeConn):
    def transaction(self):
        @asynccontextmanager
        async def tx():
            yield

        return tx()


async def test_deferred_sessions_are_queued_without_spending_an_attempt():
    conn = _TxConn()
    await jev_scoring.settle_jev_retries(conn, {"a", "b"}, {"c": "boom"}, deferred={"b"})
    deletes = [a for s, a in conn.executed if s.startswith("DELETE")]
    assert deletes == [(["a"],)]
    deferred = [(s, a) for s, a in conn.executed if "attempts, last_error" in s]
    assert [a for _, a in deferred] == [("b", jev_scoring.DEFERRED_ERROR)]
    assert "attempts + 1" not in deferred[0][0] and "SELECT s.id, 0" in deferred[0][0]


@respx.mock
async def test_outcome_cache_hit_advances_the_observed_last_event():
    """Otherwise ``list_outcome_due`` keeps re-selecting the same sessions and starves others."""
    from datetime import UTC, datetime

    route = respx.post(EVALUATE_URL).mock(side_effect=jev_handler())
    old, new = datetime(2026, 9, 1, tzinfo=UTC), datetime(2026, 9, 2, tzinfo=UTC)
    digest = input_hash(PROMPT_SEMANTIC.key, prompt_state("Fix src/a.py"))
    conn = FakeConn(
        prompts={1: (PROMPT_SEMANTIC.key, digest)},
        outcome=(SESSION_OUTCOME.key, input_hash(SESSION_OUTCOME.key, "state"), old),
    )
    await score_session(
        conn,
        JevClient("k"),
        _input(prompts=[(1, "human", "Fix src/a.py")], modes=[], last_event_at=new),
    )
    assert route.call_count == 0
    (upd,) = conn.writes("SET session_last_event_at")
    assert upd == ("s1", new)

    # Already current: no write.
    conn = FakeConn(
        prompts={1: (PROMPT_SEMANTIC.key, digest)},
        outcome=(SESSION_OUTCOME.key, input_hash(SESSION_OUTCOME.key, "state"), new),
    )
    await score_session(
        conn,
        JevClient("k"),
        _input(prompts=[(1, "human", "Fix src/a.py")], modes=[], last_event_at=new),
    )
    assert not conn.writes("SET session_last_event_at")
