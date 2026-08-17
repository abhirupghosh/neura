"""Unit tests for chat-network identity / speaker / git / issue extraction."""

from __future__ import annotations

from neura.telemetry.chat_network import (
    atomic_id_from_payload,
    classify_speaker,
    edges_from_payload,
    extract_cwd_git,
    family_id_from_payload,
    github_issue_from_text,
    parent_id_from_payload,
    parse_github_repo_url,
    session_kind_from_payload,
)


def test_codex_atomic_id_prefers_payload_id_not_family_session_id() -> None:
    payload = {
        "type": "session_meta",
        "payload": {
            "id": "child-uuid",
            "session_id": "parent-family",
            "thread_source": "subagent",
            "parent_thread_id": "parent-family",
        },
    }
    assert atomic_id_from_payload(payload) == "child-uuid"
    assert family_id_from_payload(payload, "child-uuid") == "parent-family"
    parent, via = parent_id_from_payload(payload, "child-uuid")
    assert parent == "parent-family"
    assert via == "session_meta.parent_thread_id"
    assert session_kind_from_payload(payload) == "spawned_subagent"


def test_codex_parent_falls_back_to_source_thread_tag() -> None:
    payload = {
        "type": "event_msg",
        "payload": {
            "type": "user_message",
            "message": (
                "<codex_delegation><source_thread_id>019ff7b8-aaaa</source_thread_id>"
                "<input>Investigate #721</input></codex_delegation>"
            ),
        },
    }
    parent, via = parent_id_from_payload(payload, "child")
    assert parent == "019ff7b8-aaaa"
    assert via == "source_thread_id"
    assert classify_speaker(payload, kind="spawned_subagent") == "parent_agent"


def test_codex_git_url_and_issue() -> None:
    payload = {
        "type": "session_meta",
        "payload": {
            "id": "abc",
            "cwd": "/home/abhirup/neura",
            "git": {
                "repository_url": "https://github.com/abhirupghosh/neura.git",
                "branch": "feat/foo",
            },
        },
    }
    meta = extract_cwd_git(payload)
    assert meta["repo_owner"] == "abhirupghosh"
    assert meta["repo_name"] == "neura"
    assert meta["branch"] == "feat/foo"
    assert parse_github_repo_url("git@github.com:abhirupghosh/code-telemetry.git") == (
        "abhirupghosh",
        "code-telemetry",
    )
    assert (
        github_issue_from_text(
            "see abhirupghosh/document-intelligence#365",
        )
        == "abhirupghosh/document-intelligence#365"
    )
    assert (
        github_issue_from_text(
            "fix #12",
            repo_owner="abhirupghosh",
            repo_name="neura",
        )
        == "abhirupghosh/neura#12"
    )


def test_speaker_skips_inject_and_teammate() -> None:
    inject = {"message": "# AGENTS.md instructions for /tmp"}
    assert classify_speaker(inject) == "injected"
    teammate = {"message": '<teammate-message teammate_id="x">hi</teammate-message>'}
    assert classify_speaker(teammate) == "teammate"
    human = {
        "userType": "external",
        "message": {"role": "user", "content": [{"type": "text", "text": "pull main"}]},
    }
    assert classify_speaker(human) == "human"


def test_claude_sidechain_edge() -> None:
    payload = {
        "type": "user",
        "isSidechain": True,
        "agentId": "explore-1",
        "sessionId": "main-uuid",
        "message": {"role": "user", "content": [{"type": "text", "text": "map the repo"}]},
    }
    assert session_kind_from_payload(payload) == "spawned_subagent"
    edges = edges_from_payload(payload, atomic_id="explore-1", tool="claude")
    assert edges[0]["src_external_id"] == "main-uuid"
    assert edges[0]["rel"] == "sidechain"
