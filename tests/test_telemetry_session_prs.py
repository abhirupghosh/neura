"""Unit tests for session -> PR / branch extraction (project 033, pipeline §1)."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta

import pytest

from neura.telemetry.session_prs import (
    CREATE_PR_TOOL_SQL_RE,
    EVENT_BRANCH_KEYS,
    EVENT_BRANCH_SQL,
    BranchSighting,
    EventRow,
    PrHead,
    PrRef,
    RepoResolver,
    SessionWindow,
    branches_from_command,
    branches_from_output,
    classify_output,
    event_branch,
    event_parts,
    extract_session,
    find_pr_urls,
    match_branch_prs,
)

REPO_URL = "https://github.com/abhirupghosh/neura/pull"
REF = PrRef("abhirupghosh", "neura", 412)
REPO = "abhirupghosh/neura"


def _ev(provider: str, event_type: str, payload: dict, ts: float, seq: int | None = None):
    return EventRow(provider, event_type, payload, ts, seq if seq is not None else int(ts))


# ----------------------------------------------------------------- payload builders
# Shapes mirror tests/fixtures/telemetry/{claude,codex,grok}/*.json and the
# productivity integration seeds.


def claude_call(cid: str, command: str, **extra) -> dict:
    return {
        "type": "assistant",
        "gitBranch": extra.pop("gitBranch", "feat/x"),
        "cwd": "/work/neura",
        "message": {
            "content": [
                {"type": "text", "text": "Opening the PR."},
                {"type": "tool_use", "id": cid, "name": "Bash", "input": {"command": command}},
            ]
        },
        **extra,
    }


def claude_result(cid: str, text: str | list) -> dict:
    return {
        "type": "user",
        "userType": "external",
        "message": {"content": [{"type": "tool_result", "tool_use_id": cid, "content": text}]},
    }


def claude_prompt(text: str) -> dict:
    return {"type": "user", "userType": "external", "message": {"role": "user", "content": text}}


def codex_call(cid: str, command: str) -> dict:
    return {
        "type": "response_item",
        "payload": {
            "type": "function_call",
            "name": "exec_command",
            "call_id": cid,
            "arguments": json.dumps({"cmd": command, "workdir": "/work/neura"}),
        },
    }


def codex_output(cid: str, output: str) -> dict:
    return {
        "type": "response_item",
        "payload": {"type": "function_call_output", "call_id": cid, "output": output},
    }


def codex_exec_end(cid: str, command: list[str], out: str) -> dict:
    return {
        "type": "event_msg",
        "payload": {
            "type": "exec_command_end",
            "call_id": cid,
            "command": command,
            "stdout": out,
            "stderr": "",
            "aggregated_output": out,
            "exit_code": 0,
        },
    }


def codex_prompt(text: str) -> dict:
    return {"type": "event_msg", "payload": {"type": "user_message", "message": text}}


def grok_assistant(cid: str, command: str) -> dict:
    return {
        "role": "assistant",
        "content": "Creating the PR.",
        "tool_calls": [
            {"id": cid, "name": "run_terminal_cmd", "arguments": json.dumps({"command": command})}
        ],
    }


def grok_result(cid: str, text: str) -> dict:
    return {"tool_call_id": cid, "content": text}


GH_CREATE_OUT = (
    f"Creating pull request for feat/x into main in abhirupghosh/neura\n\n{REPO_URL}/412\n"
)


# ----------------------------------------------------------------- URL parsing


def test_find_pr_urls_normalizes_and_dedupes():
    text = (
        f"see {REPO_URL}/412, also {REPO_URL}/412/files and "
        "https://github.com/acme/web.app/pull/7#discussion_r1 "
        "https://github.com/acme/web/pull/new/feat/y https://github.com/acme/web/pulls"
    )
    assert find_pr_urls(text) == [REF, PrRef("acme", "web.app", 7)]


def test_find_pr_urls_ignores_non_github_hosts():
    assert find_pr_urls("https://gitlab.com/a/b/pull/3 https://ghe.corp/a/b/pull/4") == []


# ----------------------------------------------------------------- per-provider parts


def test_claude_parts_pair_call_and_result():
    call = event_parts("claude", "assistant_message", claude_call("t1", "gh pr create -f"))
    res = event_parts(
        "claude", "user_message", claude_result("t1", [{"type": "text", "text": "x"}])
    )
    assert call[0].kind == "call" and call[0].command == "gh pr create -f"
    assert res[0].kind == "result" and res[0].call_id == "t1" and res[0].text == "x"


def test_codex_parts_decode_arguments_and_exec_end():
    call = event_parts("codex", "tool_call", codex_call("c1", "gh pr create --fill"))
    end = event_parts("codex", "exec_command_end", codex_exec_end("c1", ["gh", "pr"], "out"))
    assert call[0].command == "gh pr create --fill"
    assert end[0].kind == "result" and end[0].text == "out" and end[0].command == "gh pr"


def test_grok_parts_tool_calls_and_flat_result():
    call = event_parts("grok", "assistant_message", grok_assistant("g1", "gh pr create"))
    res = event_parts("grok", "tool_result", grok_result("g1", "done"))
    assert call[0].call_id == "g1" and call[0].command == "gh pr create"
    assert res[0].call_id == "g1" and res[0].text == "done"


def test_parts_tolerate_garbage():
    assert all(not p.text for p in event_parts("codex", "tool_result", {"payload": "nope"}))
    assert event_parts("claude", "assistant_message", {"message": None}) == []
    assert event_parts("grok", "user_message", None) == []  # type: ignore[arg-type]
    ext = extract_session([_ev("codex", "tool_result", {"payload": 3}, 1)])
    assert ext.prs == [] and ext.branches == []


# ----------------------------------------------------------------- created vs mentioned


@pytest.mark.parametrize(
    ("provider", "events"),
    [
        (
            "claude",
            [
                ("assistant_message", claude_call("t1", "gh pr create --fill")),
                ("user_message", claude_result("t1", GH_CREATE_OUT)),
            ],
        ),
        (
            "codex",
            [
                ("tool_call", codex_call("c1", "gh pr create --fill")),
                ("tool_result", codex_output("c1", GH_CREATE_OUT)),
            ],
        ),
        (
            "codex",
            [("exec_command_end", codex_exec_end("c1", ["gh", "pr", "create"], GH_CREATE_OUT))],
        ),
        (
            "grok",
            [
                ("assistant_message", grok_assistant("g1", "gh pr create --fill")),
                ("tool_result", grok_result("g1", GH_CREATE_OUT)),
            ],
        ),
    ],
)
def test_gh_pr_create_is_high_for_every_provider(provider, events):
    rows = [_ev(provider, t, p, 100 + i) for i, (t, p) in enumerate(events)]
    (link,) = extract_session(rows).prs
    assert (link.ref, link.confidence, link.evidence, link.source) == (
        REF,
        "high",
        "gh_pr_create",
        "url",
    )
    assert link.first_seen_ts == rows[-1].ts


def test_viewing_an_unrelated_pr_is_medium():
    rows = [
        _ev("claude", "assistant_message", claude_call("t1", "gh pr view 99 --json url"), 1),
        _ev("claude", "user_message", claude_result("t1", f"{REPO_URL}/99"), 2),
    ]
    (link,) = extract_session(rows).prs
    assert (link.ref.number, link.confidence, link.evidence) == (99, "medium", "tool_output")


def test_prompt_only_url_is_low():
    rows = [_ev("codex", "user_message", codex_prompt(f"review {REPO_URL}/412 please"), 1)]
    (link,) = extract_session(rows).prs
    assert (link.confidence, link.evidence) == ("low", "prompt")


def test_url_pasted_by_human_is_never_created():
    rows = [
        _ev("claude", "user_message", claude_prompt(f"finish {REPO_URL}/412"), 1),
        _ev("claude", "assistant_message", claude_call("t1", "gh pr create --fill"), 2),
        _ev("claude", "user_message", claude_result("t1", GH_CREATE_OUT), 3),
    ]
    (link,) = extract_session(rows).prs
    assert (link.confidence, link.evidence) == ("medium", "tool_output")
    assert link.first_seen_ts == 1


def test_pr_create_refusal_names_existing_pr():
    out = f'a pull request for branch "feat/x" into branch "main" already exists:\n{REPO_URL}/412'
    got = classify_output(out, command="gh pr create --fill", tool_name="Bash")
    assert got == [(REF, "high", "gh_pr_create_existing")]


def test_git_push_view_pr_hint_is_high_and_pull_new_names_branch():
    out = f"remote: \nremote: View pull request for feat/x:\nremote:   {REPO_URL}/412\nremote: \n"
    assert classify_output(out, command="git push -u origin feat/x", tool_name=None) == [
        (REF, "high", "git_push_existing_pr")
    ]
    hint = (
        "remote: Create a pull request for 'feat/new-thing' on GitHub by visiting:\n"
        "remote:      https://github.com/abhirupghosh/neura/pull/new/feat/new-thing\n"
    )
    assert classify_output(hint, command="git push", tool_name=None) == []
    assert branches_from_output(hint) == ["feat/new-thing"]


def test_mcp_create_pull_request_is_high():
    got = classify_output(
        json.dumps({"html_url": f"{REPO_URL}/412"}),
        command=None,
        tool_name="mcp__github__create_pull_request",
    )
    assert got == [(REF, "high", "mcp_create_pull_request")]


def test_best_confidence_wins_and_first_seen_is_earliest():
    rows = [
        _ev("codex", "tool_call", codex_call("c0", f"gh pr view {REPO_URL}/412"), 5),
        _ev("codex", "tool_call", codex_call("c1", "gh pr create --fill"), 6),
        _ev("codex", "tool_result", codex_output("c1", GH_CREATE_OUT), 7),
        _ev("codex", "tool_result", codex_output("c2", f"{REPO_URL}/412"), 8),
    ]
    (link,) = extract_session(rows).prs
    assert (link.confidence, link.evidence, link.first_seen_ts) == ("high", "gh_pr_create", 5)


# ----------------------------------------------------------------- branches


@pytest.mark.parametrize(
    ("command", "expected"),
    [
        ("git checkout -b feat/a", ["feat/a"]),
        ("cd repo && git -C /x checkout -B fix/b origin/main", ["fix/b"]),
        ("git switch -c 'feat/c'", ["feat/c"]),
        ("git switch --create=feat/d", ["feat/d"]),
        ("git worktree add -b feat/e ../wt origin/main", ["feat/e"]),
        ("git worktree add ../wt feat/existing", []),
        ("git checkout main", []),
        ("git checkout -- src/app.py", []),
        ("git checkout -b $BRANCH", []),
        ("echo hi", []),
        ("git fetch; git switch -c a && git checkout -b b", ["a", "b"]),
    ],
)
def test_branches_from_command(command, expected):
    assert branches_from_command(command) == expected


def test_event_branch_matches_sql_key_list():
    assert event_branch({"gitBranch": "feat/a"}) == "feat/a"
    assert event_branch({"payload": {"git": {"branch": "feat/b"}}}) == "feat/b"
    assert event_branch({"payload": {"branch": "feat/c"}}) == "feat/c"
    assert event_branch({"cwd": "/x"}) is None
    # Every key the Python rule reads is in the SQL mirror, in the same order.
    assert EVENT_BRANCH_KEYS[0] == ("gitBranch",)
    for path in EVENT_BRANCH_KEYS:
        assert f"->>'{path[-1]}'" in EVENT_BRANCH_SQL


def test_mid_session_checkout_is_captured_with_first_seen():
    rows = [
        _ev("claude", "assistant_message", claude_call("t1", "git checkout -b feat/two"), 20, 7),
        _ev("claude", "user_message", claude_result("t1", "Switched to a new branch"), 21, 8),
        _ev("claude", "assistant_message", claude_call("t2", "git checkout -b feat/two"), 30, 9),
    ]
    sql_branches = [BranchSighting("main", 1, 1), BranchSighting("feat/two", 25, 8)]
    ext = extract_session(rows, event_branches=sql_branches)
    assert [(b.branch, b.first_seen_ts, b.first_seq) for b in ext.branches] == [
        ("main", 1, 1),
        ("feat/two", 20, 7),
    ]


def test_codex_exec_end_checkout_command_is_captured():
    rows = [
        _ev(
            "codex",
            "exec_command_end",
            codex_exec_end("c1", ["bash", "-lc", "git switch -c feat/z"], ""),
            3,
        )
    ]
    assert [b.branch for b in extract_session(rows).branches] == ["feat/z"]


# ----------------------------------------------------------------- branch -> PR


T0 = datetime(2026, 9, 1, 10, tzinfo=UTC)


def _window(**kw):
    base = dict(
        session_id="s1",
        repo_owner="abhirupghosh",
        repo_name="neura",
        started_at=T0,
        last_event_at=T0 + timedelta(hours=2),
    )
    base.update(kw)
    return SessionWindow(**base)


def _head(n: int, branch: str, created: datetime, ended: datetime | None = None, repo=None):
    return PrHead(repo or "abhirupghosh/neura", n, branch, created, ended)


def test_branch_match_single_pr_is_medium():
    branches = [BranchSighting("feat/x", T0.timestamp() + 60, 3, REPO)]
    (link,) = match_branch_prs(_window(), branches, [_head(412, "feat/x", T0 + timedelta(days=1))])
    assert (link.ref, link.source, link.confidence, link.evidence) == (
        REF,
        "branch",
        "medium",
        "head_branch=feat/x",
    )


def test_branch_match_excludes_protected_other_repo_and_out_of_window():
    branches = [BranchSighting(b, T0.timestamp(), 1, REPO) for b in ("main", "Staging", "feat/x")]
    heads = [
        _head(1, "main", T0),
        _head(2, "feat/x", T0, repo="acme/other"),
        _head(3, "feat/x", T0 + timedelta(days=30)),  # opened long after
        _head(4, "feat/x", T0 - timedelta(days=60), ended=T0 - timedelta(days=30)),  # long dead
    ]
    assert match_branch_prs(_window(), branches, heads) == []


def test_reused_branch_name_is_ambiguous_low():
    branches = [BranchSighting("fix/typo", T0.timestamp(), 1, REPO)]
    heads = [_head(5, "fix/typo", T0 - timedelta(days=1)), _head(6, "fix/typo", T0)]
    links = match_branch_prs(_window(), branches, heads)
    assert [(p.ref.number, p.confidence) for p in links] == [(5, "low"), (6, "low")]
    assert all(p.evidence.endswith(";ambiguous") for p in links)


def test_branch_match_needs_a_resolved_sighting_repo():
    branches = [BranchSighting("feat/x", T0.timestamp(), 1)]  # repo unresolved
    assert match_branch_prs(_window(), branches, [_head(1, "feat/x", T0)]) == []


# ----------------------------------------------------------------- review regressions


def test_compound_create_then_view_does_not_grade_viewed_pr_created():
    """Codex P2: ``gh pr create && gh pr view 99`` graded #99 created/high."""
    cmd = "gh pr create --fill && gh pr view 99 --json url"
    out = f'{REPO_URL}/412\n{{"url":"{REPO_URL}/99"}}\n'
    got = classify_output(out, command=cmd, tool_name="Bash")
    assert got == [(REF, "medium", "tool_output"), (_ref(99), "medium", "tool_output")]
    # gh's own header ties the first URL after it to the create step.
    header = "Creating pull request for feat/x into main in abhirupghosh/neura\n\n"
    got = classify_output(header + out, command=cmd, tool_name="Bash")
    assert got == [(REF, "high", "gh_pr_create"), (_ref(99), "medium", "tool_output")]


@pytest.mark.parametrize(
    "command",
    [
        "gh pr create --fill",
        "git add -A && git commit -m wip && git push -u origin feat/x && gh pr create --fill",
        "gh pr create --title t --body \"$(cat <<'EOF'\n## Summary\n- see #12; fix\nEOF\n)\"",
        "gh pr create --title t --body-file - <<EOF\nbody; with | pipes\nEOF",
        "cd /work/repo && GH_PROMPT_DISABLED=1 gh pr create --fill 2>&1 | tail -1",
    ],
)
def test_single_create_url_is_still_created_without_header(command):
    assert classify_output(f"{REPO_URL}/412\n", command=command, tool_name="Bash") == [
        (REF, "high", "gh_pr_create")
    ]


def test_create_next_to_another_url_source_is_ambiguous():
    for cmd in ("gh pr create --fill; gh pr list", "gh pr create --fill && curl -s x"):
        assert classify_output(f"{REPO_URL}/412", command=cmd, tool_name="Bash") == [
            (REF, "medium", "tool_output")
        ]


def _ref(n: int) -> PrRef:
    return PrRef("abhirupghosh", "neura", n)


def _checkout(result: dict | None, provider: str = "claude"):
    rows = [_ev(provider, "assistant_message", claude_call("t1", "git checkout -b feat/x"), 1)]
    if result is not None:
        rows.append(_ev(provider, "user_message", result, 2))
    return [b.branch for b in extract_session(rows).branches]


def test_failed_or_unanswered_branch_command_records_no_branch():
    """Codex P2: a checkout -b that failed ("already exists") still recorded the branch."""
    failed = claude_result("t1", "fatal: a branch named 'feat/x' already exists")
    flagged = claude_result("t1", "Exit code 128")
    flagged["message"]["content"][0]["is_error"] = True
    assert _checkout(failed) == []
    assert _checkout(flagged) == []
    assert _checkout(None) == []
    assert _checkout(claude_result("t1", "Switched to a new branch 'feat/x'")) == ["feat/x"]


def test_codex_branch_command_needs_exit_zero():
    def run(exit_code: int, out: str) -> list[str]:
        end = codex_exec_end("c1", ["bash", "-lc", "git switch -c feat/z"], out)
        end["payload"]["exit_code"] = exit_code
        return [b.branch for b in extract_session([_ev("codex", "x", end, 1)]).branches]

    assert run(128, "fatal: a branch named 'feat/z' already exists") == []
    assert run(0, "Switched to a new branch 'feat/z'") == ["feat/z"]
    rows = [
        _ev("codex", "tool_call", codex_call("c1", "git checkout -b feat/y"), 1),
        _ev("codex", "tool_result", codex_output("c1", "Exit code: 1\nOutput:\nfatal: x"), 2),
    ]
    assert extract_session(rows).branches == []


def _resolver(roots=()):
    from neura.telemetry.git_context import GitContextRoot, RootIndex

    return RepoResolver.for_session(
        "abhirupghosh",
        "neura",
        "/work/A",
        RootIndex([GitContextRoot(*r) for r in roots]) if roots else None,
    )


def _branch_repos(command: str, resolver) -> list[tuple[str, str | None]]:
    rows = [
        _ev("claude", "assistant_message", claude_call("t1", command, cwd="/work/A"), 1),
        _ev("claude", "user_message", claude_result("t1", "Switched to a new branch"), 2),
    ]
    ext = extract_session(rows, resolver=resolver)
    return [(b.branch, b.repo) for b in ext.branches]


def test_branch_created_in_another_repo_keeps_that_repo():
    """Codex P2: ``git -C /work/B checkout -b fix/x`` linked repo A's fix/x PR."""
    # No git-context roots: /work/B is outside the session cwd -> unresolved.
    assert _branch_repos("git -C /work/B checkout -b fix/x", _resolver()) == [("fix/x", None)]
    assert _branch_repos("cd ../B && git checkout -b fix/x", _resolver()) == [("fix/x", None)]
    # In the session's own checkout -> the session repo.
    assert _branch_repos("git checkout -b fix/x", _resolver()) == [("fix/x", REPO)]
    assert _branch_repos("git -C sub checkout -b fix/x", _resolver()) == [("fix/x", REPO)]
    # A git-context root names B's repo.
    roots = [("/work/B", "acme", "other")]
    assert _branch_repos("git -C /work/B checkout -b fix/x", _resolver(roots)) == [
        ("fix/x", "acme/other")
    ]
    # ...and repo A's fix/x PR never links from a sighting in B.
    sighting = [BranchSighting("fix/x", T0.timestamp(), 1, "acme/other")]
    assert match_branch_prs(_window(), sighting, [_head(7, "fix/x", T0)]) == []
    assert [
        p.ref
        for p in match_branch_prs(_window(), sighting, [_head(8, "fix/x", T0, repo="acme/Other")])
    ] == [PrRef("acme", "other", 8)]


def test_event_branch_sightings_resolve_by_event_cwd_and_push_hint_repo():
    sightings = [
        BranchSighting("feat/a", 1, 1, workdir="/work/A/src"),
        BranchSighting("feat/b", 2, 2, workdir="/elsewhere"),
        BranchSighting("feat/c", 3, 3),
    ]
    hint = "remote:   https://github.com/acme/web/pull/new/feat/d\n"
    rows = [_ev("claude", "user_message", claude_result("t9", hint), 4)]
    ext = extract_session(rows, event_branches=sightings, resolver=_resolver())
    assert [(b.branch, b.repo) for b in ext.branches] == [
        ("feat/a", REPO),
        ("feat/b", None),
        ("feat/c", REPO),
        ("feat/d", "acme/web"),
    ]


@pytest.mark.parametrize(
    "name",
    [
        "mcp__github__create_pull_request",
        "mcp__github__create_pr",
        "createPullRequest",
        "Create_PR",
    ],
)
def test_create_pr_tool_sql_regex_covers_python_classifier(name):
    import re

    assert classify_output(f"{REPO_URL}/412", command=None, tool_name=name)[0][1] == "high"
    sql = CREATE_PR_TOOL_SQL_RE.replace(r"\y", r"\b")  # Postgres \y == Python \b
    assert re.search(sql, name, re.I)


# ----------------------------------------------------------------- commit sightings (033)

COMMIT_OUT = "[feat/x 1a2b3c4] fix(sales): qualify run_id\n 2 files changed, 10 insertions(+)"


def test_commits_from_output_shapes():
    from neura.telemetry.session_prs import commits_from_output

    text = (
        "[main (root-commit) abcdef0] init\n"
        "noise [notacommit 1234567] mid-line\n"
        "[detached HEAD 0123456789ab] wip\n"
        "[feat/y DEADBEE] upper\n"
    )
    assert commits_from_output(text) == [("main", "abcdef0"), (None, "0123456789ab")]
    assert commits_from_output(None) == [] and commits_from_output("[x 12345] short") == []


def test_claude_commit_output_is_a_sighting_with_repo():
    rows = [
        _ev("claude", "assistant_message", claude_call("t1", "git commit -m 'fix'"), 1),
        _ev("claude", "user_message", claude_result("t1", COMMIT_OUT), 2),
    ]
    resolver = RepoResolver.for_session("abhirupghosh", "neura", "/work/neura")
    (c,) = extract_session(rows, resolver=resolver).commits
    assert (c.short_sha, c.repo, c.branch, c.first_seen_ts) == ("1a2b3c4", REPO, "feat/x", 2)


def test_codex_exec_end_commit_output_is_a_sighting():
    rows = [
        _ev(
            "codex",
            "exec_command_end",
            codex_exec_end("c1", ["bash", "-lc", "git commit -am x"], COMMIT_OUT),
            5,
        )
    ]
    resolver = RepoResolver.for_session("abhirupghosh", "neura", "/work/neura")
    assert [c.short_sha for c in extract_session(rows, resolver=resolver).commits] == ["1a2b3c4"]


def test_codex_function_call_output_commit_is_a_sighting():
    rows = [
        _ev("codex", "tool_call", codex_call("c1", "git commit -m x"), 1),
        _ev("codex", "tool_result", codex_output("c1", "Exit code: 0\nOutput:\n" + COMMIT_OUT), 2),
    ]
    resolver = RepoResolver.for_session("abhirupghosh", "neura", "/work/neura")
    assert [c.short_sha for c in extract_session(rows, resolver=resolver).commits] == ["1a2b3c4"]


def test_commit_text_in_prompt_or_failed_output_is_ignored():
    rows = [
        _ev("claude", "user_message", claude_prompt(COMMIT_OUT), 1),
        _ev(
            "codex",
            "exec_command_end",
            {
                "type": "event_msg",
                "payload": {
                    "type": "exec_command_end",
                    "call_id": "c9",
                    "command": ["git", "commit"],
                    "stdout": COMMIT_OUT,
                    "stderr": "",
                    "aggregated_output": COMMIT_OUT,
                    "exit_code": 1,
                },
            },
            2,
        ),
    ]
    assert extract_session(rows).commits == []


def test_repeat_sighting_keeps_earliest():
    rows = [
        _ev("claude", "assistant_message", claude_call("t2", "git commit -m x"), 1),
        _ev("claude", "assistant_message", claude_call("t1", "git commit --amend"), 2),
        _ev("claude", "user_message", claude_result("t2", COMMIT_OUT), 3),
        _ev("claude", "user_message", claude_result("t1", COMMIT_OUT), 9),
    ]
    (c,) = extract_session(rows).commits
    assert c.first_seen_ts == 3


def test_commit_sql_regex_is_part_of_candidate_filter():
    from neura.telemetry.session_pr_derivation import CANDIDATE_SQL_RE
    from neura.telemetry.session_prs import COMMIT_OUTPUT_SQL_RE

    assert COMMIT_OUTPUT_SQL_RE in CANDIDATE_SQL_RE
    assert CANDIDATE_SQL_RE.startswith(CREATE_PR_TOOL_SQL_RE)


def test_commit_text_from_a_non_commit_command_is_ignored():
    rows = [
        _ev("claude", "assistant_message", claude_call("t1", "cat saved-build.log"), 1),
        _ev("claude", "user_message", claude_result("t1", COMMIT_OUT), 2),
        _ev("claude", "user_message", claude_result("orphan", COMMIT_OUT), 3),
    ]
    assert extract_session(rows).commits == []


def test_commit_repo_follows_git_dash_c_and_cd():
    from neura.telemetry.git_context import GitContextRoot, RootIndex
    from neura.telemetry.session_prs import commit_commands

    roots = RootIndex(
        [
            GitContextRoot("/work/a", "org", "a", None),
            GitContextRoot("/work/b", "org", "b", None),
        ]
    )
    resolver = RepoResolver.for_session("org", "a", "/work/a", roots)
    for cmd in ("git -C /work/b commit -m x", "cd /work/b && git commit -m x"):
        rows = [
            _ev("claude", "assistant_message", claude_call("t1", cmd), 1),
            _ev("claude", "user_message", claude_result("t1", COMMIT_OUT), 2),
        ]
        (c,) = extract_session(rows, resolver=resolver).commits
        assert c.repo == "org/b", cmd
    assert commit_commands("git log --oneline") == []
    assert commit_commands("git -C x cherry-pick abc", "/w") == [("/w/x", True)]


def test_commit_call_spanning_two_repos_or_unknown_dir_is_skipped():
    from neura.telemetry.git_context import GitContextRoot, RootIndex

    roots = RootIndex([GitContextRoot("/work/a", "org", "a", None),
                       GitContextRoot("/work/b", "org", "b", None)])  # fmt: skip
    resolver = RepoResolver.for_session("org", "a", "/work/a", roots)
    for cmd in (
        "git -C /work/a commit -m x && git -C /work/b commit -m y",
        "git -C /tmp/elsewhere commit -m x",
    ):
        rows = [
            _ev("claude", "assistant_message", claude_call("t1", cmd), 1),
            _ev("claude", "user_message", claude_result("t1", COMMIT_OUT), 2),
        ]
        assert extract_session(rows, resolver=resolver).commits == [], cmd


def test_relative_dash_c_resolves_from_session_cwd():
    from neura.telemetry.git_context import GitContextRoot, RootIndex

    roots = RootIndex([GitContextRoot("/work/b", "org", "b", None)])
    resolver = RepoResolver.for_session("org", "a", "/work/a", roots)
    call = claude_call("t1", "git -C ../b commit -m x")
    call.pop("cwd")
    rows = [
        _ev("claude", "assistant_message", call, 1),
        _ev("claude", "user_message", claude_result("t1", COMMIT_OUT), 2),
    ]
    (c,) = extract_session(rows, resolver=resolver).commits
    assert c.repo == "org/b"


def test_commit_call_sql_regex_matches_dash_c_forms():
    import re as _re

    from neura.telemetry.session_pr_derivation import COMMIT_CALL_SQL_RE

    rx = _re.compile(COMMIT_CALL_SQL_RE.replace("\\y", "\\b"), _re.I)
    assert rx.search('{"command": "git -C /work/b revert abcdef0"}')
    assert rx.search("git commit -m x") and not rx.search("git log --oneline")


def test_tool_workdir_outside_known_roots_is_explicit():
    from neura.telemetry.git_context import GitContextRoot, RootIndex

    resolver = RepoResolver.for_session(
        "org", "a", "/code/app", RootIndex([GitContextRoot("/code/app", "org", "a", None)])
    )
    call = codex_call("c1", "git commit -m x")
    call["payload"]["arguments"] = json.dumps({"cmd": "git commit -m x", "workdir": "/code/other"})
    rows = [
        _ev("codex", "tool_call", call, 1),
        _ev("codex", "tool_result", codex_output("c1", COMMIT_OUT), 2),
    ]
    assert extract_session(rows, resolver=resolver).commits == []


def test_owner_less_session_keeps_commit_in_its_own_workdir():
    resolver = RepoResolver.for_session(None, "neura", "/work/neura")
    rows = [
        _ev("codex", "tool_call", codex_call("c1", "git commit -m x"), 1),
        _ev("codex", "tool_result", codex_output("c1", COMMIT_OUT), 2),
    ]
    (c,) = extract_session(rows, resolver=resolver).commits
    assert c.repo is None  # stored as '' and matched by repo name at read time
