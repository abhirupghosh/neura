"""File-access extractors against redacted Claude / Codex / Grok samples."""

from __future__ import annotations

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


def test_ignores_home_dotfiles() -> None:
    payload = {
        "type": "event_msg",
        "payload": {
            "type": "patch_apply_end",
            "changes": {"/home/abhirup/.tmux.conf": {"type": "add"}},
        },
    }
    assert extract_file_accesses(payload, provider="codex", repo_name="neura") == []
