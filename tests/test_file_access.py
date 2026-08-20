"""File-access extractors against redacted Claude / Codex / Grok samples."""

from __future__ import annotations

import json

from neura.telemetry.file_access import extract_file_accesses


def test_claude_read_and_edit() -> None:
    payload = {
        "type": "assistant",
        "cwd": "/home/abhirup/data/code/neura",
        "message": {
            "content": [
                {
                    "type": "tool_use",
                    "name": "Read",
                    "input": {
                        "file_path": "/home/abhirup/data/code/neura/src/neura/config.py"
                    },
                },
                {
                    "type": "tool_use",
                    "name": "Edit",
                    "input": {
                        "file_path": "/home/abhirup/data/code/neura/src/neura/config.py",
                        "old_string": "a",
                        "new_string": "b",
                    },
                },
            ]
        },
    }
    rows = extract_file_accesses(payload, provider="claude", repo_name="neura")
    kinds = {(r.path_rel, r.access) for r in rows}
    assert ("src/neura/config.py", "read") in kinds
    assert ("src/neura/config.py", "edit") in kinds
    assert all(r.via.startswith("claude.") for r in rows)


def test_codex_patch_apply_end_many_files() -> None:
    payload = {
        "type": "event_msg",
        "payload": {
            "type": "patch_apply_end",
            "changes": {
                "/home/abhirup/neura/src/neura/config.py": {"type": "update"},
                "/home/abhirup/neura/docs/foo.md": {"type": "add"},
            },
        },
    }
    rows = extract_file_accesses(payload, provider="codex", repo_name="neura")
    rels = {r.path_rel for r in rows}
    assert rels == {"src/neura/config.py", "docs/foo.md"}
    assert all(r.via == "codex.patch_apply_end" for r in rows)


def test_grok_read_file_and_hunk() -> None:
    root = "/home/abhirup/.t3/worktrees/neura/t3code-10246a35"
    read_payload = {
        "type": "assistant",
        "tool_calls": [
            {
                "name": "read_file",
                "arguments": f'{{"target_file":"{root}/src/neura/storage/s3.py"}}',
            }
        ],
        "git_root_dir": root + "/",
        "git_remotes": ["https://github.com/abhirupghosh/neura.git"],
    }
    reads = extract_file_accesses(read_payload, provider="grok")
    assert len(reads) == 1
    assert reads[0].path_rel == "src/neura/storage/s3.py"
    assert reads[0].access == "read"
    assert reads[0].repo_owner == "abhirupghosh"

    hunk = {
        "hunkId": "74c013ba-9182-4b11-a7a0-ae4e88e1c879",
        "filePath": f"{root}/src/neura/storage/s3.py",
        "linesAdded": 39,
        "linesRemoved": 0,
        "eventType": "added",
        "git_root_dir": root + "/",
    }
    edits = extract_file_accesses(hunk, provider="grok", repo_name="neura")
    assert len(edits) == 1
    assert edits[0].access == "write"
    assert edits[0].lines_added == 39
    assert edits[0].via == "grok.hunk_records"


def test_insight_rollups_from_mixed_host_samples() -> None:
    """Smoke the questions the transcript graph must answer.

    Not a UI test — proves extractors + identity are enough to count
    reads vs edits, keep a workflow label, and keep a human prompt.
    """
    from collections import Counter

    from neura.telemetry.chat_network import first_user_text, session_kind_from_payload

    events = [
        (
            "grok",
            {
                "type": "user",
                "content": [{"type": "text", "text": "enable video uploads for PR evidence"}],
            },
        ),
        (
            "grok",
            {
                "type": "assistant",
                "tool_calls": [
                    {
                        "name": "read_file",
                        "arguments": ('{"target_file":"/repo/src/neura/storage/s3.py"}'),
                    }
                ],
                "git_root_dir": "/repo/",
            },
        ),
        (
            "grok",
            {
                "hunkId": "h1",
                "filePath": "/repo/src/neura/storage/s3.py",
                "eventType": "added",
                "linesAdded": 12,
                "git_root_dir": "/repo/",
            },
        ),
        (
            "claude",
            {
                "runId": "wf_83151ccc-357",
                "workflowName": "p3-drmg-continuation",
                "workflowProgress": [{"type": "workflow_phase", "title": "Review"}],
            },
        ),
        (
            "codex",
            {
                "type": "event_msg",
                "payload": {
                    "type": "patch_apply_end",
                    "changes": {
                        "/repo/src/neura/config.py": {"type": "update"},
                        "/repo/docs/foo.md": {"type": "add"},
                    },
                },
            },
        ),
    ]
    reads: Counter[str] = Counter()
    edits: Counter[str] = Counter()
    workflow_names: list[str] = []
    prompts: list[str] = []
    for provider, payload in events:
        if session_kind_from_payload(payload) == "workflow_run":
            workflow_names.append(str(payload.get("workflowName")))
        text = first_user_text(payload)
        if text:
            prompts.append(text)
        for row in extract_file_accesses(payload, provider=provider, repo_name="repo"):
            if row.access == "read":
                reads[row.path_rel] += 1
            else:
                edits[row.path_rel] += 1
    assert reads.most_common(1)[0] == ("src/neura/storage/s3.py", 1)
    assert "src/neura/storage/s3.py" in edits
    assert "src/neura/config.py" in edits
    assert workflow_names == ["p3-drmg-continuation"]
    assert prompts[0].startswith("enable video uploads")


def test_codex_abs_path_uses_session_cwd() -> None:
    payload = {
        "type": "event_msg",
        "payload": {
            "type": "patch_apply_end",
            "changes": {"/home/abhirup/neura/src/neura/config.py": {"type": "update"}},
        },
    }
    rows = extract_file_accesses(
        payload,
        provider="codex",
        cwd="/home/abhirup/neura",
    )
    assert [r.path_rel for r in rows] == ["src/neura/config.py"]


def test_same_file_two_worktrees_share_locator() -> None:
    from neura.telemetry.file_access import extract_knowledge_touches

    claude_wt = {
        "message": {
            "content": [
                {
                    "type": "tool_use",
                    "name": "Read",
                    "input": {
                        "file_path": (
                            "/home/abhirup/code/neura/.claude/worktrees/"
                            "feat-x/src/neura/config.py"
                        )
                    },
                }
            ]
        }
    }
    t3 = {
        "message": {
            "content": [
                {
                    "type": "tool_use",
                    "name": "Read",
                    "input": {
                        "file_path": (
                            "/home/abhirup/.t3/worktrees/neura/"
                            "t3code-10246a35/src/neura/config.py"
                        )
                    },
                }
            ]
        }
    }
    a = extract_knowledge_touches(claude_wt, provider="claude")
    b = extract_knowledge_touches(t3, provider="claude")
    assert a[0].locator == b[0].locator == "src/neura/config.py"
    assert a[0].repo_name == b[0].repo_name == "neura"


def test_session_cwd_a_file_in_clone_b_attributes_b() -> None:
    from neura.telemetry.file_access import extract_knowledge_touches

    payload = {
        "cwd": "/home/abhirup/code/repo-a",
        "message": {
            "content": [
                {
                    "type": "tool_use",
                    "name": "Read",
                    "input": {"file_path": "/home/abhirup/code/repo-b/src/foo.py"},
                }
            ]
        },
    }
    rows = extract_knowledge_touches(
        payload, provider="claude", repo_name="repo-a", cwd="/home/abhirup/code/repo-a"
    )
    assert len(rows) == 1
    assert rows[0].repo_name == "repo-b"
    assert rows[0].locator == "src/foo.py"
    assert rows[0].namespace == "repo-b"


def test_codex_allowlisted_cat_and_rg() -> None:
    from neura.telemetry.file_access import extract_knowledge_touches

    cat_payload = {
        "type": "response_item",
        "payload": {
            "type": "function_call",
            "name": "exec_command",
            "arguments": '{"cmd":"cat src/neura/config.py"}',
        },
    }
    rows = extract_knowledge_touches(cat_payload, provider="codex", repo_name="neura")
    assert len(rows) == 1
    assert rows[0].locator == "src/neura/config.py"
    assert rows[0].action == "read"
    assert rows[0].via == "codex.exec.cat"

    rg_payload = {
        "payload": {
            "type": "exec_command_begin",
            "command": ["rg", "speaker", "src/neura/telemetry"],
        }
    }
    rg_rows = extract_knowledge_touches(rg_payload, provider="codex", repo_name="neura")
    assert len(rg_rows) == 1
    assert rg_rows[0].locator == "src/neura/telemetry"
    assert rg_rows[0].action == "search"
    assert rg_rows[0].via == "codex.exec.rg"


def test_codex_apply_patch_still_emits_touch() -> None:
    from neura.telemetry.file_access import extract_knowledge_touches

    payload = {
        "type": "response_item",
        "payload": {
            "type": "function_call",
            "name": "apply_patch",
            "arguments": "*** Update File: src/neura/config.py\n@@\n-a\n+b\n",
        },
    }
    rows = extract_knowledge_touches(payload, provider="codex", repo_name="neura")
    assert [(r.locator, r.action, r.via) for r in rows] == [
        ("src/neura/config.py", "patch", "codex.apply_patch")
    ]


def test_codex_git_diff_dash_dash_and_add() -> None:
    from neura.telemetry.file_access import extract_knowledge_touches

    diff_payload = {
        "payload": {
            "type": "exec_command_begin",
            "command": ["git", "diff", "--", "src/neura/config.py"],
        }
    }
    diff_rows = extract_knowledge_touches(
        diff_payload, provider="codex", repo_name="neura"
    )
    assert [(r.locator, r.action, r.via) for r in diff_rows] == [
        ("src/neura/config.py", "read", "codex.exec.git")
    ]

    add_payload = {
        "payload": {
            "type": "function_call",
            "name": "exec_command",
            "arguments": '{"cmd":"git add src/neura/config.py"}',
        }
    }
    add_rows = extract_knowledge_touches(add_payload, provider="codex", repo_name="neura")
    assert [(r.locator, r.action) for r in add_rows] == [("src/neura/config.py", "edit")]


def test_memory_file_growth_is_memory_kind_not_repo_read() -> None:
    from neura.telemetry.file_access import extract_file_accesses, extract_knowledge_touches

    payload = {
        "kind": "memory_file",
        "path": "/home/a/.grok/memory/MEMORY.md",
        "rel": "MEMORY.md",
        "bytes": 240,
        "lines": 12,
        "sha256": "abc",
        "scope": "global",
        "store": "markdown",
    }
    rows = extract_knowledge_touches(payload, provider="grok", repo_name="neura")
    assert len(rows) == 1
    assert rows[0].kind == "memory"
    assert rows[0].namespace == "memory/grok"
    assert rows[0].locator == "MEMORY.md"
    assert rows[0].action == "write"
    assert rows[0].via == "grok.memory"
    assert rows[0].extras.get("bytes") == 240
    assert extract_file_accesses(payload, provider="grok") == []


def test_claude_read_of_auto_memory_is_memory_kind() -> None:
    from neura.telemetry.file_access import extract_file_accesses, extract_knowledge_touches

    payload = {
        "type": "assistant",
        "message": {
            "content": [
                {
                    "type": "tool_use",
                    "name": "Read",
                    "input": {
                        "file_path": (
                            "/home/abhirup/.claude/projects/"
                            "-home-abhirup-data-code-neura/memory/MEMORY.md"
                        )
                    },
                }
            ]
        },
    }
    rows = extract_knowledge_touches(payload, provider="claude", repo_name="neura")
    assert len(rows) == 1
    assert rows[0].kind == "memory"
    assert rows[0].action == "read"
    assert rows[0].locator.endswith("MEMORY.md")
    assert extract_file_accesses(payload, provider="claude") == []


def test_claude_nested_memory_is_inject_not_read() -> None:
    from neura.telemetry.file_access import extract_knowledge_touches

    payload = {
        "type": "attachment",
        "cwd": "/home/abhirup/data/code/platform/apps/api",
        "attachment": {
            "type": "nested_memory",
            "path": "/home/abhirup/data/code/platform/apps/api/CLAUDE.md",
        },
    }
    rows = extract_knowledge_touches(payload, provider="claude", repo_name="platform")
    assert len(rows) == 1
    assert rows[0].action == "inject"
    assert rows[0].via == "claude.nested_memory"
    assert rows[0].locator.endswith("CLAUDE.md")
    assert rows[0].extras.get("origin") == "injected_nested"


def test_grok_agents_md_files_are_inject_root() -> None:
    from neura.telemetry.file_access import extract_knowledge_touches

    root = "/home/abhirup/.t3/worktrees/neura/t3code-10246a35"
    payload = {
        "version": 1,
        "working_directory": root,
        "agents_md_files": [
            {
                "file_name": "CLAUDE.md",
                "file_path": f"{root}/CLAUDE.md",
                "content": "# Neura",
            },
            {
                "file_name": "AGENTS.md",
                "file_path": f"{root}/AGENTS.md",
                "content": "# Agents",
            },
        ],
        "git_root_dir": root + "/",
        "git_remotes": ["https://github.com/abhirupghosh/neura.git"],
    }
    rows = extract_knowledge_touches(payload, provider="grok")
    assert {r.locator for r in rows} == {"CLAUDE.md", "AGENTS.md"}
    assert all(r.action == "inject" for r in rows)
    assert all(r.extras.get("origin") == "injected_root" for r in rows)
    assert all(r.via == "grok.agents_md_files" for r in rows)


def test_codex_world_state_agents_md_is_inject() -> None:
    from neura.telemetry.file_access import extract_knowledge_touches

    payload = {
        "type": "world_state",
        "payload": {
            "state": {
                "agents_md": {
                    "directory": "/home/abhirup/.t3/worktrees/neura-website/t3code-bea0ef81",
                    "text": "# neura-website — agent instructions\n",
                }
            }
        },
    }
    rows = extract_knowledge_touches(payload, provider="codex", repo_name="neura-website")
    assert len(rows) == 1
    assert rows[0].action == "inject"
    assert rows[0].via == "codex.world_state.agents_md"
    assert rows[0].locator.endswith("CLAUDE.md")
    assert rows[0].extras.get("origin") == "injected_root"


def test_codex_sed_n_is_read_not_edit() -> None:
    from neura.telemetry.file_access import extract_knowledge_touches

    payload = {
        "type": "response_item",
        "payload": {
            "type": "custom_tool_call",
            "name": "exec",
            "input": (
                'const r = await tools.exec_command({"cmd":"sed -n \'1,260p\' app/CLAUDE.md",'
                '"workdir":"/repo"});'
            ),
        },
    }
    rows = extract_knowledge_touches(payload, provider="codex", repo_name="neura-website")
    assert len(rows) == 1
    assert rows[0].locator == "app/CLAUDE.md"
    assert rows[0].action == "read"
    assert rows[0].via == "codex.exec.sed"


def test_inject_does_not_appear_in_file_access_compat() -> None:
    from neura.telemetry.file_access import extract_file_accesses

    payload = {
        "type": "attachment",
        "attachment": {
            "type": "nested_memory",
            "path": "/home/abhirup/data/code/platform/CLAUDE.md",
        },
    }
    assert extract_file_accesses(payload, provider="claude", repo_name="platform") == []


def test_codex_rejects_pipes_eval_and_tool_result_sidecars() -> None:
    from neura.telemetry.file_access import extract_knowledge_touches

    piped = {
        "payload": {
            "type": "function_call",
            "name": "exec_command",
            "arguments": '{"cmd":"cat src/foo.py | rg speaker"}',
        }
    }
    assert extract_knowledge_touches(piped, provider="codex", repo_name="neura") == []

    evaled = {
        "payload": {
            "type": "exec_command_begin",
            "command": ["eval", "cat src/foo.py"],
        }
    }
    assert extract_knowledge_touches(evaled, provider="codex", repo_name="neura") == []

    sidecar = {
        "payload": {
            "type": "function_call",
            "name": "exec_command",
            "arguments": '{"cmd":"cat tool-results/abc.txt"}',
        }
    }
    assert extract_knowledge_touches(sidecar, provider="codex", repo_name="neura") == []


def test_ignores_home_dotfiles() -> None:
    payload = {
        "type": "event_msg",
        "payload": {
            "type": "patch_apply_end",
            "changes": {"/home/abhirup/.tmux.conf": {"type": "add"}},
        },
    }
    assert extract_file_accesses(payload, provider="codex", repo_name="neura") == []


def test_grok_write_and_search_replace_are_file_touches() -> None:
    from neura.telemetry.file_access import extract_knowledge_touches

    payload = {
        "tool_calls": [
            {
                "name": "read_file",
                "arguments": json.dumps(
                    {"target_file": "/home/abhirup/neura/src/neura/config.py"}
                ),
            },
            {
                "name": "search_replace",
                "arguments": json.dumps(
                    {"file_path": "/home/abhirup/neura/src/neura/config.py"}
                ),
            },
            {
                "name": "write",
                "arguments": json.dumps({"file_path": "/home/abhirup/neura/docs/new.md"}),
            },
        ]
    }
    rows = extract_knowledge_touches(payload, provider="grok", repo_name="neura")
    kinds = {(r.locator, r.action) for r in rows}
    assert ("src/neura/config.py", "read") in kinds
    assert ("src/neura/config.py", "edit") in kinds
    assert ("docs/new.md", "write") in kinds


def test_space_rows_from_event_payloads_rebuilds_city_input() -> None:
    from datetime import UTC, datetime

    from neura.telemetry.file_access import space_rows_from_event_payloads

    t0 = datetime(2026, 5, 29, 10, 0, tzinfo=UTC)
    payload = {
        "type": "assistant",
        "cwd": "/home/abhirup/data/code/neura",
        "message": {
            "content": [
                {
                    "type": "tool_use",
                    "name": "Read",
                    "input": {
                        "file_path": ("/home/abhirup/data/code/neura/src/neura/config.py")
                    },
                },
                {
                    "type": "tool_use",
                    "name": "Edit",
                    "input": {
                        "file_path": ("/home/abhirup/data/code/neura/src/neura/config.py"),
                        "old_string": "a",
                        "new_string": "b",
                    },
                },
            ]
        },
    }
    rows = space_rows_from_event_payloads(
        [
            {
                "payload": payload,
                "occurred_at": t0,
                "session_id": "s1",
                "provider": "claude",
                "repo_name": "neura",
                "cwd": "/home/abhirup/data/code/neura",
            }
        ]
    )
    kinds = {(r["locator"], r["action"], r["kind"]) for r in rows}
    assert ("src/neura/config.py", "read", "file") in kinds
    assert ("src/neura/config.py", "edit", "file") in kinds
    assert all(r["session_id"] == "s1" for r in rows)


def test_space_rows_from_event_payloads_keeps_memory_kind() -> None:
    from datetime import UTC, datetime

    from neura.telemetry.file_access import space_rows_from_event_payloads

    t0 = datetime(2026, 5, 29, 10, 0, tzinfo=UTC)
    payload = {
        "type": "assistant",
        "cwd": "/home/abhirup/data/code/neura",
        "message": {
            "content": [
                {
                    "type": "tool_use",
                    "name": "Read",
                    "input": {
                        "file_path": (
                            "/home/abhirup/.claude/projects/"
                            "-home-abhirup-data-code-neura/memory/MEMORY.md"
                        )
                    },
                }
            ]
        },
    }
    rows = space_rows_from_event_payloads(
        [
            {
                "payload": payload,
                "occurred_at": t0,
                "session_id": "s1",
                "provider": "claude",
                "repo_name": "neura",
            }
        ]
    )
    assert len(rows) == 1
    assert rows[0]["kind"] == "memory"
    assert rows[0]["action"] == "read"
    assert rows[0]["locator"].endswith("MEMORY.md")
