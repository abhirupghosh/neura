"""Version-one portable session wire contracts; list records never contain native bytes."""

from __future__ import annotations

import re
from datetime import UTC, datetime, timedelta
from pathlib import PurePosixPath
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

# Founder-set transfer caps (Claude p95 is ~382 files / 150 MiB, max file p95 ~19.5 MiB).
MAX_ARTIFACT_BYTES = 64 * 1024 * 1024
MAX_SNAPSHOT_BYTES = 512 * 1024 * 1024
MAX_ARTIFACTS = 2048
MAX_BASE64_CHARS = 4 * ((MAX_ARTIFACT_BYTES + 2) // 3)
# Version-one inline bodies stay bounded by the 6 MiB HTTP request cap; larger
# snapshots use the version-two object-storage transport (see ``transport``).
INLINE_TRANSPORT_VERSION = 1
OBJECT_TRANSPORT_VERSION = 2
# Owner-bound snapshot IDs one ``POST /v2/uploads/exists`` call may ask about.
MAX_EXISTENCE_CHECK_IDS = 500

Provider = Literal["claude", "codex", "grok", "devin"]
Sha256 = Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")]
SessionId = Annotated[str, Field(min_length=1, max_length=128, pattern=r"^[A-Za-z0-9_-]+$")]
ShortText = Annotated[str, Field(min_length=1, max_length=512)]
# Why a native session has no usable Git binding (founder decision, 2026-10-10): its
# recorded cwd no longer exists, is not inside a Git work tree, or is a repository
# without any commit. Such sessions upload with ``workspace`` instead of ``git``.
NoRepositoryReason = Literal["cwd_missing", "not_a_repository", "no_commits"]
# A Claude permission mode as recorded (default, plan, acceptEdits, bypassPermissions,
# auto, dontAsk, ...): any well-formed token, carried as-is (founder decision).
PermissionMode = Annotated[str, Field(max_length=64, pattern=r"^[A-Za-z][A-Za-z0-9_-]*$")]
NO_REPOSITORY_LABEL = "NO REPOSITORY STATE"
TOOL_GRANTS_LABEL = "TOOL GRANTS"
FILE_HISTORY_LABEL = "FILE HISTORY"
DYNAMIC_TOOLS_LABEL = "DYNAMIC TOOLS"
MCP_ATTACHMENTS_LABEL = "ATTACHMENTS"
MCP_RESOURCES_LABEL = "MCP RESOURCES"
INTERRUPTED_TOOL_CALLS_LABEL = "INTERRUPTED TOOL CALLS"
SUBAGENT_LABEL = "SUB-AGENT"
# Kinds of a native child session: the same names as the telemetry session graph
# (neura.telemetry.chat_network.SessionKind, minus "human_root"), so both surfaces agree.
# The employee CLI bundle does not ship telemetry; a test pins the two lists together.
ChildKind = Literal["spawned_subagent", "workflow_run", "workflow_agent"]
CHILD_KINDS: tuple[str, ...] = ("spawned_subagent", "workflow_run", "workflow_agent")
# A sub-agent label as the source recorded it, in Codex's own nickname shape: a name
# from its nickname list, or the same name with Codex's reuse suffix (openai/codex
# rust-v0.161.0 core/src/agent/registry.rs format_agent_nickname: "Newton the 2nd"),
# or a sub-agent kind (``review``, ``guardian``). Anything else is not carried (the
# derivation yields None): it is sender-controlled text shown to recipients.
SUBAGENT_ROLE_PATTERN = r"^[A-Za-z0-9_-]{1,64}(?: the [0-9]{1,6}(?:st|nd|rd|th))?$"
# Distinct out-of-workspace Claude paths counted per class; a count at the cap means
# "at least this many" (bounded memory for hostile input, still order-independent).
MAX_OUT_OF_WORKSPACE_PATHS = 10_000
# Codex source-only references counted per kind; a count at the cap means "at least".
MAX_SOURCE_ONLY_REFERENCES = 10_000
# Claude modes the earlier admission accepted unbound; a session recording only these
# keeps ``permission_mode`` unset (and its stored identity unchanged).
LEGACY_PERMISSION_MODES = frozenset({"default", "plan"})
# Recipient policy every Codex fork launches with (founder decision, 2026-10-10). Codex
# rollouts carry the source's approval policy, approvals reviewer and permission
# profile (turn_context / thread_settings_applied); openai/codex rust-v0.161.0 restores
# them on fork unless the request carries an explicit override
# (app-server thread_processor.rs restore_approval_policy / has_permission_override),
# and those restored values outrank config.toml. Explicit argv flags are the override.
# Approved command prefixes are never in the rollout (they live in rules/*.rules,
# which is never transferred). ``--no-daemon`` pins the TUI to its embedded app server
# (tui/src/daemon_startup.rs ``exclusion``): a shared background server is a client
# that could serve the session's restored dynamic tools, and the embedded one answers
# every such call with a failure. Codex would also skip the daemon for the ``-c``
# override, but only incidentally (the daemon_auto_start feature is stable and on by
# default), so the flag states it.
CODEX_RECIPIENT_POLICY = (
    "--sandbox",
    "workspace-write",
    "--ask-for-approval",
    "on-request",
    "-c",
    'approvals_reviewer="user"',
    "--no-daemon",
)
# Recipient-policy launcher generated inside every isolated CODEX_HOME (relative path).
# It pins CODEX_HOME, always injects CODEX_RECIPIENT_POLICY into `resume`/`fork`, and
# refuses any option that could override or bypass it; the launch plan runs through it.
CODEX_LAUNCHER = "bin/codex"


def codex_launcher_path(codex_home: str) -> str:
    """Absolute launcher path for an isolated CODEX_HOME.

    The home must be an absolute, already-normalized directory other than ``/``, so the
    launcher can never resolve to a system executable such as ``/bin/codex``.
    """
    home = PurePosixPath(codex_home)
    if (
        not home.is_absolute()
        or str(home) != codex_home
        or len(home.parts) < 2
        or any(part in {".", ".."} or any(ord(c) < 32 for c in part) for part in home.parts)
    ):
        raise ValueError("isolated CODEX_HOME must be a normalized absolute directory")
    return f"{codex_home}/{CODEX_LAUNCHER}"


# Carried Claude skill/slash-command tool grants (``allowedTools``), summarized for
# recipients. The summary is a pure function of the admitted grants, recomputed by the
# client at capture and by the server at finalize, so it lives with the wire contract
# (one definition, versioned with it) instead of a shared secret detector whose rules
# could drift between a client and a server release.
MAX_TOOL_GRANTS = 16
_GRANT_NAME_CHARS = 96
_GRANT_PATTERN_CHARS = 64
UNRECOGNIZED_TOOL_GRANT = "<unrecognized grant>"
OMITTED_GRANT_PATTERN = "<omitted>"
_RAW_GRANT = re.compile(rf"([A-Za-z0-9_.*:-]{{1,{_GRANT_NAME_CHARS}}})(?:\((.*)\))?", re.DOTALL)
ToolGrant = Annotated[
    str,
    Field(
        max_length=_GRANT_NAME_CHARS + _GRANT_PATTERN_CHARS + 2,
        pattern=(
            rf"^(?:{UNRECOGNIZED_TOOL_GRANT}|[A-Za-z0-9_.*:-]{{1,{_GRANT_NAME_CHARS}}}"
            rf"(?:\([\x20-\x7e]{{0,{_GRANT_PATTERN_CHARS}}}\))?)$"
        ),
    ),
]
# A grant pattern is shown only when it cannot plausibly carry a credential: a long
# token-shaped run or a credential word replaces it with OMITTED_GRANT_PATTERN.
_SECRET_RUN = re.compile(r"[A-Za-z0-9_+=-]{24,}")
_SECRET_WORD = re.compile(
    r"token|secret|passw|pwd|api[_-]?key|bearer|authori[sz]ation|credential|"
    r"private[_-]?key|cookie|signature",
    re.IGNORECASE,
)
# A tool NAME is kept only when no separator-delimited segment looks like a key (20+
# letters and digits mixed, e.g. ``sk-ant-api03-<key>`` or ``ghp_<key>``): metadata is
# stored unencrypted for listing, so a key pasted as a name must not move into it.
_NAME_SEGMENT = re.compile(r"[A-Za-z0-9]{20,}")
# Built-in tools that let a resumed agent run commands, change files or reach the
# network. The summary keeps these ahead of everything else (then MCP, wildcard and
# unrecognized entries), so padding a transcript with other grants cannot push them out.
_HIGH_RISK_GRANTS = frozenset(
    {"Bash", "Edit", "MultiEdit", "NotebookEdit", "Write", "WebFetch", "WebSearch"}
)


def _secret_shaped_name(name: str) -> bool:
    return any(
        not segment.isalpha() and not segment.isdigit() for segment in _NAME_SEGMENT.findall(name)
    )


def tool_grant_rank(entry: str) -> tuple[int, str]:
    """Order of importance of a normalized grant: the built-in high-risk tools, then
    MCP, wildcard and unrecognized entries, then everything else; text breaks ties
    (so an unrestricted ``Bash`` precedes every ``Bash(...)``)."""
    name = entry.split("(", 1)[0]
    if name in _HIGH_RISK_GRANTS:
        tier = 0
    elif entry == UNRECOGNIZED_TOOL_GRANT or name.startswith("mcp__") or "*" in name:
        tier = 1
    else:
        tier = 2
    return (tier, entry)


def normalize_tool_grant(raw: str) -> str:
    """One recorded ``allowedTools`` entry as shown to recipients: the tool name as
    recorded, plus its pattern when the pattern is short printable ASCII and not
    secret-looking. Anything else keeps the tool name with the pattern omitted;
    an entry with no recognizable (or a key-shaped) tool name is shown as
    UNRECOGNIZED_TOOL_GRANT."""
    match = _RAW_GRANT.fullmatch(raw.strip())
    if match is None or _secret_shaped_name(match[1]):
        return UNRECOGNIZED_TOOL_GRANT
    name, pattern = match[1], match[2]
    if pattern is None:
        return name
    if (
        len(pattern) > _GRANT_PATTERN_CHARS
        or not pattern.isascii()
        or not pattern.isprintable()
        or _SECRET_RUN.search(pattern)
        or _SECRET_WORD.search(pattern)
    ):
        return f"{name}({OMITTED_GRANT_PATTERN})"
    return f"{name}({pattern})"


class ToolGrantCollector:
    """Bounded, order-independent summary of every admitted grant in a snapshot.

    Keeps the MAX_TOOL_GRANTS most important distinct normalized entries
    (tool_grant_rank: high-risk grants first, then lexicographic) and whether any more
    existed, so the result depends only on the set of grants, never on file or record
    order, memory stays bounded for hostile input, and harmless grants can never
    displace a high-risk one.
    """

    __slots__ = ("_kept", "_truncated")

    def __init__(self) -> None:
        self._kept: set[str] = set()
        self._truncated = False

    def add(self, raw: str) -> None:
        entry = normalize_tool_grant(raw)
        if entry in self._kept:
            return
        self._kept.add(entry)
        if len(self._kept) > MAX_TOOL_GRANTS:
            self._kept.remove(max(self._kept, key=tool_grant_rank))
            self._truncated = True

    def result(self) -> ToolGrants | None:
        if not self._kept:
            return None
        return ToolGrants(tools=tuple(sorted(self._kept)), truncated=self._truncated)


def _unset(value: object) -> bool:
    """Optional metadata added after records were stored is omitted from every dump
    when unset, so stored identities (snapshot hashes) are unchanged."""
    return value is None


def employee_user_id(value: object) -> str:
    if isinstance(value, UUID):
        value = str(value)
    if not isinstance(value, str) or re.fullmatch(r"[A-Za-z0-9_-]{1,36}", value) is None:
        raise ValueError("Invalid employee identity")
    return value


class WireModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, hide_input_in_errors=True)


class NativeArtifact(WireModel):
    path: str = Field(min_length=1, max_length=512)
    data_base64: str = Field(max_length=MAX_BASE64_CHARS, repr=False)
    sha256: Sha256


class GitBinding(WireModel):
    repo_url: str = Field(min_length=1, max_length=512)
    commit_sha: str = Field(pattern=r"^(?:[a-f0-9]{40}|[a-f0-9]{64})$")
    branch: str | None = Field(default=None, max_length=256)
    dirty: bool = Field(strict=True)
    source_cwd: str = Field(min_length=1, max_length=1024)


class NoWorkspace(WireModel):
    """The source session had no usable Git binding; nothing about its files transfers.

    Continuation launches in a fresh, empty, private scratch directory, never a
    worktree, and every surface labels it NO REPOSITORY STATE.
    """

    kind: Literal["none"]
    reason: NoRepositoryReason
    source_cwd: str = Field(min_length=1, max_length=1024)


class ToolGrants(WireModel):
    """Claude skill/slash-command tool grants the source's transcripts record.

    A recipient resuming the session may inherit them (founder decision, 2026-10-10,
    carries them as recorded). ``tools`` is sorted, distinct and normalized
    (normalize_tool_grant); ``truncated`` says more distinct grants were recorded.
    """

    tools: tuple[ToolGrant, ...] = Field(min_length=1, max_length=MAX_TOOL_GRANTS)
    truncated: bool = Field(strict=True)

    @field_validator("tools")
    @classmethod
    def _canonical(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        if list(value) != sorted(set(value)):
            raise ValueError("tool grants must be sorted and distinct")
        return value


class OutOfWorkspaceFileHistory(WireModel):
    """Claude file-history and worktree paths recorded outside the session's cwd.

    Claude Code tracks files a session edits anywhere (its own auto-memory files under
    the provider home, ``/tmp``, sibling repositories), and rewind restores or deletes
    them. Such a session is carried; import rewrites the restored transcripts so that
    rewind stays inside the recipient's workspace and isolated home. ``provider_home``
    counts auto-memory files (``projects/<project>/memory/...`` under ``source_home``,
    the provider home the session was captured from), the only paths remapped into the
    isolated home; ``other`` counts every other outside path (any other provider-home
    file and any outside worktree key included), all dropped. Counts are distinct
    paths, recomputed by the client and the server from the transcripts (capped at
    MAX_OUT_OF_WORKSPACE_PATHS, which then means "at least").
    """

    source_home: str = Field(min_length=2, max_length=1024)
    provider_home: int = Field(strict=True, ge=0, le=MAX_OUT_OF_WORKSPACE_PATHS)
    other: int = Field(strict=True, ge=0, le=MAX_OUT_OF_WORKSPACE_PATHS)

    @field_validator("source_home")
    @classmethod
    def _normalized_home(cls, value: str) -> str:
        home = PurePosixPath(value)
        if (
            not home.is_absolute()
            or str(home) != value
            or len(home.parts) < 2
            or any(part in {".", ".."} or any(ord(c) < 32 for c in part) for part in home.parts)
            or "\\" in value
        ):
            raise ValueError("source home must be a normalized absolute directory")
        return value

    @model_validator(mode="after")
    def _something_outside(self) -> OutOfWorkspaceFileHistory:
        if self.provider_home + self.other == 0:
            raise ValueError("declared only when a path lies outside the workspace")
        return self


class ParentSession(WireModel):
    """The session a Codex sub-agent thread belongs to, as its own rollout records it.

    Codex writes every sub-agent (``thread_spawn`` children, ``review``, ``guardian``
    and other sub-agent kinds) as its own rollout whose ``session_meta.source`` is a
    ``SubAgent`` and names the parent thread (``thread_spawn.parent_thread_id``, else
    ``parent_thread_id``; openai/codex rust-v0.161.0 protocol SessionSource /
    SubAgentSource). Such a snapshot is uploaded, but shown only inside its parent
    session, never on its own (founder decision, 2026-10-12). The provider check
    recomputes this from row 0 and requires exactly it when declared; the server
    derives it from the bytes itself, whatever the client declared, so a client can
    never attach a session to (or hide it under) a parent its bytes do not name.
    """

    session_id: str = Field(
        pattern=r"^[a-f0-9]{8}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{12}$"
    )
    kind: Literal["spawned_subagent"]
    role: str | None = Field(default=None, pattern=SUBAGENT_ROLE_PATTERN)
    depth: int | None = Field(default=None, strict=True, ge=0, le=2**31 - 1)


class SourceOnlyDependencies(WireModel):
    """Codex rollout state that only the source machine's own clients could serve.

    Carried as history, never served on the recipient (founder decision, 2026-10-12,
    the way Git LFS objects that were never fetched are handled): ``dynamic_tools``
    counts the tools the source's own client registered (session_meta), which Codex
    restores and lists to the model on fork, where every call fails because no client
    serves them; ``mcp_attachments`` counts attachment entries in past MCP tool results
    (what an MCP server returned about, for example, email attachments; never their
    content, and Codex never opens them); ``mcp_resource_origins`` counts distinct MCP
    app resources a compaction checkpoint records as the provenance of past tool
    calls, which Codex only consults to authorize a widget read through the
    recipient's own app connection. Counts are recomputed by the client and the
    server from the rollout (capped at MAX_SOURCE_ONLY_REFERENCES, which then means
    "at least").
    """

    dynamic_tools: int = Field(strict=True, ge=0, le=MAX_SOURCE_ONLY_REFERENCES)
    mcp_attachments: int = Field(strict=True, ge=0, le=MAX_SOURCE_ONLY_REFERENCES)
    mcp_resource_origins: int = Field(strict=True, ge=0, le=MAX_SOURCE_ONLY_REFERENCES)

    @model_validator(mode="after")
    def _something_source_only(self) -> SourceOnlyDependencies:
        if self.dynamic_tools + self.mcp_attachments + self.mcp_resource_origins == 0:
            raise ValueError("declared only when the rollout references source-only state")
        return self


class SnapshotMetadata(WireModel):
    provider: Provider
    external_session_id: SessionId
    provider_version: ShortText
    captured_at: datetime
    git: GitBinding | None = None
    workspace: NoWorkspace | None = Field(default=None, exclude_if=_unset)
    # Claude only: the newest permission mode the main transcript records, bound when
    # any recorded mode is not default/plan. A recipient resuming the session may run
    # with it (founder decision, 2026-10-10).
    permission_mode: PermissionMode | None = Field(default=None, exclude_if=_unset)
    # Claude only: bounded summary of carried skill/command tool grants, bound when
    # any transcript records one (unset otherwise, so identities are unchanged).
    tool_grants: ToolGrants | None = Field(default=None, exclude_if=_unset)
    # Claude only: file-history/worktree paths outside the recorded cwd, bound when any
    # transcript records one (unset otherwise, so identities are unchanged).
    out_of_workspace_file_history: OutOfWorkspaceFileHistory | None = Field(
        default=None, exclude_if=_unset
    )
    # Codex only: dynamic tools, MCP result attachments and MCP resource origins the
    # rollout references, bound when any is recorded (unset otherwise, so identities
    # are unchanged).
    source_only_dependencies: SourceOnlyDependencies | None = Field(default=None, exclude_if=_unset)
    # Codex only: the parent session a sub-agent thread's rollout names, bound when it
    # names one (unset otherwise, so every other session keeps its identity).
    parent_session: ParentSession | None = Field(default=None, exclude_if=_unset)
    complete: bool = Field(strict=True)
    gaps: tuple[ShortText, ...] = Field(default=(), max_length=32)
    schema_version: Literal[1] = 1
    source_hostname: str = Field(
        min_length=1, max_length=253, pattern=r"^[A-Za-z0-9][A-Za-z0-9_.-]*$"
    )
    source_active: bool = Field(strict=True)

    @field_validator("schema_version", mode="before")
    @classmethod
    def _schema_version(cls, value: object) -> object:
        if type(value) is not int or value != 1:
            raise ValueError("unsupported snapshot schema")
        return value

    @field_validator("captured_at")
    @classmethod
    def _utc_capture(cls, value: datetime) -> datetime:
        if value.utcoffset() != timedelta(0):
            raise ValueError("capture timestamp must be aware UTC")
        return value.astimezone(UTC)

    @model_validator(mode="after")
    def _git_required(self) -> SnapshotMetadata:
        if self.provider == "devin":
            if (
                self.workspace is not None
                or self.permission_mode is not None
                or self.tool_grants is not None
                or self.out_of_workspace_file_history is not None
                or self.source_only_dependencies is not None
                or self.parent_session is not None
            ):
                raise ValueError("hosted snapshots carry no native workspace state")
        elif (self.git is None) == (self.workspace is None):
            raise ValueError("native snapshots require a Git binding or an explicit no-repository")
        if self.permission_mode is not None and self.provider != "claude":
            raise ValueError("only Claude records a permission mode")
        if self.tool_grants is not None and self.provider != "claude":
            raise ValueError("only Claude records tool grants")
        if self.out_of_workspace_file_history is not None and self.provider != "claude":
            raise ValueError("only Claude records file history")
        if self.source_only_dependencies is not None and self.provider != "codex":
            raise ValueError("only Codex records source-only dependencies")
        if self.parent_session is not None and self.provider != "codex":
            raise ValueError("only Codex records a parent session in metadata")
        return self

    @property
    def recorded_cwd(self) -> str | None:
        """The session's recorded launch directory, with or without a Git binding."""
        if self.git is not None:
            return self.git.source_cwd
        if self.workspace is not None:
            return self.workspace.source_cwd
        return None

    def handoff_labels(self) -> tuple[str, ...]:
        """Human-facing labels every surface shows before a continuation."""
        labels: list[str] = []
        if self.workspace is not None:
            labels.append(
                f"{NO_REPOSITORY_LABEL}: the source session had no usable Git repository "
                f"({self.workspace.reason}); continuation starts in an empty scratch "
                "directory and none of the original files are present."
            )
        if self.permission_mode is not None:
            labels.append(
                f"PERMISSION MODE: the source's newest recorded Claude permission mode is "
                f"'{self.permission_mode}'; a resumed session may run with it or with "
                "another mode its history recorded."
            )
        if self.tool_grants is not None:
            labels.append(_tool_grants_label(self.tool_grants))
        if self.out_of_workspace_file_history is not None:
            labels.append(_file_history_label(self.out_of_workspace_file_history))
        if self.source_only_dependencies is not None:
            labels.extend(_source_only_labels(self.source_only_dependencies))
        if self.parent_session is not None:
            parent = self.parent_session
            role = f' (source-recorded nickname: "{parent.role}")' if parent.role else ""
            labels.append(
                f"{SUBAGENT_LABEL}: this Codex thread is a sub-agent{role} of session "
                f"{parent.session_id}, listed only inside that session. Continued on its "
                "own, it is not reconnected to that parent."
            )
        if self.provider == "codex":
            # Bound by the provider check to the exact recomputed text (see
            # interrupted_tool_calls_gap), so it is shown as a label, not a raw gap.
            labels.extend(
                gap for gap in self.gaps if gap.startswith(f"{INTERRUPTED_TOOL_CALLS_LABEL}:")
            )
        return tuple(labels)


def _count(value: int, singular: str, plural: str) -> str:
    """``n thing(s)``; a count at the cap means at least that many."""
    if value >= MAX_SOURCE_ONLY_REFERENCES:
        return f"at least {value} {plural}"
    return f"{value} {singular if value == 1 else plural}"


def interrupted_tool_calls_gap(count: int) -> str:
    """The ``gaps`` entry a Codex snapshot carries when its rollout records tool calls
    without a result (the source session stopped mid-call).

    Codex itself writes this shape (a call is persisted when the model emits it, its
    output only when the tool finishes; a killed process or an interrupt slower than
    100 ms leaves none) and resumes or forks it: before every model request it inserts
    an ``aborted`` output after each call that has none (openai/codex rust-v0.161.0
    core/src/context_manager/normalize.rs ``ensure_call_outputs_present``). Carried in
    ``gaps`` (wire 2 already has it, so no wire change and unchanged identities for
    every other session); the provider check recomputes the count and requires exactly
    this text. A count at the cap means at least that many.
    """
    calls = _count(min(count, MAX_SOURCE_ONLY_REFERENCES), "tool call", "tool calls")
    return (
        f"{INTERRUPTED_TOOL_CALLS_LABEL}: the source history had no recorded output for "
        f"{calls} when it was captured (the session may have stopped mid-call, or the "
        'call may still have been running); Codex answers each with "aborted" when the '
        "session continues."
    )


def _source_only_labels(dependencies: SourceOnlyDependencies) -> list[str]:
    labels: list[str] = []
    tools = dependencies.dynamic_tools
    if tools:
        they = "it is" if tools == 1 else "they are"
        labels.append(
            f"{DYNAMIC_TOOLS_LABEL}: the source session used {_count(tools, 'tool', 'tools')} "
            f"served by its own client; {they} not available here (Codex still lists "
            f"{'it' if tools == 1 else 'them'} to the model, and every call fails)."
        )
    if dependencies.mcp_attachments:
        attachments = _count(dependencies.mcp_attachments, "attachment", "attachments")
        labels.append(
            f"{MCP_ATTACHMENTS_LABEL}: the content of {attachments} listed in past MCP tool "
            "results exists only on the source side and was not transferred; the history "
            "keeps only what the tool returned about it."
        )
    if dependencies.mcp_resource_origins:
        resources = _count(
            dependencies.mcp_resource_origins, "MCP app resource", "MCP app resources"
        )
        labels.append(
            f"{MCP_RESOURCES_LABEL}: the source history records {resources} from past "
            "tool calls; no resource content was transferred, and opening one again goes "
            "through your own app connections."
        )
    return labels


def _paths(value: int, where: str, verb: str) -> str:
    """``n path(s) <where> is/are <verb>``; a count at the cap means at least that many."""
    if value >= MAX_OUT_OF_WORKSPACE_PATHS:
        return f"at least {value} paths {where} are {verb}"
    return f"{value} path {where} is {verb}" if value == 1 else f"{value} paths {where} are {verb}"


def _file_history_label(history: OutOfWorkspaceFileHistory) -> str:
    parts: list[str] = []
    if history.other:
        parts.append(
            _paths(history.other, "outside the workspace", "dropped at import")
            + ", so rewind cannot touch them"
        )
    if history.provider_home:
        parts.append(
            _paths(
                history.provider_home,
                "in the source's Claude auto-memory (projects/<project>/memory/)",
                "remapped into the isolated home",
            )
        )
    return (
        f"{FILE_HISTORY_LABEL}: the source's Claude history tracks files outside its "
        f"workspace; {'; '.join(parts)}."
    )


def _tool_grants_label(grants: ToolGrants) -> str:
    """Bounded to a launch-plan warning (512 characters) whatever the grants are."""
    head = (
        f"{TOOL_GRANTS_LABEL}: the source's Claude history records skill/command tool "
        "grants a resumed session may inherit: "
    )
    budget = 512 - len(head) - 48
    shown: list[str] = []
    # High-risk grants first, so the budget never hides one behind harmless entries.
    for tool in sorted(grants.tools, key=tool_grant_rank):
        if len(", ".join([*shown, tool])) > budget:
            break
        shown.append(tool)
    hidden = len(grants.tools) - len(shown)
    tail = ""
    if grants.truncated:
        tail = " (and more not listed; high-risk grants are listed first)"
    elif hidden:
        tail = f" (and {hidden} more; see metadata.tool_grants)"
    return head + ", ".join(shown) + tail + "."


class SessionSnapshot(SnapshotMetadata):
    artifacts: tuple[NativeArtifact, ...] = Field(max_length=MAX_ARTIFACTS, repr=False)

    def metadata(self) -> SnapshotMetadata:
        return SnapshotMetadata.model_validate(self.model_dump(exclude={"artifacts"}))


class ArtifactRef(WireModel):
    """Version-two manifest entry: identity of one native file, never its bytes."""

    path: str = Field(min_length=1, max_length=512)
    sha256: Sha256
    size_bytes: int = Field(strict=True, ge=0, le=MAX_ARTIFACT_BYTES)


class SnapshotManifest(SnapshotMetadata):
    """Version-two snapshot description; bytes travel separately through object storage."""

    artifacts: tuple[ArtifactRef, ...] = Field(max_length=MAX_ARTIFACTS)

    def metadata(self) -> SnapshotMetadata:
        return SnapshotMetadata.model_validate(self.model_dump(exclude={"artifacts"}))


class SessionRecord(WireModel):
    """Server-assigned identity and immutable snapshot provenance for list responses."""

    id: UUID
    owner_user_id: str = Field(min_length=1, max_length=36, pattern=r"^[A-Za-z0-9_-]+$")
    snapshot_id: Sha256
    metadata: SnapshotMetadata
    created_at: datetime

    @field_validator("owner_user_id", mode="before")
    @classmethod
    def _owner_user_id(cls, value: object) -> str:
        return employee_user_id(value)

    @field_validator("created_at")
    @classmethod
    def _utc_created(cls, value: datetime) -> datetime:
        if value.utcoffset() != timedelta(0):
            raise ValueError("creation timestamp must be aware UTC")
        return value.astimezone(UTC)


class LaunchPlan(WireModel):
    argv: tuple[ShortText, ...] = Field(max_length=16)
    cwd: str = Field(max_length=1024)
    env: dict[str, str] = Field(default_factory=dict, max_length=8, repr=False)
    mode: Literal["fork", "same_hosted"]
    warnings: tuple[ShortText, ...] = Field(min_length=1, max_length=32)
    source_session_id: SessionId

    @model_validator(mode="after")
    def _safe_launch(self) -> LaunchPlan:
        permitted_env = {"CLAUDE_CONFIG_DIR", "CODEX_HOME", "GROK_HOME"}
        if set(self.env) - permitted_env:
            raise ValueError("launch environment may only select isolated native state directories")
        if self.mode == "same_hosted":
            if self.argv or self.cwd or self.env:
                raise ValueError("hosted continuation does not launch a local command")
            return self
        if not self.argv:
            raise ValueError("unsupported launch executable")
        if any("\x00" in value or not value.startswith("/") for value in self.env.values()):
            raise ValueError("native state directories must be absolute local paths")
        codex_home = self.env.get("CODEX_HOME")
        expected = {
            "claude": ("claude", "--resume", self.source_session_id, "--fork-session"),
            # Codex launches only through the isolated home's recipient-policy launcher.
            "codex": (
                (codex_launcher_path(codex_home), "fork")
                + CODEX_RECIPIENT_POLICY
                + (self.source_session_id,)
                if codex_home
                else None
            ),
            "grok": ("grok", "--resume", self.source_session_id, "--fork-session"),
        }
        executable = next(
            (name for name, argv in expected.items() if argv and self.argv[0] == argv[0]), None
        )
        if executable is None or self.argv != expected[executable]:
            raise ValueError("launch plan must use the provider's explicit continuation form")
        if not self.cwd.startswith("/") or "\x00" in self.cwd:
            raise ValueError("launch cwd must be an absolute local path")
        return self
