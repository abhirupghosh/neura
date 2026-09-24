"""Unit tests for chat-network identity / speaker / git / issue extraction."""

from __future__ import annotations

import pytest

from neura.telemetry.chat_network import (
    atomic_id_from_payload,
    classify_speaker,
    edges_from_payload,
    extract_cwd_git,
    family_id_from_payload,
    github_issue_from_text,
    parent_id_from_payload,
    parse_github_repo_slug,
    parse_github_repo_url,
    session_identity_from_payloads,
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


def test_claude_human_user_type_external() -> None:
    payload = {
        "userType": "external",
        "message": {"role": "user", "content": [{"type": "text", "text": "fix the ingest path"}]},
    }
    assert classify_speaker(payload) == "human"


def test_injected_prefixes_are_not_human() -> None:
    for prefix in ("<system-reminder>", "<INSTRUCTIONS>", "# AGENTS.md"):
        assert classify_speaker({"message": f"{prefix} do not leak"}) == "injected"


def test_parent_agent_spawn_prompt() -> None:
    payload = {
        "message": "You are a pre-PR reviewer. parent is orchestrator.",
    }
    assert classify_speaker(payload, kind="spawned_subagent") == "parent_agent"


def test_empty_user_type_is_unknown_not_human() -> None:
    grok = {"content": [{"type": "text", "text": "enable video uploads"}]}
    assert classify_speaker(grok) == "unknown"
    codex = {
        "payload": {"type": "user_message", "message": "look at src/neura/config.py"},
        "userType": "",
    }
    assert classify_speaker(codex) == "unknown"
    ident = session_identity_from_payloads([grok], atomic_id="g1")
    assert ident["first_speaker"] is None
    assert ident["first_prompt_preview"]


def test_claude_meta_parent_and_kind() -> None:
    payload = {
        "agentType": "general-purpose",
        "parentAgentId": "agreptile-frontend-4d7c96f477995abb",
        "spawnDepth": 1,
        "description": "Pre-PR review",
        "toolUseId": "toolu_01HpHSFobxtUNKLbU7VRW6kw",
    }
    assert session_kind_from_payload(payload) == "spawned_subagent"
    parent, via = parent_id_from_payload(payload, "a150b0229666c760a")
    assert parent == "agreptile-frontend-4d7c96f477995abb"
    assert via == "claude.meta.parentAgentId"


def test_claude_workflow_run_kind() -> None:
    payload = {
        "runId": "wf_83151ccc-357",
        "workflowName": "p3-drmg-continuation",
        "status": "completed",
        "workflowProgress": [{"type": "workflow_phase", "index": 1, "title": "Spike"}],
    }
    assert session_kind_from_payload(payload) == "workflow_run"
    assert atomic_id_from_payload(payload) == "wf_83151ccc-357"


def test_grok_summary_git_and_subagent_kind() -> None:
    payload = {
        "info": {"id": "019ff9d1-54c6-7010-9bf3-c0fb66a8d69b", "cwd": "/repo"},
        "session_kind": "subagent",
        "git_remotes": ["https://github.com/abhirupghosh/neura.git"],
        "git_root_dir": "/home/abhirup/.t3/worktrees/neura/t3code-10246a35/",
        "head_branch": "t3code/10246a35",
        "agent_name": "general-purpose",
    }
    assert session_kind_from_payload(payload) == "spawned_subagent"
    git = extract_cwd_git(payload)
    assert git["repo_owner"] == "abhirupghosh"
    assert git["repo_name"] == "neura"
    assert git["repo_source"] == "git_remote"
    assert git["branch"] == "t3code/10246a35"


def test_grok_child_meta_edge() -> None:
    payload = {
        "parent_session_id": "019ff7c0-96be-71a1-bb28-25805976afc0",
        "child_session_id": "019ff9d1-54c6-7010-9bf3-c0fb66a8d69b",
        "subagent_type": "general-purpose",
        "description": "review-2",
    }
    edges = edges_from_payload(
        payload, atomic_id="019ff9d1-54c6-7010-9bf3-c0fb66a8d69b", tool="grok"
    )
    assert edges[0]["src_external_id"] == "019ff7c0-96be-71a1-bb28-25805976afc0"
    assert edges[0]["rel"] == "spawned_subagent"


def test_claude_sidechain_edge() -> None:
    payload = {
        "type": "user",
        "isSidechain": True,
        "agentId": "explore-1",
        "sessionId": "main-uuid",
        "message": {"role": "user", "content": [{"type": "text", "text": "map the repo"}]},
    }
    # Per-line isSidechain is an edge, not a session-kind poison pill.
    assert session_kind_from_payload(payload) == "human_root"
    edges = edges_from_payload(payload, atomic_id="explore-1", tool="claude")
    assert edges[0]["src_external_id"] == "main-uuid"
    assert edges[0]["rel"] == "sidechain"


def test_identity_batch_prefers_sidecar_kind_over_first_user_line() -> None:
    user = {"type": "user", "content": [{"type": "text", "text": "map the repo"}]}
    meta = {
        "parent_session_id": "parent-uuid",
        "child_session_id": "child-uuid",
        "subagent_type": "explore",
    }
    ident = session_identity_from_payloads([user, meta], atomic_id="child-uuid")
    assert ident["kind"] == "spawned_subagent"
    assert ident["parent_external_id"] == "parent-uuid"


def test_parent_batch_is_not_rekinded_by_sidechain_line() -> None:
    parent_user = {
        "type": "user",
        "sessionId": "main-uuid",
        "message": {"role": "user", "content": [{"type": "text", "text": "do the work"}]},
    }
    leaked = {
        "type": "assistant",
        "isSidechain": True,
        "agentId": "explore-1",
        "sessionId": "main-uuid",
        "message": {"role": "assistant", "content": "ok"},
    }
    ident = session_identity_from_payloads([leaked, parent_user], atomic_id="main-uuid")
    assert ident["kind"] == "human_root"


def test_mcp_repo_without_scheme() -> None:
    # The MCP ``repo`` field is a bare slug; it has its own parser.
    assert parse_github_repo_slug("abhirupghosh/neura") == (
        "abhirupghosh",
        "neura",
    )
    assert extract_cwd_git({"repo": "abhirupghosh/neura"})["repo_source"] == "mcp"


class TestRelativeRemotesRejected:
    """A relative git remote is a filesystem path with no host. By shape it
    looks like ``owner/repo``, so before the split it minted
    ``repo_source='git_remote'`` (rank 3) with owner ``..`` or ``repos``."""

    @pytest.mark.parametrize(
        "remote",
        ["../neura-frontend", "../neura-frontend.git", "repos/project.git", "./repo", "a/b"],
    )
    def test_url_parser_rejects_hostless_remote(self, remote: str) -> None:
        assert parse_github_repo_url(remote) == (None, None)

    @pytest.mark.parametrize("slug", ["../neura-frontend", "./repo", "a/b/c", "/abs/path", ""])
    def test_slug_parser_rejects_path_segments(self, slug: str) -> None:
        assert parse_github_repo_slug(slug) == (None, None)

    def test_relative_remote_does_not_claim_git_remote(self) -> None:
        git = extract_cwd_git(
            {"cwd": "/home/dev/code/neura", "git_remotes": ["../neura-frontend"]}
        )
        assert git["repo_owner"] is None
        assert git["repo_source"] != "git_remote"


class TestParseGithubRepoUrlHostCheck:
    """The parser stamps ``repo_source='git_remote'``, which out-ranks the cwd
    heuristic — so a wrong answer here silently overwrites a correct repo."""

    @pytest.mark.parametrize(
        "url",
        [
            "https://github.com/abhirupghosh/neura.git",
            "https://github.com/abhirupghosh/neura",
            "http://github.com/abhirupghosh/neura",
            "https://www.github.com/abhirupghosh/neura",
            "github.com/abhirupghosh/neura",
            "git@github.com:abhirupghosh/neura.git",
            "ssh://git@github.com/abhirupghosh/neura.git",
        ],
    )
    def test_github_shapes_accepted(self, url: str) -> None:
        assert parse_github_repo_url(url) == ("abhirupghosh", "neura")

    @pytest.mark.parametrize(
        "url",
        [
            # The bug: a bare filesystem path used as a git remote came back
            # as ("home", "dev") and clobbered the cwd-derived repo.
            "/home/dev/code/neura-frontend",
            "/Users/dev/code/neura-frontend",
            "file:///home/dev/code/neura-frontend",
            "/srv/git/bare-repo.git",
        ],
    )
    def test_filesystem_paths_rejected(self, url: str) -> None:
        assert parse_github_repo_url(url) == (None, None)

    @pytest.mark.parametrize(
        "url",
        [
            "https://gitlab.com/group/project.git",
            "git@gitlab.com:group/project.git",
            "https://bitbucket.org/team/repo",
            "git@git.internal.abhirupghosh.com:ops/infra.git",
            "https://github.example.com/a/b",
        ],
    )
    def test_non_github_hosts_rejected(self, url: str) -> None:
        assert parse_github_repo_url(url) == (None, None)


def test_rejected_remote_does_not_claim_git_remote_source() -> None:
    # A remote we cannot attribute must leave ``repo_source`` unset, or the
    # rank would pin the session to a NULL repo against every later batch.
    git = extract_cwd_git(
        {
            "cwd": "/home/dev/code/neura-frontend",
            "git_remotes": ["/home/dev/code/neura-frontend"],
        }
    )
    assert git["repo_owner"] is None
    assert git["repo_name"] is None
    assert git["repo_source"] is None
