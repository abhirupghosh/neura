from __future__ import annotations

from neura.telemetry.memory_files import (
    claude_project_key,
    grok_workspace_matches,
    is_harness_memory_path,
    merge_memory_rows,
    project_key_matches,
)


def test_claude_project_key_encodes_slashes() -> None:
    assert (
        claude_project_key("/home/abhirup/data/code/neura")
        == "-home-abhirup-data-code-neura"
    )
    assert project_key_matches(
        "-home-abhirup-data-code-neura-frontend",
        "-home-abhirup-data-code-neura",
    )


def test_grok_workspace_matches_slug_hash() -> None:
    assert grok_workspace_matches("neura", "neura-abcd1234")
    assert not grok_workspace_matches("neura", "neura-website-abcd1234")


def test_is_harness_memory_path() -> None:
    assert is_harness_memory_path(
        "/home/a/.claude/projects/-home-a-data-code-neura/memory/MEMORY.md"
    )
    assert not is_harness_memory_path("/home/a/data/code/neura/CLAUDE.md")


def test_merge_prefers_session_read_and_keeps_index_first() -> None:
    rows = merge_memory_rows(
        session_id="chat-1",
        rows=[
            {
                "locator": "proj/topic.md",
                "role": "topic",
                "session_id": "memory:proj",
                "occurred_at": 1,
                "content": "store",
            },
            {
                "locator": "proj/topic.md",
                "role": "topic",
                "session_id": "chat-1",
                "action": "read",
                "occurred_at": 2,
            },
            {
                "locator": "proj/MEMORY.md",
                "role": "index",
                "session_id": "memory:proj",
                "occurred_at": 1,
                "content": "# index",
            },
        ],
    )
    assert [r["locator"] for r in rows] == ["proj/MEMORY.md", "proj/topic.md"]
    assert rows[0]["on_path"] == "loaded"
    assert rows[1]["on_path"] == "read"
    assert rows[1]["content"] == "store"
