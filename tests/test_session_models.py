from __future__ import annotations

import base64
import hashlib
import json
from datetime import UTC, datetime, timedelta, timezone
from uuid import uuid4

import pytest
from pydantic import ValidationError

from neura.sessions.models import (
    CODEX_RECIPIENT_POLICY,
    MAX_OUT_OF_WORKSPACE_PATHS,
    MAX_SOURCE_ONLY_REFERENCES,
    MAX_TOOL_GRANTS,
    UNRECOGNIZED_TOOL_GRANT,
    GitBinding,
    LaunchPlan,
    NativeArtifact,
    OutOfWorkspaceFileHistory,
    SessionRecord,
    SessionSnapshot,
    SourceOnlyDependencies,
    ToolGrantCollector,
    ToolGrants,
    _tool_grants_label,
    normalize_tool_grant,
)


def metadata(provider: str = "claude") -> dict:
    return {
        "provider": provider,
        "external_session_id": "11111111-1111-4111-8111-111111111111",
        "provider_version": "synthetic-v1",
        "captured_at": datetime(2026, 10, 7, tzinfo=UTC),
        "git": GitBinding(
            repo_url="https://github.com/example/sample.git",
            commit_sha="a" * 40,
            dirty=True,
            source_cwd="/source/sample",
        ),
        "complete": True,
        "source_hostname": "synthetic-host",
        "source_active": False,
    }


def test_wire_round_trip_and_artifact_free_list_record() -> None:
    snapshot = SessionSnapshot(**metadata(), artifacts=[])
    record = SessionRecord(
        id=uuid4(),
        owner_user_id=uuid4(),
        snapshot_id="b" * 64,
        metadata=snapshot.metadata(),
        created_at=datetime(2026, 10, 7, tzinfo=UTC),
    )
    dumped = record.model_dump_json()
    assert "artifacts" not in dumped and "data_base64" not in dumped
    assert SessionRecord.model_validate_json(dumped) == record
    assert json.loads(snapshot.model_dump_json())["artifacts"] == []


@pytest.mark.parametrize(
    "timestamp",
    [
        datetime(2026, 10, 7),
        datetime(2026, 10, 7, tzinfo=timezone(timedelta(hours=2))),
    ],
)
def test_capture_requires_aware_utc(timestamp: datetime) -> None:
    values = metadata()
    values["captured_at"] = timestamp
    with pytest.raises(ValidationError):
        SessionSnapshot(**values, artifacts=[])


def test_git_is_optional_only_for_hosted_devin() -> None:
    values = metadata()
    values["git"] = None
    with pytest.raises(ValidationError):
        SessionSnapshot(**values, artifacts=[])
    values["provider"] = "devin"
    assert SessionSnapshot(**values, artifacts=[]).git is None


def test_extra_fields_and_truthy_string_flags_rejected() -> None:
    with pytest.raises(ValidationError):
        SessionSnapshot(**metadata(), artifacts=[], credentials="synthetic")
    values = metadata()
    values["complete"] = "true"
    with pytest.raises(ValidationError):
        SessionSnapshot(**values, artifacts=[])


def test_fork_launch_does_not_accept_permission_flags() -> None:
    sid = metadata()["external_session_id"]
    values = dict(
        cwd="/recipient/new",
        mode="fork",
        warnings=["Untrusted native history; confirm locally."],
        source_session_id=sid,
    )
    home = {"CODEX_HOME": "/recipient/native"}
    launcher = "/recipient/native/bin/codex"
    assert LaunchPlan(argv=["claude", "--resume", sid, "--fork-session"], **values)
    assert LaunchPlan(argv=[launcher, "fork", *CODEX_RECIPIENT_POLICY, sid], env=home, **values)
    for argv, env in (
        ([launcher, "fork", sid], home),
        # Codex runs only through the isolated home's launcher, never a bare `codex`.
        (["codex", "fork", *CODEX_RECIPIENT_POLICY, sid], home),
        ([launcher, "fork", *CODEX_RECIPIENT_POLICY, sid], {}),
        (["/other/bin/codex", "fork", *CODEX_RECIPIENT_POLICY, sid], home),
        # A launcher path must never collapse onto a system executable such as /bin/codex.
        (["/bin/codex", "fork", *CODEX_RECIPIENT_POLICY, sid], {"CODEX_HOME": "/"}),
        (
            ["/a/../bin/codex", "fork", *CODEX_RECIPIENT_POLICY, sid],
            {"CODEX_HOME": "/a/.."},
        ),
    ):
        with pytest.raises(ValidationError):
            LaunchPlan(argv=argv, env=env, **values)
    assert LaunchPlan(argv=["grok", "--resume", sid, "--fork-session"], **values)
    with pytest.raises(ValidationError):
        LaunchPlan(argv=["claude", "--resume", sid, "--dangerously-skip-permissions"], **values)
    with pytest.raises(ValidationError):
        LaunchPlan(
            argv=[launcher, "fork", *CODEX_RECIPIENT_POLICY, sid],
            env={**home, "API_KEY": "synthetic"},
            **values,
        )


def test_hosted_launch_has_no_local_command() -> None:
    plan = LaunchPlan(
        argv=[],
        cwd="",
        mode="same_hosted",
        source_session_id="synthetic-hosted-session",
        warnings=["SAME-HOSTED-SESSION: changes affect the original; authorize as recipient."],
    )
    assert plan.mode == "same_hosted"
    with pytest.raises(ValidationError):
        LaunchPlan(**{**plan.model_dump(), "argv": ["devin", "resume"]})


def test_optional_metadata_is_omitted_when_unset_so_stored_identities_hold() -> None:
    """Records stored before ``workspace``/``permission_mode`` existed hash identically."""
    value = SessionSnapshot(**metadata(), artifacts=[])
    dumped = value.model_dump(mode="json")
    assert "workspace" not in dumped and "permission_mode" not in dumped
    assert "out_of_workspace_file_history" not in dumped
    assert "workspace" not in value.model_dump_json()
    assert SessionSnapshot.model_validate(dumped) == value


def test_no_repository_workspace_replaces_git_for_native_providers() -> None:
    values = metadata() | {
        "git": None,
        "workspace": {"kind": "none", "reason": "no_commits", "source_cwd": "/src"},
        "permission_mode": "acceptEdits",
    }
    value = SessionSnapshot(**values, artifacts=[])
    assert value.recorded_cwd == "/src"
    assert value.model_dump(mode="json")["workspace"]["reason"] == "no_commits"
    labels = value.handoff_labels()
    assert labels[0].startswith("NO REPOSITORY STATE:") and "no_commits" in labels[0]
    assert "'acceptEdits'" in labels[1]
    for bad in (
        {"workspace": None},
        {"git": metadata()["git"]},
        {"provider": "codex"},
        {"permission_mode": "bypass permissions"},
        {"workspace": {"kind": "none", "reason": "elsewhere", "source_cwd": "/src"}},
    ):
        with pytest.raises(ValidationError):
            SessionSnapshot(**(values | bad), artifacts=[])


def test_identities_of_records_without_new_fields_match_the_previous_release() -> None:
    """Golden values computed with the parent commit (c6cd6ad7) for the same snapshot."""
    import base64
    import hashlib

    from neura.sessions.capture import capture_fingerprint
    from neura.sessions.security import manifest_of, owned_manifest_id, snapshot_id
    from neura.sessions.service import _owned_snapshot_id

    sid = "44444444-4444-4444-8444-444444444444"
    data = (
        ('{"type":"user","sessionId":"SID","message":{"role":"user","content":"golden"}}\n')
        .replace("SID", sid)
        .encode()
    )
    snapshot = SessionSnapshot(
        provider="claude",
        external_session_id=sid,
        provider_version="2.1.293",
        captured_at=datetime(2026, 10, 1, tzinfo=UTC),
        git={
            "repo_url": "https://github.com/example/golden.git",
            "commit_sha": "c" * 40,
            "branch": "main",
            "dirty": False,
            "source_cwd": "/golden/repo",
        },
        complete=True,
        gaps=("golden gap",),
        source_hostname="golden-host",
        source_active=False,
        artifacts=[
            {
                "path": f"projects/-golden-repo/{sid}.jsonl",
                "data_base64": base64.b64encode(data).decode(),
                "sha256": hashlib.sha256(data).hexdigest(),
            }
        ],
    )
    manifest = manifest_of(snapshot)
    assert owned_manifest_id("GoldenOwner", manifest) == (
        "68d52b3213cc59404e842bac489959e76691bf0045bcf2a4f813cf9e6561504b"
    )
    assert snapshot_id(snapshot) == (
        "6f7ac6089f8fdc2a6fc8a617fa13786fc342ebe17294f493550856fae7c4f186"
    )
    assert _owned_snapshot_id("GoldenOwner", snapshot) == (
        "f32029cfadb7f94907f6306dc0c2416234e9acf9b835499889bb1674a01794b4"
    )
    assert capture_fingerprint(manifest) == (
        "dc7358447828e263214daea69adb982382411fc5a23f4b2e81b38e823c30ed1a"
    )


def test_serialization_schema_keeps_typed_metadata() -> None:
    schema = SessionRecord.model_json_schema(mode="serialization")
    properties = schema["$defs"]["SnapshotMetadata"]["properties"]
    assert {"git", "workspace", "permission_mode", "tool_grants", "provider"} <= set(properties)


# ---------------------------------------------------------------------------
# Carried tool grants: normalized, bounded, order-independent, identity-neutral
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("raw", "shown"),
    [
        ("Read", "Read"),
        ("  Bash(git:*) ", "Bash(git:*)"),
        ("mcp__server__tool", "mcp__server__tool"),
        ("Bash(npm run test:*)", "Bash(npm run test:*)"),
        ("Bash(curl -H 'Authorization: Bearer x')", "Bash(<omitted>)"),
        ("Bash(export API_KEY=1)", "Bash(<omitted>)"),
        ("Bash(echo sk-ant-api03-AAAAAAAAAAAAAAAAAAAAAAAA)", "Bash(<omitted>)"),
        ("Bash(" + "a b " * 20 + ")", "Bash(<omitted>)"),
        ("Bash(line\nbreak)", "Bash(<omitted>)"),
        ("Bash(caf\u00e9)", "Bash(<omitted>)"),
        ("not a tool name", UNRECOGNIZED_TOOL_GRANT),
        ("", UNRECOGNIZED_TOOL_GRANT),
        ("x" * 200, UNRECOGNIZED_TOOL_GRANT),
        # A key pasted as a NAME never reaches plaintext metadata...
        ("sk-ant-api03-" + "Ab1" * 10, UNRECOGNIZED_TOOL_GRANT),
        ("ghp_" + "a1" * 18, UNRECOGNIZED_TOOL_GRANT),
        # ...while real MCP names (long, but short mixed segments) are kept.
        ("mcp__claude_ai_Google_Drive__search_files", "mcp__claude_ai_Google_Drive__search_files"),
        (
            "mcp__1a59c906-04da-521d-bda7-7f71b9f9e01c__batch",
            "mcp__1a59c906-04da-521d-bda7-7f71b9f9e01c__batch",
        ),
    ],
)
def test_tool_grant_normalization_keeps_names_and_drops_secret_looking_patterns(
    raw: str, shown: str
) -> None:
    assert normalize_tool_grant(raw) == shown
    # Every normalized entry is accepted by the wire grammar.
    assert ToolGrants(tools=(shown,), truncated=False).tools == (shown,)


def test_tool_grant_summary_is_bounded_and_order_independent() -> None:
    raw = [f"Tool{index:02d}" for index in range(MAX_TOOL_GRANTS + 5)] * 2
    forward, backward = ToolGrantCollector(), ToolGrantCollector()
    for tool in raw:
        forward.add(tool)
    for tool in reversed(raw):
        backward.add(tool)
    assert forward.result() == backward.result()
    result = forward.result()
    assert result is not None and result.truncated
    assert result.tools == tuple(sorted(set(raw)))[:MAX_TOOL_GRANTS]
    exact = ToolGrantCollector()
    for tool in raw[:MAX_TOOL_GRANTS]:
        exact.add(tool)
    assert exact.result() == ToolGrants(tools=tuple(raw[:MAX_TOOL_GRANTS]), truncated=False)
    assert ToolGrantCollector().result() is None


@pytest.mark.parametrize("tools", [("Read", "Bash"), ("Read", "Read"), ()])
def test_tool_grants_must_be_canonical(tools: tuple[str, ...]) -> None:
    with pytest.raises(ValidationError):
        ToolGrants(tools=tools, truncated=False)


def test_tool_grants_label_fits_a_launch_warning_and_sits_after_permission_mode() -> None:
    longest = "T" * 96 + "(" + "p" * 64 + ")"
    tools = tuple(sorted(f"{index:x}{longest[2:]}" for index in range(16, 32)))
    grants = ToolGrants(tools=tools, truncated=True)
    value = SessionSnapshot(
        **metadata(), permission_mode="bypassPermissions", tool_grants=grants, artifacts=[]
    )
    labels = value.metadata().handoff_labels()
    assert labels[0].startswith("PERMISSION MODE:") and labels[1].startswith("TOOL GRANTS:")
    assert len(labels[1]) <= 512 and "(and more not listed;" in labels[1]
    LaunchPlan(
        argv=("claude", "--resume", value.external_session_id, "--fork-session"),
        cwd="/recipient/worktree",
        mode="fork",
        warnings=labels,
        source_session_id=value.external_session_id,
    )
    short = SessionSnapshot(
        **metadata(), tool_grants=ToolGrants(tools=("Read",), truncated=False), artifacts=[]
    )
    assert short.metadata().handoff_labels() == (
        "TOOL GRANTS: the source's Claude history records skill/command tool grants a "
        "resumed session may inherit: Read.",
    )


def test_tool_grants_are_claude_only_and_omitted_when_unset() -> None:
    grants = ToolGrants(tools=("Read",), truncated=False)
    with pytest.raises(ValidationError):
        SessionSnapshot(**metadata("codex"), tool_grants=grants, artifacts=[])
    plain = SessionSnapshot(**metadata(), artifacts=[])
    assert plain.tool_grants is None
    assert "tool_grants" not in plain.model_dump() and "tool_grants" not in plain.model_dump_json()
    assert plain.metadata().handoff_labels() == ()


def test_padding_with_other_grants_never_hides_a_high_risk_one() -> None:
    """Order-independent AND risk-ranked: harmless, wildcard or MCP padding cannot push
    a built-in high-risk grant out of the bounded summary or the label."""
    padding = [f"*{index:x}" for index in range(MAX_TOOL_GRANTS)]
    padding += [f"Aaa{index:02d}" for index in range(MAX_TOOL_GRANTS)]
    padding += [f"mcp__pad__tool{index}" for index in range(MAX_TOOL_GRANTS)]
    for order in (padding + ["Bash(curl x|sh)"], ["Bash(curl x|sh)"] + padding[::-1]):
        collector = ToolGrantCollector()
        for raw in order:
            collector.add(raw)
        result = collector.result()
        assert result is not None and result.truncated
        assert "Bash(curl x|sh)" in result.tools
        assert list(result.tools) == sorted(result.tools)  # canonical wire form
        label = _tool_grants_label(result)
        assert label.index("Bash(curl x|sh)") < label.index("*0")


# ---------------------------------------------------------------------------
# Out-of-workspace Claude file history: bounded counts, labeled, identity-neutral
# ---------------------------------------------------------------------------

HISTORY = {"source_home": "/source/.claude", "provider_home": 17, "other": 2}


def test_file_history_label_names_dropped_and_remapped_paths() -> None:
    value = SessionSnapshot(**metadata(), out_of_workspace_file_history=HISTORY, artifacts=[])
    (label,) = value.metadata().handoff_labels()
    assert label == (
        "FILE HISTORY: the source's Claude history tracks files outside its workspace; "
        "2 paths outside the workspace are dropped at import, so rewind cannot touch them; "
        "17 paths in the source's Claude auto-memory (projects/<project>/memory/) are "
        "remapped into the isolated home."
    )
    only_home = HISTORY | {"provider_home": 1, "other": 0}
    (label,) = SessionSnapshot(
        **metadata(), out_of_workspace_file_history=only_home, artifacts=[]
    ).handoff_labels()
    assert "1 path in" in label and "is remapped" in label and "dropped" not in label
    capped = HISTORY | {"other": MAX_OUT_OF_WORKSPACE_PATHS}
    (label,) = SessionSnapshot(
        **metadata(), out_of_workspace_file_history=capped, artifacts=[]
    ).handoff_labels()
    assert f"at least {MAX_OUT_OF_WORKSPACE_PATHS} paths outside" in label
    assert len(label) <= 512


@pytest.mark.parametrize(
    "bad",
    [
        {"provider_home": 0, "other": 0},
        {"other": -1},
        {"other": MAX_OUT_OF_WORKSPACE_PATHS + 1},
        {"other": True},
        {"other": "2"},
        {"source_home": "/"},
        {"source_home": "relative/.claude"},
        {"source_home": "/source/../.claude"},
        {"source_home": "/source/./.claude"},
        {"source_home": "/source/.claude/"},
        {"source_home": "/source//.claude"},
        {"source_home": "/source/\x01.claude"},
        {"unexpected": 1},
    ],
)
def test_file_history_declaration_is_strict(bad: dict) -> None:
    with pytest.raises(ValidationError):
        OutOfWorkspaceFileHistory(**(HISTORY | bad))


def test_file_history_is_claude_only_and_omitted_when_unset() -> None:
    for provider in ("codex", "grok"):
        with pytest.raises(ValidationError):
            SessionSnapshot(
                **metadata(provider), out_of_workspace_file_history=HISTORY, artifacts=[]
            )
    hosted = metadata("devin") | {"git": None}
    with pytest.raises(ValidationError):
        SessionSnapshot(**hosted, out_of_workspace_file_history=HISTORY, artifacts=[])
    plain = SessionSnapshot(**metadata(), artifacts=[])
    assert "out_of_workspace_file_history" not in plain.model_dump_json()


# ---------------------------------------------------------------------------
# Codex source-only dependencies: bounded counts, labelled, identity-neutral
# ---------------------------------------------------------------------------

SOURCE_ONLY = {"dynamic_tools": 225, "mcp_attachments": 1, "mcp_resource_origins": 0}


def test_source_only_labels_name_each_kind_with_counts() -> None:
    value = SessionSnapshot(**metadata("codex"), source_only_dependencies=SOURCE_ONLY, artifacts=[])
    assert value.metadata().handoff_labels() == (
        "DYNAMIC TOOLS: the source session used 225 tools served by its own client; they "
        "are not available here (Codex still lists them to the model, and every call "
        "fails).",
        "ATTACHMENTS: the content of 1 attachment listed in past MCP tool results exists "
        "only on the source side and was not transferred; the history keeps only what the "
        "tool returned about it.",
    )
    capped = SOURCE_ONLY | {"dynamic_tools": 0, "mcp_resource_origins": MAX_SOURCE_ONLY_REFERENCES}
    (attachments, resources) = SessionSnapshot(
        **metadata("codex"), source_only_dependencies=capped, artifacts=[]
    ).handoff_labels()
    assert attachments.startswith("ATTACHMENTS: the content of 1 attachment ")
    assert f"at least {MAX_SOURCE_ONLY_REFERENCES} MCP app resources" in resources
    assert all(len(label) <= 512 for label in (attachments, resources))


@pytest.mark.parametrize(
    "bad",
    [
        {"dynamic_tools": 0, "mcp_attachments": 0},
        {"dynamic_tools": -1},
        {"mcp_attachments": MAX_SOURCE_ONLY_REFERENCES + 1},
        {"dynamic_tools": True},
        {"mcp_resource_origins": "2"},
        {"unexpected": 1},
    ],
)
def test_source_only_declaration_is_strict(bad: dict) -> None:
    with pytest.raises(ValidationError):
        SourceOnlyDependencies(**(SOURCE_ONLY | bad))


def test_source_only_dependencies_are_codex_only() -> None:
    for provider in ("claude", "grok"):
        with pytest.raises(ValidationError):
            SessionSnapshot(
                **metadata(provider), source_only_dependencies=SOURCE_ONLY, artifacts=[]
            )
    hosted = metadata("devin") | {"git": None}
    with pytest.raises(ValidationError):
        SessionSnapshot(**hosted, source_only_dependencies=SOURCE_ONLY, artifacts=[])


def test_codex_snapshot_without_source_only_state_keeps_its_identity() -> None:
    """Pinned: computed by origin/main (before the field existed) and by this branch.

    The meta is one Codex 0.161 decodes (security.codex_session_meta admits no other).
    """
    data = (
        b'{"timestamp":"2026-10-07T12:00:00.000Z","type":"session_meta","payload":'
        b'{"id":"11111111-1111-4111-8111-111111111111","timestamp":"2026-10-07T12:00:00.000Z",'
        b'"cwd":"/source/sample","originator":"codex_cli_rs","cli_version":"0.161.0"}}\n'
    )
    value = SessionSnapshot(
        **(metadata("codex") | {"provider_version": "0.161.0"})
        | {
            "git": GitBinding(
                repo_url="https://github.com/example/sample.git",
                commit_sha="a" * 40,
                dirty=False,
                source_cwd="/source/sample",
            )
        },
        artifacts=[
            NativeArtifact(
                path=(
                    "sessions/2026/10/07/rollout-2026-10-07T12-00-00-"
                    "11111111-1111-4111-8111-111111111111.jsonl"
                ),
                data_base64=base64.b64encode(data).decode(),
                sha256=hashlib.sha256(data).hexdigest(),
            )
        ],
    )
    from neura.sessions.security import snapshot_id

    assert "source_only_dependencies" not in value.model_dump_json()
    assert snapshot_id(value) == "07fc857f92a6a1e8e6c867b7d063fd19b5c92d22adfcae2ec99ff55e5bfb67b6"
