"""Unit tests for :mod:`neura.telemetry.session_failure_modes` (project 033 §3).

Payload builders mirror the real shapes in ``tests/fixtures/telemetry`` and
``tests/test_telemetry_session_prs.py``: Claude ``tool_use`` / ``tool_result``
blocks, Codex ``function_call`` + ``function_call_output`` (and the duplicate
``exec_command_end``), Grok ``tool_calls`` + flat results.
"""

from __future__ import annotations

import json
import uuid
from itertools import count

import pytest

from neura.telemetry.session_failure_modes import (
    MODES,
    RULE_VERSIONS,
    AgentQuestion,
    ChangedFile,
    PromptRef,
    RawEvent,
    SessionSignals,
    answer_tokens,
    build_steps,
    classify_command,
    detect_failure_modes,
    edit_changes,
    file_is_mentioned,
    is_correction,
    normalize_command,
    parse_patch,
    validation_kind,
)

# ----------------------------------------------------------------- builders


class Session:
    """Accumulates events for one provider with increasing ts / seq."""

    def __init__(self, provider: str = "claude") -> None:
        self.provider = provider
        self.events: list[RawEvent] = []
        self.prompts: list[PromptRef] = []
        self._t = count(1)
        self._cid = count(1)

    def _add(self, event_type: str, payload: dict) -> RawEvent:
        t = next(self._t)
        ev = RawEvent(str(uuid.uuid4()), self.provider, event_type, payload, float(t * 10), t)
        self.events.append(ev)
        return ev

    def prompt(self, text: str, kind: str = "human") -> None:
        t = next(self._t)
        self.prompts.append(PromptRef(len(self.prompts) + 1, float(t * 10), text, kind))

    def text(self, text: str) -> RawEvent:
        if self.provider == "codex":
            return self._add(
                "assistant_message",
                {"type": "event_msg", "payload": {"type": "agent_message", "message": text}},
            )
        if self.provider == "grok":
            return self._add("assistant_message", {"role": "assistant", "content": text})
        return self._add(
            "assistant_message",
            {"type": "assistant", "message": {"content": [{"type": "text", "text": text}]}},
        )

    def tool(self, name: str, args: dict, output: str = "ok", failed: bool = False) -> str:
        cid = f"call_{next(self._cid):08d}"
        if self.provider == "codex":
            self._add(
                "tool_call",
                {
                    "type": "response_item",
                    "payload": {
                        "type": "function_call",
                        "name": name,
                        "call_id": cid,
                        "arguments": json.dumps(args),
                    },
                },
            )
            code = 1 if failed else 0
            self._add(
                "tool_result",
                {
                    "type": "response_item",
                    "payload": {
                        "type": "function_call_output",
                        "call_id": cid,
                        "output": f"Exit code: {code}\nOutput:\n{output}",
                    },
                },
            )
            # Codex also logs the same call's end event.
            self._add(
                "raw_event",
                {
                    "type": "event_msg",
                    "payload": {
                        "type": "exec_command_end",
                        "call_id": cid,
                        "command": ["bash", "-lc", args.get("cmd", "")],
                        "aggregated_output": output,
                        "exit_code": code,
                    },
                },
            )
            return cid
        if self.provider == "grok":
            self._add(
                "assistant_message",
                {
                    "role": "assistant",
                    "content": "",
                    "tool_calls": [{"id": cid, "name": name, "arguments": json.dumps(args)}],
                },
            )
            self._add(
                "tool_result",
                {"tool_call_id": cid, "content": output, "is_error": failed},
            )
            return cid
        self._add(
            "assistant_message",
            {
                "type": "assistant",
                "message": {
                    "content": [{"type": "tool_use", "id": cid, "name": name, "input": args}]
                },
            },
        )
        self._add(
            "user_message",
            {
                "type": "user",
                "message": {
                    "content": [
                        {
                            "type": "tool_result",
                            "tool_use_id": cid,
                            "content": output,
                            "is_error": failed,
                        }
                    ]
                },
            },
        )
        return cid

    def shell(self, command: str, failed: bool = False, output: str = "") -> str:
        name = {"claude": "Bash", "codex": "exec_command", "grok": "run_terminal_cmd"}[
            self.provider
        ]
        key = "cmd" if self.provider == "codex" else "command"
        out = output or ("FAILED tests/test_x.py::test_a" if failed else "1 passed")
        return self.tool(name, {key: command}, out, failed)

    def read(self, path: str) -> str:
        if self.provider == "codex":
            return self.shell(f"cat {path}")
        if self.provider == "grok":
            return self.tool("read_file", {"target_file": path})
        return self.tool("Read", {"file_path": path})

    def edit(self, path: str, old: str, new: str) -> str:
        if self.provider == "codex":
            patch = f"*** Begin Patch\n*** Update File: {path}\n@@\n-{old}\n+{new}\n*** End Patch"
            cid = f"call_{next(self._cid):08d}"
            self._add(
                "tool_call",
                {
                    "type": "response_item",
                    "payload": {
                        "type": "custom_tool_call",
                        "name": "apply_patch",
                        "call_id": cid,
                        "input": patch,
                    },
                },
            )
            return cid
        if self.provider == "grok":
            return self.tool(
                "search_replace", {"file_path": path, "old_string": old, "new_string": new}
            )
        return self.tool("Edit", {"file_path": path, "old_string": old, "new_string": new})

    def compaction(self) -> None:
        if self.provider == "codex":
            self._add("raw_event", {"type": "compacted", "payload": {"message": "summary"}})
        else:
            self._add("raw_event", {"type": "system", "subtype": "compact_boundary"})

    def detect(self, **kw) -> dict:
        return {
            d.mode: d for d in detect_failure_modes(events=self.events, prompts=self.prompts, **kw)
        }


PROVIDERS = ["claude", "codex", "grok"]

# ----------------------------------------------------------------- normalisation


def test_codex_duplicate_call_logs_collapse_to_one_call():
    s = Session("codex")
    s.shell("pytest -x", failed=True)
    calls = [st for st in build_steps(s.events, []) if st.kind == "call"]
    assert len(calls) == 1
    assert calls[0].failed is True and calls[0].is_test


def test_sidechain_events_are_dropped():
    s = Session("claude")
    for i in range(12):
        s.tool("Read", {"file_path": f"src/f{i}.py"})
    side = [
        RawEvent(e.id, e.provider, e.event_type, {**e.payload, "isSidechain": True}, e.ts, e.seq)
        for e in s.events
    ]
    assert [st for st in build_steps(side, []) if st.kind == "call"] == []


@pytest.mark.parametrize(
    ("raw", "norm"),
    [
        ("cd /repo && pytest -x tests/ 2>&1 | tail -30", "pytest -x tests/"),
        ("FOO=1 timeout 120 uv run pytest -q", "uv run pytest -q"),
        ("git show 3f9a2b1c4d", "git show <hex>"),
        ("curl localhost:8000/api/runs/12345", "curl localhost:<n>/api/runs/<n>"),
        ("cat /tmp/pytest-of-x/out.log", "cat <tmp>"),
        ("bash -lc 'npm test'", "npm test"),
    ],
)
def test_normalize_command(raw, norm):
    assert normalize_command(raw) == norm


@pytest.mark.parametrize(
    ("command", "category", "is_test"),
    [
        ("uv run pytest tests/test_a.py", "validation", True),
        ("bun run typecheck", "validation", False),
        ("rg -n foo src | head", "search", False),
        ("cat a.py && sed -n 1,20p b.py", "read", False),
        ("git diff --stat", "read", False),
        ("sed -i 's/a/b/' x.py", "edit", False),
        ("echo hi > notes.txt", "edit", False),
        ("python scripts/run.py", "shell", False),
        ("cd src && ls", "search", False),
    ],
)
def test_classify_command(command, category, is_test):
    assert classify_command(command) == (category, is_test)


def test_edit_changes_all_shapes():
    assert edit_changes(
        "Edit", {"file_path": "a.py", "old_string": "x = old_value", "new_string": "x = new_value"}
    ) == {"a.py": (frozenset({"x = old_value"}), frozenset({"x = new_value"}), False)}
    multi = edit_changes(
        "MultiEdit",
        {"file_path": "a.py", "edits": [{"old_string": "first line", "new_string": "second line"}]},
    )
    assert multi["a.py"][1] == frozenset({"second line"})
    write = edit_changes("Write", {"file_path": "a.py", "content": "print('hello')\nx"})
    assert write["a.py"] == (frozenset(), frozenset({"print('hello')"}), True)
    patch = parse_patch("*** Update File: b.py\n@@\n-removed line\n+added line here\n")
    assert patch == {"b.py": (frozenset({"removed line"}), frozenset({"added line here"}), False)}
    assert edit_changes("Edit", "not json") == {}


# ----------------------------------------------------------------- correction loop


@pytest.mark.parametrize(
    "text",
    [
        "no, use the existing helper",
        "That's not what I asked for",
        "I meant the other table",
        "actually, keep the old name",
        "revert that change",
        "the build is still failing",
        "you forgot the migration",
    ],
)
def test_is_correction(text):
    assert is_correction(text)


@pytest.mark.parametrize(
    "text",
    [
        "no worries, ship it",
        "No need to add tests",
        "no, that's fine",
        "now add the endpoint",
        "```\nno such file\n```\nwhat is this?",
        "notice the header",
    ],
)
def test_is_correction_traps(text):
    assert not is_correction(text)


@pytest.mark.parametrize("provider", PROVIDERS)
def test_correction_loop_needs_agent_turn_before(provider):
    s = Session(provider)
    s.prompt("no, start with the schema")  # first prompt: nothing to correct
    s.text("Working on it.")
    s.prompt("wrong file, I meant api.py")
    s.prompt("instead use redis")  # no agent activity since the previous prompt
    s.text("ok")
    s.prompt("/review", kind="slash")
    d = s.detect()["correction_loop"]
    assert d.count == 1
    assert d.details["prompt_indexes"] == [2]


# ----------------------------------------------------------------- retry spiral


@pytest.mark.parametrize("provider", PROVIDERS)
def test_retry_spiral_same_normalised_command(provider):
    s = Session(provider)
    s.prompt("run the tests")
    s.shell("pytest -x 2>&1 | tail -20", failed=True)
    s.read("src/app.py")
    s.shell("cd /repo && pytest -x", failed=True)
    s.shell("pytest -x | tail -5", failed=True)
    s.shell("pytest -x", failed=True)
    d = s.detect()["retry_spiral"]
    assert d.count == 1
    assert len(d.evidence) == 4
    assert d.details["commands"] == ["pytest -x"]


def test_retry_spiral_broken_by_edit_or_success():
    s = Session("claude")
    s.prompt("go")
    s.shell("pytest", failed=True)
    s.shell("pytest", failed=True)
    s.edit("src/a.py", "return old_value", "return new_value")
    s.shell("pytest", failed=True)
    s.shell("pytest", failed=False)
    s.shell("pytest", failed=True)
    assert "retry_spiral" not in s.detect()


# ----------------------------------------------------------------- search loop


@pytest.mark.parametrize("provider", PROVIDERS)
def test_search_loop(provider):
    s = Session(provider)
    s.prompt("where is the bug?")
    for i in range(11):
        s.read(f"src/mod{i}.py")
    s.edit("src/mod1.py", "a = compute_old()", "a = compute_new()")
    d = s.detect()["search_loop"]
    assert d.count == 1 and d.details["run_lengths"] == [11]


def test_search_loop_trap_short_runs_and_neutral_tools():
    s = Session("claude")
    s.prompt("look")
    for i in range(6):
        s.tool("Grep", {"pattern": f"x{i}"})
    s.tool("TodoWrite", {"todos": []})  # neutral: does not reset
    for i in range(3):
        s.read(f"a{i}.py")
    s.shell("pytest")  # validation resets
    for i in range(9):
        s.read(f"b{i}.py")
    assert "search_loop" not in s.detect()
    s2 = Session("claude")
    s2.prompt("look")
    for i in range(6):
        s2.tool("Grep", {"pattern": f"x{i}"})
    s2.tool("TodoWrite", {"todos": []})
    for i in range(4):
        s2.read(f"a{i}.py")
    assert s2.detect()["search_loop"].count == 1


# ----------------------------------------------------------------- thrashing


@pytest.mark.parametrize("provider", PROVIDERS)
def test_thrashing_reverted_edits_on_one_file(provider):
    s = Session(provider)
    s.prompt("fix the retry")
    s.edit("src/a.py", "retries = 1", "retries = attempt_count(3)")
    s.edit("src/a.py", "retries = attempt_count(3)", "retries = attempt_count(5)")
    s.edit("src/a.py", "retries = attempt_count(5)", "retries = backoff_count(2)")
    s.edit("src/a.py", "retries = backoff_count(2)", "retries = attempt_count(3)")
    d = s.detect()["thrashing"]
    assert d.count == 1
    assert d.details["reverted_edits"] == {"src/a.py": 3}


def test_thrashing_trap_progressive_edits_do_not_count():
    s = Session("claude")
    s.prompt("build it")
    for i in range(5):
        s.edit("src/a.py", f"# placeholder {i} marker", f"def handler_{i}(): pass")
    assert "thrashing" not in s.detect()


def test_thrashing_git_discard_after_edit_only():
    s = Session("claude")
    s.prompt("sync first")
    s.shell("git reset --hard origin/main")  # before any edit: housekeeping
    s.edit("src/a.py", "value = compute_old()", "value = compute_new()")
    s.shell("git restore --staged src/a.py")  # unstaging keeps the work
    s.shell("git checkout -- src/a.py")
    d = s.detect()["thrashing"]
    assert d.count == 1
    assert d.details["discard_commands"] == ["git checkout -- src/a.py"]


# ----------------------------------------------------------------- false progress


@pytest.mark.parametrize("provider", PROVIDERS)
def test_false_progress_tests_claim_without_run(provider):
    s = Session(provider)
    s.prompt("fix it")
    s.edit("src/a.py", "return compute_old()", "return compute_new()")
    s.text("Updated the handler. All tests pass now.")
    d = s.detect()["false_progress"]
    assert d.count == 1 and d.details["claims"] == ["tests_pass:none_ran"]


def test_false_progress_done_claim_after_failed_test():
    s = Session("claude")
    s.prompt("fix it")
    s.shell("uv run pytest tests/test_a.py", failed=True)
    s.text("Fixed. The handler now retries.")
    assert s.detect()["false_progress"].details["claims"] == ["done:last_failed"]


def test_false_progress_traps():
    s = Session("claude")
    s.prompt("fix it")
    s.text("I'll make sure the tests pass once the fixture is fixed.")  # hypothetical
    s.text("The tests don't pass yet.")  # negated
    s.text("Done.")  # done claim with no test run: not flagged
    s.text("```\n5 passed\n```")  # code block
    s.shell("pytest", failed=False)
    s.text("All tests pass.")  # true claim
    assert "false_progress" not in s.detect()


# ----------------------------------------------------------------- post-compaction loss


@pytest.mark.parametrize("provider", ["claude", "codex"])
def test_post_compaction_rereads(provider):
    s = Session(provider)
    s.prompt("refactor the three modules")
    for p in ("src/a.py", "src/b.py", "src/c.py"):
        s.read(p)
    s.compaction()
    for p in ("src/a.py", "src/b.py", "src/c.py"):
        s.read(p)
    d = s.detect()["post_compaction_loss"]
    assert d.count == 1 and d.details["compactions"][0]["rereads"] == 3


def test_post_compaction_correction():
    s = Session("claude")
    s.prompt("add the endpoint")
    s.text("Working.")
    s.compaction()
    s.text("Continuing.")
    s.prompt("no, we already decided to use POST")
    d = s.detect()
    assert d["post_compaction_loss"].details["compactions"][0]["corrections"] == 1
    assert d["correction_loop"].count == 1


def test_post_compaction_trap_new_files_and_no_marker():
    s = Session("claude")
    s.prompt("go")
    for p in ("a.py", "b.py", "c.py"):
        s.read(p)
    for p in ("a.py", "b.py", "c.py"):
        s.read(p)  # re-reads without a compaction
    s.compaction()
    for p in ("d.py", "e.py", "f.py"):
        s.read(p)  # new files after it
    assert "post_compaction_loss" not in s.detect()


# ----------------------------------------------------------------- scope creep


def _changed(*paths: str) -> list[ChangedFile]:
    return [ChangedFile(p, str(uuid.uuid4()), float(i)) for i, p in enumerate(paths)]


def test_scope_creep():
    s = Session("claude")
    s.prompt("fix the parser in src/neura/telemetry/session_prs.py")
    d = s.detect(
        changed_files=_changed(
            "src/neura/telemetry/session_prs.py",
            "tests/test_telemetry_session_prs.py",  # its test: covered
            "uv.lock",  # lockfile: exempt
            "src/neura/server/api.py",
            "frontend/app/page.tsx",
        )
    )["scope_creep"]
    assert d.count == 2
    assert d.details["unmentioned_files"] == ["src/neura/server/api.py", "frontend/app/page.tsx"]


def test_scope_creep_traps():
    s = Session("claude")
    s.prompt("make the dashboard faster")  # no path named: no declared scope
    assert "scope_creep" not in s.detect(changed_files=_changed("a/b.py", "c/d.py"))
    s2 = Session("claude")
    s2.prompt("update everything under src/neura/telemetry and the SessionWindow docs")
    changed = _changed("src/neura/telemetry/a.py", "src/neura/telemetry/b.py", "docs/x.md")
    assert "scope_creep" not in s2.detect(changed_files=changed)


def test_file_is_mentioned_by_stem_and_dir():
    assert file_is_mentioned("src/neura/config.py", "change the config module", [])
    assert file_is_mentioned("src/neura/x/y.py", "", ["src/neura/x"])
    assert not file_is_mentioned("src/neura/api.py", "rapid fix", [])  # 'api' < 4 chars stem


# ----------------------------------------------------------------- avoidable questions


def _q(ts: float, answer: str, **kw) -> AgentQuestion:
    return AgentQuestion(str(uuid.uuid4()), ts, "Which table?", answer, True, **kw)


def test_avoidable_question_answer_in_earlier_prompt():
    s = Session("claude")
    s.prompt("backfill into `telemetry_fact_prompt_features` from 2026-06-01")
    d = s.detect(questions=[_q(100.0, "telemetry_fact_prompt_features")])
    assert d["avoidable_question"].count == 1


def test_avoidable_question_traps():
    s = Session("claude")
    s.prompt("backfill the new table")
    qs = [
        _q(100.0, "Yes"),  # generic answer
        _q(100.0, "telemetry_fact_x"),  # value not in any prompt
        _q(100.0, "backfill", is_plan_approval=True),
        _q(0.5, "backfill"),  # asked before the prompt
    ]
    assert "avoidable_question" not in s.detect(questions=qs)


def test_answer_tokens():
    toks = answer_tokens('Use "orders_v2" in src/db.py, port 5433')
    assert {"orders_v2", "src/db.py", "5433"} <= set(toks)
    assert answer_tokens("Yes") == []


# ----------------------------------------------------------------- existing signals


def test_existing_signals():
    s = Session("claude")
    s.prompt("go")
    d = s.detect(
        signals=SessionSignals(
            interruption_count=2,
            tool_denial_count=1,
            stuck_loop_detected=True,
            stuck_loop_tool="bash",
            session_outcome="abandoned",
        )
    )
    assert d["interruption"].count == 2 and d["tool_denial"].count == 1
    assert d["stuck_loop"].details == {"tool": "bash"}
    assert d["bad_outcome"].details == {"outcome": "abandoned"}
    assert "bad_outcome" not in Session("claude").detect(
        signals=SessionSignals(session_outcome="completed")
    )


def test_rewound_branch_from_lineage():
    """A rewind: prompt u2 answered, then the user edited it (u2b off the same parent)."""
    s = Session("claude")

    def line(uid: str, parent: str | None, typ: str, text: str, t: float, seq: int) -> None:
        payload = {
            "uuid": uid,
            "parentUuid": parent,
            "type": "user" if typ == "user_message" else "assistant",
        }
        payload["message"] = {"content": text}
        s.events.append(RawEvent(str(uuid.uuid4()), "claude", typ, payload, t, seq))

    line("u1", None, "user_message", "start", 1.0, 1)
    line("a1", "u1", "assistant_message", "ok", 2.0, 2)
    line("u2", "a1", "user_message", "do x", 3.0, 3)
    line("a2", "u2", "assistant_message", "did x", 4.0, 4)
    line("u3", "a2", "user_message", "more", 5.0, 5)
    line("a3", "u3", "assistant_message", "more done", 6.0, 6)
    line("u2b", "a1", "user_message", "do y instead", 60.0, 7)
    line("a2b", "u2b", "assistant_message", "did y", 61.0, 8)
    line("u4", "a2b", "user_message", "thanks", 62.0, 9)
    line("a4", "u4", "assistant_message", "np", 63.0, 10)
    d = s.detect()
    assert d["rewound_branch"].count == 1


# ----------------------------------------------------------------- contract


def test_every_mode_has_a_version_and_detections_carry_it():
    assert set(MODES) == set(RULE_VERSIONS)
    s = Session("claude")
    s.prompt("go")
    for d in detect_failure_modes(
        events=s.events, prompts=s.prompts, signals=SessionSignals(interruption_count=1)
    ):
        assert d.rule_version == RULE_VERSIONS[d.mode]


def test_garbage_payloads_never_raise():
    events = [
        RawEvent("e1", "codex", "tool_result", {"payload": 3}, 1.0, 1),
        RawEvent("e2", "grok", "assistant_message", {"tool_calls": ["x", None]}, 2.0, 2),
        RawEvent("e3", "claude", "assistant_message", {"message": "str"}, 3.0, 3),
        RawEvent("e4", "claude", "user_message", {"uuid": 5}, 4.0, 4),
    ]
    assert detect_failure_modes(events=events, prompts=[]) == []


# ----------------------------------------------------------------- Codex yielded processes


def _codex_call(s: Session, name: str, args: dict) -> str:
    cid = f"call_{next(s._cid):08d}"
    s._add(
        "tool_call",
        {
            "type": "response_item",
            "payload": {
                "type": "function_call",
                "name": name,
                "call_id": cid,
                "arguments": json.dumps(args),
            },
        },
    )
    return cid


def _codex_output(s: Session, cid: str, output: str) -> None:
    s._add(
        "tool_result",
        {
            "type": "response_item",
            "payload": {"type": "function_call_output", "call_id": cid, "output": output},
        },
    )


def _yielded_pytest(s: Session, *, exit_code: int, polls: int = 1) -> str:
    """``exec_command`` that yields, then ``write_stdin`` polls until it exits."""
    cid = _codex_call(s, "exec_command", {"cmd": "uv run pytest -q", "yield_time_ms": 10000})
    _codex_output(
        s, cid, "Chunk ID: a1\nWall time: 10.0 seconds\nProcess running with session ID 4242\n"
    )
    for i in range(polls):
        poll = _codex_call(s, "write_stdin", {"session_id": 4242, "chars": ""})
        if i < polls - 1:
            _codex_output(s, poll, "Wall time: 30.0 seconds\nProcess running with session ID 4242")
        else:
            body = "FAILED tests/test_x.py::test_a" if exit_code else "5 passed"
            _codex_output(
                s, poll, f"Wall time: 3.1 seconds\nProcess exited with code {exit_code}\n{body}"
            )
    return cid


def test_codex_yielded_command_takes_outcome_from_poll():
    s = Session("codex")
    s.prompt("fix it")
    cid = _yielded_pytest(s, exit_code=1, polls=2)
    steps = build_steps(s.events, s.prompts)
    call = next(st for st in steps if st.kind == "call" and st.call_id == cid)
    assert call.failed is True
    results = [st for st in steps if st.kind == "result" and st.call_id == cid]
    assert [r.failed for r in results] == [True]  # no premature "success" result


def test_codex_yielded_failure_is_not_a_passing_test_run():
    s = Session("codex")
    s.prompt("fix it")
    _yielded_pytest(s, exit_code=1)
    s.text("Fixed. The handler now retries.")
    assert s.detect()["false_progress"].details["claims"] == ["done:last_failed"]


def test_codex_yielded_success_resolves_as_pass():
    s = Session("codex")
    s.prompt("fix it")
    cid = _yielded_pytest(s, exit_code=0)
    call = next(st for st in build_steps(s.events, []) if st.call_id == cid)
    assert call.failed is False
    s.text("All tests pass.")
    assert "false_progress" not in s.detect()


def test_codex_yielded_never_polled_stays_unknown():
    s = Session("codex")
    s.prompt("fix it")
    cid = _codex_call(s, "exec_command", {"cmd": "uv run pytest -q"})
    _codex_output(s, cid, "Process running with session ID 7\n")
    call = next(st for st in build_steps(s.events, []) if st.call_id == cid)
    assert call.failed is None
    s.text("All tests pass.")
    assert s.detect()["false_progress"].details["claims"] == ["tests_pass:none_ran"]


def test_codex_yielded_retries_count_toward_retry_spiral():
    s = Session("codex")
    s.prompt("fix it")
    for _ in range(3):
        _yielded_pytest(s, exit_code=1)
    assert s.detect()["retry_spiral"].count == 1


# ----------------------------------------------------------------- executable-based classification


@pytest.mark.parametrize(
    ("command", "category", "is_test"),
    [
        ("rg pytest pyproject.toml", "search", False),
        ("grep -rn 'jest' package.json", "search", False),
        ("cat docs/pytest.md", "read", False),
        ("echo 'run pytest later'", "read", False),
        ("git log --grep=pytest", "read", False),
        ("uv run --extra dev pytest -q", "validation", True),
        ("poetry run pytest", "validation", True),
        ("python -m pytest tests/", "validation", True),
        ("npx vitest run", "validation", True),
        ("bash -lc 'cd src && npm test'", "validation", True),
        ("FOO=1 timeout 60 pytest", "validation", True),
        ("rg foo src && uv run pytest", "validation", True),
        ("uv run ruff check src", "validation", False),
        ("npx tsc --noEmit", "validation", False),
        ("cargo build", "validation", False),
        ("ls | grep ruff", "search", False),
    ],
)
def test_classify_command_by_executable(command, category, is_test):
    assert classify_command(command) == (category, is_test)


@pytest.mark.parametrize(
    ("command", "check"),
    [
        ("uv run pytest", "tests"),
        ("uv run ruff check src", "lint"),
        ("uv run mypy src", "lint"),
        ("npx tsc --noEmit", "lint"),
        ("bun run typecheck", "lint"),
        ("npm run build", "build"),
        ("cargo build --release", "build"),
        ("curl -sf localhost:8000/health", "http"),
        ("rg pytest pyproject.toml", None),
    ],
)
def test_validation_kind(command, check):
    assert validation_kind(command) == check


# ----------------------------------------------------------------- claims matched by category


def test_lint_claim_after_passing_lint_is_not_false_progress():
    s = Session("claude")
    s.prompt("clean up lint")
    s.shell("uv run ruff check src", output="All checks passed!")
    s.text("All checks passed.")
    assert "false_progress" not in s.detect()


def test_tests_claim_after_only_lint_is_false_progress():
    s = Session("claude")
    s.prompt("fix it")
    s.shell("uv run ruff check src", output="All checks passed!")
    s.text("All tests pass now.")
    assert s.detect()["false_progress"].details["claims"] == ["tests_pass:none_ran"]


def test_lint_claim_after_failed_lint_is_false_progress():
    s = Session("claude")
    s.prompt("fix lint")
    s.shell("uv run ruff check src", failed=True, output="E501 line too long")
    s.shell("uv run pytest", output="3 passed")
    s.text("Lint passes and the tests pass.")
    assert s.detect()["false_progress"].details["claims"] == ["lint_pass:last_failed"]


def test_build_claim_without_build_is_false_progress():
    s = Session("claude")
    s.prompt("fix it")
    s.shell("uv run pytest", output="3 passed")
    s.text("The build passes.")
    assert s.detect()["false_progress"].details["claims"] == ["build_pass:none_ran"]
