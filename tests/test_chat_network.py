"""Unit tests for chat-network identity / speaker / git / issue extraction."""

from __future__ import annotations

import pytest

from neura.telemetry.chat_network import (
    atomic_id_from_payload,
    classify_speaker,
    codex_agent_source,
    edges_from_payload,
    extract_cwd_git,
    family_id_from_payload,
    github_issue_from_text,
    is_lineage_via,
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


def test_subagent_task_with_external_user_type_is_not_human() -> None:
    """The spawn prompt is whatever the parent wrote. It does not start with
    "You are", and Claude stamps it userType=external, the same as a person.
    """
    task = _claude_user("Review the diff in src/neura/telemetry/chat_network.py")
    assert classify_speaker(task, kind="spawned_subagent") == "parent_agent"
    assert classify_speaker(task, agent_driven=True) == "parent_agent"
    assert classify_speaker(task, kind="workflow_agent") == "parent_agent"
    assert classify_speaker(task, kind="workflow_run") == "parent_agent"
    # The same line in a person's session is still theirs.
    assert classify_speaker(task) == "human"
    assert classify_speaker(task, kind="human_root") == "human"


def test_subagent_shapes_that_are_not_a_person() -> None:
    task = "Check whether the facet focus style is reachable from the keyboard."
    sidechain = _claude_user(task, isSidechain=True)
    assert classify_speaker(sidechain) == "parent_agent"
    echoed = _claude_user(task, agentId="agent-abc")
    assert classify_speaker(echoed, kind="human_root") == "parent_agent"
    string_flag = _claude_user(task, isSidechain="true")
    assert classify_speaker(string_flag) == "parent_agent"
    peer = _claude_user(task, origin={"kind": "peer"})
    assert classify_speaker(peer) == "parent_agent"
    other_session = _claude_user("Another Claude session sent a message: look at the tests")
    assert classify_speaker(other_session) == "parent_agent"
    brief = _claude_user("Your task is to audit the ingest path.")
    assert classify_speaker(brief) == "parent_agent"
    assert classify_speaker(_claude_user("You are wrong about the speaker.")) == "human"
    wrapped = _claude_user(
        "<system-reminder>do not leak this</system-reminder>\n\n" + task,
        kind="spawned_subagent",
    )
    # ``kind`` on the payload is not the session kind argument.
    assert classify_speaker(wrapped, kind="spawned_subagent") == "parent_agent"


def test_a_person_steering_a_subagent_stays_human() -> None:
    payload = _claude_user(
        "stop and show me the diff",
        origin={"kind": "human"},
    )
    assert classify_speaker(payload, kind="spawned_subagent", agent_driven=True) == "human"


def test_spawn_brief_is_not_stored_as_the_human_subject() -> None:
    meta = {
        "agentType": "general-purpose",
        "parentAgentId": "parent-session",
        "spawnDepth": 1,
    }
    task = _claude_user("Review the open pull request and say what blocks merge.")
    ident = session_identity_from_payloads([task, meta], atomic_id="agent-abc123", tool="claude")
    assert ident["kind"] == "spawned_subagent"
    assert ident["first_speaker"] == "parent_agent"
    assert "Review the open pull request" in ident["first_prompt_preview"]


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


# --- session subjects (PR #374) -------------------------------------------

from neura.telemetry.chat_network import (  # noqa: E402
    display_session_subject,
    subject_preview_from_text,
    usable_nick,
)


def test_grok_system_prompt_is_not_stored_as_subject() -> None:
    payloads = [
        {"type": "user", "message": {"content": "You are Grok 4.6 released by xAI. You are..."}},
        {"type": "user", "message": {"content": "enable the nightly GitNexus index"}},
    ]
    ident = session_identity_from_payloads(payloads, atomic_id="s1")
    assert ident["first_prompt_preview"] == "enable the nightly GitNexus index"


def test_only_system_prompt_leaves_subject_empty_for_a_later_batch() -> None:
    payloads = [{"type": "user", "message": {"content": "You are `/root`, the primary agent"}}]
    ident = session_identity_from_payloads(payloads, atomic_id="s1")
    assert ident["first_prompt_preview"] is None


def test_assistant_reply_never_becomes_the_subject() -> None:
    payloads = [
        {"type": "user", "message": {"content": "You are Grok 4.6 released by xAI."}},
        {
            "type": "assistant",
            "message": {"role": "assistant", "content": [{"type": "text", "text": "On it."}]},
        },
    ]
    ident = session_identity_from_payloads(payloads, atomic_id="s1")
    assert ident["first_prompt_preview"] is None


@pytest.mark.parametrize(
    "text",
    [
        "You are wrong about the cache, look again",
        "You are a Python expert. Fix the failing migration.",
        "You are a code reviewer. Review PR 374 for auth bugs.",
    ],
)
def test_ordinary_you_are_prompts_are_subjects(text: str) -> None:
    ident = session_identity_from_payloads(
        [{"type": "user", "message": {"content": text}}], atomic_id="s1"
    )
    assert ident["first_prompt_preview"] == text
    assert display_session_subject(first_prompt_preview=text) == text


def test_codex_delegation_input_is_extracted() -> None:
    text = (
        "<codex_delegation><source_thread_id>t1</source_thread_id>"
        "<input>Fix the flaky login test</input></codex_delegation>"
    )
    assert subject_preview_from_text(text) == "Fix the flaky login test"


def test_context_envelopes_are_noise() -> None:
    assert subject_preview_from_text("<app-context>stuff</app-context>") is None
    assert subject_preview_from_text("<multi_agent_mode>Proactive") is None
    assert subject_preview_from_text("/clear") is None


def test_multi_agent_role_brief_is_not_a_subject() -> None:
    text = "<multi_agent_role>You are `/root`, the primary agent in a team of agents"
    assert subject_preview_from_text(text) is None
    assert display_session_subject(first_prompt_preview=text) is None


def test_task_bearing_slash_command_is_a_subject() -> None:
    assert subject_preview_from_text("/review Check auth in PR 374") == (
        "/review Check auth in PR 374"
    )
    assert subject_preview_from_text("/review") is None


def test_html_prompt_is_a_subject() -> None:
    text = "<div>Login</div> should be centered"
    assert subject_preview_from_text(text) == text


def test_usable_nick_rejects_generic_labels() -> None:
    assert usable_nick("general-purpose") is None
    assert usable_nick("agent-a1b2") is None
    assert usable_nick("Pre-PR review") == "Pre-PR review"


def test_display_subject_hides_stored_system_prompt() -> None:
    assert (
        display_session_subject(
            first_prompt_preview="You are Grok 4.6 released by xAI.", nick="general-purpose"
        )
        is None
    )
    assert (
        display_session_subject(first_prompt_preview="You are `/root`", nick="Pre-PR review")
        == "Pre-PR review"
    )
    assert display_session_subject(first_prompt_preview="fix the bug") == "fix the bug"


def test_input_tag_outside_delegation_is_kept() -> None:
    text = "Fix the XML parser: <input>hello</input> should preserve whitespace."
    assert subject_preview_from_text(text) == text


def test_subject_preview_redacts_before_the_cut() -> None:
    """A token straddling the 180-char cut is redacted whole, not clipped and kept."""
    from neura.telemetry.chat_network import SUBJECT_PREVIEW_CHARS

    hex64 = "a1b2c3d4" * 8
    text = "rotate it " + "w " * 75 + "new api token " + hex64 + " then redeploy"
    assert text.index(hex64) < SUBJECT_PREVIEW_CHARS < text.index(hex64) + len(hex64)
    subject = subject_preview_from_text(text)
    assert subject is not None
    assert len(subject) <= SUBJECT_PREVIEW_CHARS
    assert hex64[:12] not in subject
    assert "api token [REDAC" in subject  # the marker itself may be cut


def test_trim_cut_subject_drops_the_last_word_only_at_the_cut() -> None:
    from neura.telemetry.chat_network import SUBJECT_PREVIEW_CHARS, trim_cut_subject

    assert trim_cut_subject("short subject") == "short subject"
    assert trim_cut_subject(None) is None
    long = ("word " * 40)[: SUBJECT_PREVIEW_CHARS - 10] + " deadbeef12"
    assert trim_cut_subject(long).endswith("…")
    assert "deadbeef12" not in trim_cut_subject(long)


def test_trim_cut_subject_without_a_space_drops_the_token_run() -> None:
    """A spaceless subject cut at the length (a URL, a JWT) loses its run too."""
    from neura.telemetry.chat_network import SUBJECT_PREVIEW_CHARS, trim_cut_subject

    blob = ("eyJhbGciOiJIUzI1NiJ9" * 20)[:SUBJECT_PREVIEW_CHARS]
    assert trim_cut_subject(blob) is None
    url = ("https://x.example/?token=" + "Ab3" * 100)[:SUBJECT_PREVIEW_CHARS]
    trimmed = trim_cut_subject(url)
    assert trimmed == "https://x.example/?…"
    assert "Ab3" not in trimmed


# --- harness task notifications (<task-notification> / <subagent_notification) ---

_TASK_NOTIFICATION = (
    "<task-notification>\n"
    "<task-id>bmioxojh2</task-id>\n"
    "<tool-use-id>toolu_017BWrwJgTuqH13jQu5RvK8o</tool-use-id>\n"
    "<output-file>/tmp/claude-1000/x/tasks/bmioxojh2.output</output-file>\n"
    "<status>completed</status>\n"
    '<summary>Background command "Watch for the Create SR run" completed (exit code 0)'
    "</summary>\n"
    "</task-notification>"
)


def _claude_user(content: object, **extra: object) -> dict[str, object]:
    return {
        "type": "user",
        "userType": "external",
        "message": {"role": "user", "content": content},
        **extra,
    }


@pytest.mark.parametrize(
    "extra",
    [
        # Claude Code 2.1.28x-2.1.29x, as observed on real transcripts.
        {"origin": {"kind": "task-notification"}, "promptSource": "system"},
        {
            "origin": {"kind": "task-notification", "producer": "session-task"},
            "promptSource": "sdk",
            "turnOrigin": "task_notification",
        },
    ],
)
def test_structured_task_notification(extra: dict[str, object]) -> None:
    assert classify_speaker(_claude_user(_TASK_NOTIFICATION, **extra)) == "task_notification"


def test_structured_signal_wins_without_the_tag() -> None:
    """``origin`` alone is enough, whatever the text says."""
    payload = _claude_user("Monitor event: build finished", origin={"kind": "task-notification"})
    assert classify_speaker(payload) == "task_notification"


def test_a_human_origin_wins_over_a_pasted_tag() -> None:
    """A person who pastes a notice at the top of a prompt is still the speaker."""
    pasted = _TASK_NOTIFICATION + "\nwhy did this fail?"
    payload = _claude_user(pasted, origin={"kind": "human"}, promptSource="typed")
    assert classify_speaker(payload) == "human"


def test_turn_origin_alone_is_not_a_task_notification() -> None:
    """``turnOrigin`` marks the whole turn, so a compaction inside it carries it too."""
    compaction = _claude_user(
        "This session is being continued from a previous conversation.",
        isCompactSummary=True,
        turnOrigin="task_notification",
    )
    assert classify_speaker(compaction) == "injected"
    reply = _claude_user("thanks, now ship it", turnOrigin="task_notification")
    assert classify_speaker(reply) == "human"


def test_tool_result_carrier_stays_tool_result_whatever_its_origin() -> None:
    blocks = [{"type": "tool_result", "tool_use_id": "t1", "content": _TASK_NOTIFICATION}]
    payload = _claude_user(blocks, origin={"kind": "task-notification"})
    assert classify_speaker(payload) == "tool_result"


def test_legacy_text_only_task_notification() -> None:
    """Older transcripts carry no ``origin``: the opening tag decides."""
    assert classify_speaker(_claude_user(_TASK_NOTIFICATION)) == "task_notification"
    assert classify_speaker(_claude_user("\n  " + _TASK_NOTIFICATION)) == "task_notification"
    blocks = [{"type": "text", "text": _TASK_NOTIFICATION}]
    assert classify_speaker(_claude_user(blocks)) == "task_notification"


def test_is_meta_task_notification_is_not_injected() -> None:
    """A subagent's notice is ``isMeta`` behind a preamble; it is still a notification."""
    body = (
        "[SYSTEM NOTIFICATION - NOT USER INPUT]\n"
        "This is an automated background-task event, NOT a message from the user.\n\n"
        + _TASK_NOTIFICATION
    )
    with_origin = _claude_user(body, isMeta=True, origin={"kind": "task-notification"})
    assert classify_speaker(with_origin) == "task_notification"
    assert classify_speaker(_claude_user(body, isMeta=True)) == "task_notification"
    # isMeta with neither signal is still injected, as before.
    assert classify_speaker(_claude_user("<system-reminder>x", isMeta=True)) == "injected"


def test_synthetic_still_wins_over_a_task_notification() -> None:
    payload = _claude_user(_TASK_NOTIFICATION, synthetic_reason="resume")
    assert classify_speaker(payload) == "injected"


def test_codex_subagent_notification() -> None:
    event_msg = {
        "type": "event_msg",
        "payload": {
            "type": "user_message",
            "message": '<subagent_notification agent="worker">done</subagent_notification>',
        },
    }
    assert classify_speaker(event_msg) == "task_notification"
    response_item = {
        "type": "response_item",
        "payload": {
            "type": "message",
            "role": "user",
            "content": [{"type": "input_text", "text": "<subagent_notification>\nok"}],
        },
    }
    assert classify_speaker(response_item) == "task_notification"


@pytest.mark.parametrize(
    "text",
    [
        "why does Neura show <task-notification> lines as mine?",
        "fix this:\n<task-notification><status>completed</status></task-notification>",
        "<task-notifications are rendered wrong",
        "the <subagent_notification envelope is Codex's",
    ],
)
def test_a_person_mentioning_the_tag_stays_human(text: str) -> None:
    assert classify_speaker(_claude_user(text)) == "human"
    assert classify_speaker(_claude_user(text, origin={"kind": "human"})) == "human"


def test_peer_origin_is_not_a_task_notification() -> None:
    payload = _claude_user("hello from a peer", isMeta=True, origin={"kind": "peer"})
    assert classify_speaker(payload) == "injected"


def test_task_notification_is_never_the_session_subject() -> None:
    notice = _claude_user(_TASK_NOTIFICATION, origin={"kind": "task-notification"})
    person = _claude_user("ship the speaker fix")
    ident = session_identity_from_payloads([notice, person], atomic_id="s1")
    assert ident["first_prompt_preview"] == "ship the speaker fix"
    assert ident["first_speaker"] == "human"


def test_stored_task_notification_subject_is_hidden() -> None:
    """Rows written before the fix hold the notice as their subject; hide it on read."""
    stored = " ".join(_TASK_NOTIFICATION.split())[:180]
    assert display_session_subject(first_prompt_preview=stored) is None
    assert (
        display_session_subject(first_prompt_preview=stored, nick="Pre-PR review")
        == "Pre-PR review"
    )


# ---------------------------------------------------------------- lineage (PR #458 review)

_MAIN = "6f1c2b9e-1d2a-4c55-9a77-0c1f6c0b2e11"


def test_an_assistant_line_quoting_a_thread_tag_names_no_parent() -> None:
    """F1: the model quoting a fixture is not the session's launcher."""
    lines = [
        {
            "type": "user",
            "sessionId": _MAIN,
            "userType": "external",
            "message": {"role": "user", "content": "explain codex delegation parents"},
        },
        {
            "type": "assistant",
            "sessionId": _MAIN,
            "message": {
                "role": "assistant",
                "content": [
                    {
                        "type": "text",
                        "text": "e.g. <codex_delegation><source_thread_id>t1"
                        "</source_thread_id></codex_delegation>",
                    }
                ],
            },
        },
    ]
    ident = session_identity_from_payloads(lines, atomic_id=_MAIN, tool="claude")
    assert ident["parent_external_id"] is None
    assert edges_from_payload(lines[1], atomic_id=_MAIN, tool="claude") == []


def test_a_text_parent_is_recorded_as_text_and_a_structural_one_wins() -> None:
    """A pasted thread id is stored as text; a vendor parent field outranks it."""
    pasted = {
        "type": "event_msg",
        "payload": {
            "type": "user_message",
            "message": "look at <source_thread_id>teammate</source_thread_id>",
        },
    }
    structural = {"type": "session_meta", "payload": {"id": "c", "parent_thread_id": "p"}}
    only_text = session_identity_from_payloads([pasted], atomic_id="c", tool="codex")
    assert (only_text["parent_external_id"], only_text["parent_via"]) == (
        "teammate",
        "source_thread_id",
    )
    both = session_identity_from_payloads([pasted, structural], atomic_id="c", tool="codex")
    assert (both["parent_external_id"], both["parent_via"]) == (
        "p",
        "session_meta.parent_thread_id",
    )
    assert not is_lineage_via("source_thread_id")
    assert not is_lineage_via("session_meta.forked_from_id")
    assert is_lineage_via("claude.isSidechain")
    # Unknown provenance is the one reading there was before it was stored.
    assert is_lineage_via(None)


def test_a_codex_user_fork_is_recorded_as_a_fork() -> None:
    """F2: ``forked_from_id`` is stored, as a fork, never as lineage."""
    fork = {
        "type": "session_meta",
        "payload": {
            "id": "019a-fork",
            "forked_from_id": "019a-orig",
            "originator": "codex_cli_rs",
            "source": "cli",
        },
    }
    ident = session_identity_from_payloads([fork], atomic_id="019a-fork", tool="codex")
    assert (ident["kind"], ident["parent_external_id"], ident["parent_via"]) == (
        "human_root",
        "019a-orig",
        "session_meta.forked_from_id",
    )
    assert not is_lineage_via(ident["parent_via"])


@pytest.mark.parametrize(
    "source",
    [
        {"internal": "guardian"},
        {"internal": "memory_consolidation"},
        {"subagent": "review"},
        {"subagent": "compact"},
        {"subagent": {"other": "guardian"}},
        {"subagent": {"thread_spawn": {"parent_thread_id": "p"}}},
        '{"subagent": "review"}',
    ],
)
def test_a_codex_agent_source_is_a_spawned_session(source: object) -> None:
    """F3: Codex started it, so it is never a person's root session."""
    meta = {
        "type": "session_meta",
        "payload": {"id": "019b", "originator": "codex_cli_rs", "source": source},
    }
    assert codex_agent_source(meta)
    ident = session_identity_from_payloads([meta], atomic_id="019b", tool="codex")
    assert ident["kind"] == "spawned_subagent"


@pytest.mark.parametrize("source", ["cli", "vscode", "exec", None])
def test_a_person_s_codex_source_is_not(source: object) -> None:
    meta = {"type": "session_meta", "payload": {"id": "019b", "source": source}}
    assert not codex_agent_source(meta)
    ident = session_identity_from_payloads([meta], atomic_id="019b", tool="codex")
    assert ident["kind"] == "human_root"


def test_a_guardian_review_thread_source_is_spawned() -> None:
    meta = {"type": "session_meta", "payload": {"id": "g", "thread_source": "guardian_review"}}
    assert session_kind_from_payload(meta) == "spawned_subagent"


@pytest.mark.parametrize("entrypoint", ["sdk-cli", "sdk-ts", "sdk-py"])
def test_a_headless_claude_entrypoint_does_not_mark_the_session(entrypoint: str) -> None:
    """``entrypoint`` says how one line was sent, not who started the session.

    ``claude -p --resume <id>`` continues a person's interactive session
    headlessly, and SDK-based front-ends are driven by people, so a
    ``sdk-*`` line, in the first batch or a later one, never records an
    automated originator: the session stays where a person's session is.
    """
    first = {
        "type": "user",
        "sessionId": _MAIN,
        "entrypoint": "cli",
        "message": {"role": "user", "content": "refactor the auth module"},
    }
    later = {
        "type": "user",
        "sessionId": _MAIN,
        "entrypoint": entrypoint,
        "message": {"role": "user", "content": "run the tests"},
    }
    for lines in ([later], [first, later]):
        ident = session_identity_from_payloads(lines, atomic_id=_MAIN, tool="claude")
        assert ident["originator"] is None
        assert ident["kind"] == "human_root"
