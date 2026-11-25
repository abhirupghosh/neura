"""Chat-network identity, speaker, git, and edge extraction.

Used at ingest so we never have to re-walk disk to attach a child to a
parent, stamp git, or tell a human prompt from an injected one.
Facts remain recomputable from the raw JSONL payload.
"""

from __future__ import annotations

import json
import re
from typing import Any, Literal
from urllib.parse import urlparse

from neura.telemetry.redacted_cut import drop_partial_token, redact_head

SessionKind = Literal["human_root", "spawned_subagent", "workflow_run", "workflow_agent"]
Speaker = Literal[
    "human",
    "parent_agent",
    "teammate",
    "injected",
    "system",
    "tool_result",
    "task_notification",
    "unknown",
]
EVENT_SPEAKERS: tuple[Speaker, ...] = (
    "human",
    "parent_agent",
    "teammate",
    "injected",
    "system",
    "tool_result",
    "task_notification",
    "unknown",
)
EdgeRel = Literal[
    "spawned_subagent",
    "started_workflow",
    "workflow_spawned",
    "sidechain",
    "agent_message",
]

INJECT_PREFIXES = (
    "<recommended_plugins>",
    "<environment_context>",
    "# AGENTS.md",
    "<INSTRUCTIONS>",
    "<permissions",
    "<collaboration",
    "<apps_instructions>",
    "<skills_instructions>",
    "<manually_attached_skills>",
    "<skill>",
    "<system-reminder>",
    "<command-name>",
    "<command-message>",
    "<local-command",
    "[Request interrupted",
    "Base directory for this skill:",
    "Caveat: The messages below",
    "This session is being continued",
    # Codex desktop / Grok context envelopes observed in production
    # ``first_prompt_preview`` values (2026-08-31 scan, PR #374).
    "<app-context>",
    "<system_instruction>",
    "<in-app-browser-context",
    "<goal_context>",
    "<user_instructions>",
    "<EXTERNAL SESSION",
    "<user_shell_command>",
    "<turn_aborted>",
    "<image ",
    "<multi_agent_mode>",
    "<user_info>",
)

# The vendor's own harness prompt: ``You are Grok 4.6 released by xAI``,
# ``You are `/root`, the primary agent``. 74% of prod
# ``first_prompt_preview`` values were these before ingest learned to skip
# them. Deliberately *not* every "You are …": a parent's brief (``You are a
# code reviewer. Review PR 12``) or a user prompt (``You are a Python
# expert. Fix the migration``) is a real subject.
_VENDOR_SYSTEM_RE = re.compile(
    r"^(?:you are\s+(?:grok|claude|codex|chatgpt|`?/root`?)\b|<\|)",
    re.I,
)
_MODE_TAG_RE = re.compile(r"^<\w+_mode>", re.I)
# ``<multi_agent_role>You are `/root`…`` is the same harness brief as a
# ``_mode`` tag. Subject text only: speaker extraction does not consult this,
# so recognizing it does not re-project stored turns.
_ROLE_TAG_RE = re.compile(r"^<\w+_role>", re.I)
_CODEX_INPUT_RE = re.compile(r"<input>(.*?)</input>", re.S | re.I)
# A *bare* control command. ``/review Check auth in PR 374`` carries a task
# and stays a subject; ``/clear`` alone does not.
_SLASH_CMD_RE = re.compile(
    r"^/(?:clear|compact|help|model|login|logout|memory|plan|review)\s*$",
    re.I,
)
# Agent-type labels that say nothing about what the session was for.
_GENERIC_NICKS = frozenset(
    {
        "general-purpose",
        "explore",
        "worker",
        "coder",
        "planner",
        "shell",
        "bash",
        "root",
        "/root",
        "`/root`",
        "grok",
        "claude",
        "codex",
    }
)

_SOURCE_THREAD_RE = re.compile(r"<source_thread_id>\s*([^<\s]+)\s*</source_thread_id>", re.I)
_ISSUE_FULL_RE = re.compile(r"\b([A-Za-z0-9_.-]+)/([A-Za-z0-9_.-]+)#(\d+)\b")
_ISSUE_HASH_RE = re.compile(
    r"(?:github\.com/|issues/)([A-Za-z0-9_.-]+)/([A-Za-z0-9_.-]+)/issues/(\d+)"
)
_BRANCH_ISSUE_RE = re.compile(r"(?:^|/)(?:issues?|sai|ticket)[-_/]?(\d+)\b", re.I)

# Harness notices about background work, written as ``type: "user"`` lines.
# Claude Code: ``<task-notification>`` (a background command, monitor or
# subagent finished or reported). Codex: ``<subagent_notification``. Matched
# only as the opening tag, so a person who quotes one mid-prompt stays human.
_TASK_NOTIFICATION_RE = re.compile(r"^<(?:task-notification|subagent_notification)(?:>|\s)")
# Newer Claude Code puts this preamble in front of a subagent's notification.
_SYSTEM_NOTIFICATION_PREAMBLE = "[SYSTEM NOTIFICATION - NOT USER INPUT]"


def _as_dict(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def inner_payload(payload: dict[str, Any]) -> dict[str, Any]:
    """Codex wraps fields in ``payload.payload``; Claude/Grok do not."""
    nested = payload.get("payload")
    return nested if isinstance(nested, dict) else payload


def prefer_atomic_session_id(*candidates: Any) -> str | None:
    """Return the first usable atomic chat id.

    Codex family ``session_id`` is *not* unique per child. Prefer ``id``.
    """
    for raw in candidates:
        if not isinstance(raw, str):
            continue
        value = raw.strip()
        if not value or len(value) > 255:
            continue
        if value.lower() in {"none", "null", "undefined", "unknown", "__none__"}:
            continue
        return value
    return None


def atomic_id_from_payload(payload: dict[str, Any], submitted: str | None = None) -> str | None:
    """Resolve the atomic chat id from a raw event payload."""
    inner = inner_payload(payload)
    meta = payload.get("session_meta") if isinstance(payload.get("session_meta"), dict) else {}
    info = payload.get("info") if isinstance(payload.get("info"), dict) else {}
    return prefer_atomic_session_id(
        submitted,
        inner.get("id"),
        payload.get("id"),
        payload.get("agentId"),
        payload.get("agent_id"),
        payload.get("child_session_id"),
        payload.get("subagent_id"),
        payload.get("runId"),
        payload.get("run_id"),
        inner.get("agentId"),
        meta.get("id"),
        info.get("id"),
        # Family keys last — only if nothing atomic exists.
        payload.get("sessionId"),
        payload.get("session_id"),
        inner.get("sessionId"),
        inner.get("session_id"),
        meta.get("sessionId"),
        meta.get("session_id"),
    )


def family_id_from_payload(payload: dict[str, Any], atomic_id: str | None) -> str | None:
    inner = inner_payload(payload)
    fam = prefer_atomic_session_id(
        payload.get("sessionId"),
        payload.get("session_id"),
        inner.get("sessionId"),
        inner.get("session_id"),
        inner.get("parent_session_id"),
        payload.get("parent_session_id"),
        payload.get("teamName"),
    )
    if isinstance(fam, str) and fam.startswith("session-"):
        fam = fam.removeprefix("session-")
    return fam or atomic_id


def parent_id_from_payload(
    payload: dict[str, Any], atomic_id: str | None
) -> tuple[str | None, str]:
    """Return ``(parent_id, via)`` using the locked Codex resolution order."""
    inner = inner_payload(payload)
    text = first_user_text(payload)

    def _ok(value: Any) -> str | None:
        cid = prefer_atomic_session_id(value)
        if cid and cid != atomic_id:
            return cid
        return None

    if found := _ok(inner.get("parent_thread_id") or payload.get("parent_thread_id")):
        return found, "session_meta.parent_thread_id"
    if found := _ok(inner.get("forked_from_id") or payload.get("forked_from_id")):
        return found, "session_meta.forked_from_id"
    if found := _ok(payload.get("parentAgentId") or inner.get("parentAgentId")):
        return found, "claude.meta.parentAgentId"
    if found := _ok(inner.get("parent_session_id") or payload.get("parent_session_id")):
        return found, "parent_session_id"
    if payload.get("isSidechain") and (found := _ok(payload.get("sessionId"))):
        return found, "claude.isSidechain"
    source = inner.get("source") or payload.get("source")
    if isinstance(source, str) and source.startswith("{"):
        try:
            source = json.loads(source)
        except json.JSONDecodeError:
            source = None
    if isinstance(source, dict):
        sub = source.get("subagent")
        spawn = sub if isinstance(sub, dict) else {}
        thread_spawn = spawn.get("thread_spawn")
        if isinstance(thread_spawn, dict) and (found := _ok(thread_spawn.get("parent_thread_id"))):
            return found, "threads.source.thread_spawn"
    # Free text is the weakest evidence there is: a ``<source_thread_id>``
    # in a prompt can be a quoted fixture or a teammate's thread pasted in,
    # so it is only ever read off a non-assistant line, and the link it
    # makes is recorded as text (:data:`TEXT_PARENT_VIAS`): never a parent
    # the transcript lists fold a session under.
    if text and not _is_assistant_payload(payload):
        match = _SOURCE_THREAD_RE.search(text)
        if match and (found := _ok(match.group(1))):
            return found, "source_thread_id"
    return None, ""


#: Parent links that do not make a session a child: a ``<source_thread_id>``
#: read from free text, and a Codex user fork (``forked_from_id``), which is a
#: person continuing a conversation, not an agent launching one. The link is
#: kept (``parent_external_id`` / ``parent_via``, and as an edge) for search
#: families and Codex copy detection; the transcript lists and the session
#: tree ignore it (:mod:`neura.telemetry.session_lineage`).
TEXT_PARENT_VIAS: frozenset[str] = frozenset({"source_thread_id", "session_meta.forked_from_id"})


def is_lineage_via(via: str | None) -> bool:
    """A parent link that makes a session its parent's child.

    ``None`` (a link stored before provenance was recorded, with no edge to
    recover it from) counts as one: that was the only reading there was.
    """
    return via not in TEXT_PARENT_VIAS


_KIND_RANK: dict[SessionKind, int] = {
    "human_root": 0,
    "spawned_subagent": 1,
    "workflow_agent": 2,
    "workflow_run": 3,
}


#: External-id prefix of a Claude workflow run. The code-telemetry daemon
#: ingests ``~/.claude/projects/<proj>/<session>/subagents/workflows/wf_<id>/``
#: (``journal.jsonl``, ``state.json``, ``wf_<id>.json``) as one session whose
#: external id is ``wf_<id>`` (``internal/sources/sources.go`` ``SessionID``).
#: The ``agent-<id>.jsonl`` transcripts in the same directory are their own
#: sessions, named by the agent id, and are not covered by this prefix.
CLAUDE_WORKFLOW_RUN_PREFIX = "wf_"

#: ``type`` of a Claude workflow ``journal.jsonl`` line that names the agent it
#: is about. ``launched`` lines carry nothing but their type, so only the
#: external-id rule recognises them.
_WORKFLOW_JOURNAL_AGENT_TYPES = frozenset({"started", "result", "failed"})
#: Keys every Claude transcript line carries and no journal line does.
_TRANSCRIPT_LINE_KEYS = ("message", "sessionId", "uuid")


def session_kind_from_external_id(tool: str | None, external_id: str | None) -> SessionKind | None:
    """The kind an external session id alone proves, else ``None``.

    A Claude session named ``wf_<id>`` is a workflow run's record (its
    journal, state and summary files), never a conversation: no line in it
    says so (journal lines are ``{"type": "started", "key", "agentId"}``), so
    the content rules below would leave it ``human_root``. Other tools are not
    covered: a Grok ``wf_`` directory carries its ``run_id`` in ``state.json``.
    """
    if (
        tool == "claude"
        and isinstance(external_id, str)
        and external_id.startswith(CLAUDE_WORKFLOW_RUN_PREFIX)
    ):
        return "workflow_run"
    return None


def claude_workflow_run_sql(tool: str, external_id: str) -> str:
    """SQL twin of :func:`session_kind_from_external_id` for trusted column refs.

    ``starts_with`` rather than ``LIKE``: no ``_`` wildcard to escape and no
    ``%`` for a ``%s``-placeholder driver to trip on.
    """
    return f"({tool} = 'claude' AND starts_with({external_id}, '{CLAUDE_WORKFLOW_RUN_PREFIX}'))"


def is_workflow_journal_line(payload: dict[str, Any]) -> bool:
    """A Claude workflow ``journal.jsonl`` line about one of its agents.

    ``{"type": "started" | "result" | "failed", "key": "v2:…", "agentId": …}``
    (``started`` may add ``label`` / ``phase``, ``result`` the agent's
    answer). A transcript line always carries ``message`` / ``sessionId`` /
    ``uuid``; a journal line never does.
    """
    if payload.get("type") not in _WORKFLOW_JOURNAL_AGENT_TYPES:
        return False
    key, agent = payload.get("key"), payload.get("agentId")
    if not (isinstance(key, str) and key and isinstance(agent, str) and agent):
        return False
    return not any(k in payload for k in _TRANSCRIPT_LINE_KEYS)


def codex_agent_source(payload: dict[str, Any]) -> bool:
    """A Codex ``session_meta.source`` naming an agent, not a person, as the starter.

    Codex writes a string for a person's session (``cli``, ``vscode``,
    ``exec``) and an object for one Codex itself started: ``{"subagent":
    {"thread_spawn": ...}}`` / ``{"subagent": "review"}`` / ``{"subagent":
    "compact"}`` / ``{"subagent": {"other": "guardian"}}``, and
    ``{"internal": "guardian"}`` / ``{"internal": "memory_consolidation"}``.
    Only a ``session_meta`` line carries it.
    """
    if payload.get("type") not in (None, "session_meta"):
        return False
    inner = inner_payload(payload)
    source = inner.get("source")
    if isinstance(source, str) and source.startswith("{"):
        try:
            source = json.loads(source)
        except json.JSONDecodeError:
            return False
    return isinstance(source, dict) and bool({"subagent", "internal"} & set(source))


def session_kind_from_payload(payload: dict[str, Any]) -> SessionKind:
    """Session-level kind only. Per-line ``isSidechain`` / ``agentId`` on a
    parent transcript must not re-kind the whole session.
    """
    inner = inner_payload(payload)
    thread_source = inner.get("thread_source") or payload.get("thread_source")
    if payload.get("kind") in ("human_root", "spawned_subagent", "workflow_run", "workflow_agent"):
        return payload["kind"]  # type: ignore[return-value]
    if is_workflow_journal_line(payload):
        return "workflow_run"
    session_kind = payload.get("session_kind") or inner.get("session_kind")
    if session_kind == "subagent":
        return "spawned_subagent"
    if inner.get("workflow_id") or payload.get("workflow_id"):
        return "workflow_agent"
    run_id = payload.get("runId") or payload.get("run_id") or inner.get("run_id")
    if payload.get("workflowProgress") is not None or (
        isinstance(run_id, str) and run_id.startswith("wf_")
    ):
        return "workflow_run"
    state = payload.get("state") if isinstance(payload.get("state"), dict) else {}
    state_run = state.get("run_id")
    if isinstance(state_run, str) and state_run.startswith("wf_"):
        return "workflow_run"
    if str(payload.get("id") or inner.get("id") or "").startswith("wf_"):
        return "workflow_run"
    # Sidecar shapes — both parent and child ids, or Codex thread_source.
    if thread_source in ("subagent", "guardian_review"):
        return "spawned_subagent"
    if codex_agent_source(payload):
        return "spawned_subagent"
    if payload.get("parentAgentId") and payload.get("agentType"):
        return "spawned_subagent"
    if payload.get("parent_session_id") and payload.get("child_session_id"):
        return "spawned_subagent"
    return "human_root"


def stronger_kind(current: SessionKind | None, incoming: SessionKind) -> SessionKind:
    if current is None:
        return incoming
    if _KIND_RANK[incoming] > _KIND_RANK[current]:
        return incoming
    return current


def extract_cwd_git(payload: dict[str, Any]) -> dict[str, str | None]:
    """cwd, branch, repo_owner, repo_name from Claude, Codex, or Grok shapes."""
    inner = inner_payload(payload)
    cwd = _first_str(payload.get("cwd"), inner.get("cwd"))
    branch = _first_str(
        payload.get("gitBranch"),
        inner.get("gitBranch"),
        inner.get("branch"),
        payload.get("head_branch"),
    )
    git = inner.get("git") if isinstance(inner.get("git"), dict) else None
    if git is None and isinstance(payload.get("git"), dict):
        git = payload["git"]
    repo_url = None
    if git:
        repo_url = _first_str(git.get("repository_url"), git.get("url"))
        branch = branch or _first_str(git.get("branch"))
    remotes = payload.get("git_remotes") or inner.get("git_remotes")
    if not repo_url and isinstance(remotes, list) and remotes:
        first = remotes[0]
        repo_url = _first_str(first if not isinstance(first, dict) else first.get("url"))
    git_root = _first_str(
        payload.get("git_root_dir"),
        inner.get("git_root_dir"),
        payload.get("git_root"),
    )
    cwd = cwd or git_root
    owner, name = parse_github_repo_url(repo_url)
    # Provenance follows what actually parsed, not what was merely present.
    # A remote we reject (a filesystem path, a non-GitHub host) must not
    # claim ``git_remote``: that rank out-ranks the cwd heuristic in the
    # session upsert and would pin the row to a NULL repo forever.
    repo_source: str | None = "git_remote" if name else None
    mcp_repo = _first_str(inner.get("repo"), payload.get("repo"))
    if not owner and mcp_repo and "/" in mcp_repo:
        owner, name = parse_github_repo_slug(mcp_repo)
        if not name:
            # Some clients put a full URL in the MCP ``repo`` field. That
            # path is host-checked, so it is safe to fall back to.
            owner, name = parse_github_repo_url(mcp_repo)
        if name:
            repo_source = "mcp"
    return {
        "cwd": cwd,
        "branch": branch,
        "repo_owner": owner,
        "repo_name": name,
        "repo_url": repo_url,
        "git_root": git_root,
        "repo_source": repo_source,
    }


def parse_github_repo_url(url: str | None) -> tuple[str | None, str | None]:
    """Return ``(owner, name)`` for a **GitHub** remote, else ``(None, None)``.

    Host-checked on purpose. This value is stamped with
    ``repo_source='git_remote'``, which out-ranks the cwd heuristic in the
    session upsert — so anything this function returns *overwrites* a
    correct cwd-derived repo. Before the host check it happily took the
    first two segments of whatever it was handed: a filesystem path used
    as a git remote (``/home/dev/code/neura-frontend``) came back as
    ``("home", "dev")`` and clobbered the real repo on ~89% of some
    sessions, and a GitLab/Bitbucket remote got stamped as if it were
    GitHub.

    Accepted shapes:

    * ``https://github.com/<owner>/<repo>[.git]`` (any scheme, optional
      ``user@`` / port, ``www.github.com`` too)
    * ``git@github.com:<owner>/<repo>[.git]`` (scp form)
    * ``github.com/<owner>/<repo>`` (schemeless)

    Rejected: anything starting with ``/`` or ``file://`` (a path, not a
    remote), any host that is not ``github.com``, and — deliberately — a
    bare ``<owner>/<repo>`` with no host at all. Git happily takes a
    *relative* path as a remote (``git clone ../neura-frontend``,
    ``repos/project.git``), and by shape those are indistinguishable from
    a slug: accepting them here re-opened the exact bug the host check
    closed, just with ``..`` / ``repos`` in place of ``home``. The MCP
    ``repo`` field, which really is a slug, goes through
    :func:`parse_github_repo_slug` instead.
    """
    if not url or not isinstance(url, str):
        return None, None
    raw = url.strip().removesuffix(".git")
    if not raw:
        return None, None
    # A filesystem path is not a remote, however it got into the field.
    if raw.startswith("/") or raw.lower().startswith("file://"):
        return None, None
    if raw.startswith("git@") or ("://" not in raw and ":" in raw and "/" in raw):
        # scp form: ``[user@]github.com:Owner/repo``
        host, _, rest = raw.partition(":")
        host = host.rpartition("@")[2]
        if not _is_github_host(host):
            return None, None
        parts = [p for p in rest.split("/") if p]
        if len(parts) >= 2:
            return parts[0], parts[1]
        return None, None
    parsed = urlparse(raw if "://" in raw else f"https://{raw}")
    if not _is_github_host(parsed.hostname):
        return None, None
    parts = [p for p in parsed.path.split("/") if p]
    if len(parts) >= 2:
        return parts[0], parts[1]
    return None, None


_REPO_SLUG_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*/[A-Za-z0-9][A-Za-z0-9._-]*$")


def parse_github_repo_slug(slug: str | None) -> tuple[str | None, str | None]:
    """Return ``(owner, name)`` for a bare ``owner/repo`` GitHub slug.

    Split out of :func:`parse_github_repo_url` on purpose. Only one field
    in the daemon protocol is known to carry a slug — the MCP ``repo``
    key — and only that field may be parsed without a host to check. A
    git *remote* that happens to have two segments is a relative
    filesystem path (``../neura-frontend``, ``repos/project.git``),
    not a slug, and must not mint ``repo_source='git_remote'``.

    Both segments must start alphanumeric, so ``.``/``..`` path segments
    are rejected outright.
    """
    if not slug or not isinstance(slug, str):
        return None, None
    raw = slug.strip().removesuffix(".git")
    if not _REPO_SLUG_RE.match(raw):
        return None, None
    owner, _, name = raw.partition("/")
    return owner, name


def _is_github_host(host: str | None) -> bool:
    """True only for ``github.com`` (and its ``www.`` alias)."""
    if not host:
        return False
    normalized = host.strip().lower().rstrip(".")
    return normalized in ("github.com", "www.github.com")


def github_issue_from_text(
    text: str | None,
    *,
    repo_owner: str | None = None,
    repo_name: str | None = None,
    branch: str | None = None,
) -> str | None:
    """Parse ``owner/repo#n`` only. Never invent a repo."""
    blob = " ".join(x for x in (text, branch) if x)
    if not blob:
        return None
    if match := _ISSUE_FULL_RE.search(blob):
        return f"{match.group(1)}/{match.group(2)}#{match.group(3)}"
    if match := _ISSUE_HASH_RE.search(blob):
        return f"{match.group(1)}/{match.group(2)}#{match.group(3)}"
    if repo_owner and repo_name:
        if match := re.search(r"(?:^|[\s(])#(\d+)\b", blob):
            return f"{repo_owner}/{repo_name}#{match.group(1)}"
        if branch and (match := _BRANCH_ISSUE_RE.search(branch)):
            return f"{repo_owner}/{repo_name}#{match.group(1)}"
    return None


def first_user_text(payload: dict[str, Any]) -> str:
    inner = inner_payload(payload)
    for candidate in (
        payload.get("message"),
        inner.get("message"),
        inner.get("text"),
        payload.get("content"),
        inner.get("content"),
        payload.get("first_user_message"),
        payload.get("title"),
    ):
        text = _coerce_text(candidate)
        if text:
            return text
    msg = payload.get("message")
    if isinstance(msg, dict):
        text = _coerce_text(msg.get("content"))
        if text:
            return text
    return ""


def _coerce_text(value: Any) -> str:
    if isinstance(value, str) and value.strip():
        return value
    if isinstance(value, list):
        for block in value:
            if isinstance(block, str) and block.strip():
                return block
            if isinstance(block, dict):
                if block.get("type") == "tool_result":
                    return ""
                if block.get("text"):
                    return str(block["text"])
    return ""


def is_task_notification(payload: dict[str, Any], text: str | None = None) -> bool:
    """True when a user-role line is a harness notice about background work.

    Structured first: Claude Code 2.1.28x+ stamps each line's ``origin``, and
    ``origin.kind == "task-notification"`` is the answer. Any other ``kind``
    (``human``, ``peer``) is the answer too, so a person who pastes a
    notification at the top of a prompt stays a person. Textual only for lines
    with no ``origin`` (older transcripts, Codex): the text opens with
    ``<task-notification>`` or Codex's ``<subagent_notification``, optionally
    behind the ``[SYSTEM NOTIFICATION - NOT USER INPUT]`` preamble. ``text`` is
    the caller's :func:`first_user_text`, when it already has it.

    ``turnOrigin == "task_notification"`` is deliberately NOT a signal: it is a
    property of the whole turn a notification started, so the compaction
    summary or any other line written during that turn carries it as well.

    A line with no text (a ``tool_result`` carrier) is never one, whatever it
    is stamped with: its speaker stays ``tool_result``.
    """
    body = (first_user_text(payload) if text is None else text).lstrip()
    if not body:
        return False
    inner = inner_payload(payload)
    for source in (payload, inner):
        origin = source.get("origin")
        if isinstance(origin, dict) and origin.get("kind"):
            return origin.get("kind") == "task-notification"
    if body.startswith(_SYSTEM_NOTIFICATION_PREAMBLE):
        rest = body[len(_SYSTEM_NOTIFICATION_PREAMBLE) :]
        return "<task-notification>" in rest or "<subagent_notification" in rest
    return bool(_TASK_NOTIFICATION_RE.match(body))


_CHILD_KINDS = frozenset({"spawned_subagent", "workflow_agent", "workflow_run"})
_SYSTEM_REMINDER_RE = re.compile(r"<system-reminder\b[^>]*>.*?</system-reminder>", re.S | re.I)
_ANOTHER_SESSION_PREFIX = "another claude session sent a message"
# Briefs that are not a person's, on any session. "You are …" is not in
# this list: a person opens with "you are wrong" often enough that only a
# child session may treat that shape as a spawn.
_BRIEF_PREFIXES = (
    "your task is",
    "<subagent",
    "the following is the codex agent history",
)


def _origin_kind(payload: dict[str, Any], inner: dict[str, Any]) -> str | None:
    for source in (payload, inner):
        origin = source.get("origin")
        if isinstance(origin, dict):
            kind = origin.get("kind")
            if isinstance(kind, str) and kind.strip():
                return kind.strip().lower()
    return None


def _flag_true(value: Any) -> bool:
    return value is True or (isinstance(value, str) and value.strip().lower() == "true")


def _line_from_subagent(payload: dict[str, Any], inner: dict[str, Any]) -> bool:
    """A parent-transcript echo of a subagent, not the parent's own prompt."""
    if _flag_true(payload.get("isSidechain")) or _flag_true(inner.get("isSidechain")):
        return True
    return bool(payload.get("agentId") or inner.get("agentId"))


def _starts_injected(text: str) -> bool:
    return text.startswith(INJECT_PREFIXES) or text.startswith(("/clear", "/compact", "/help"))


def classify_speaker(
    payload: dict[str, Any],
    *,
    kind: SessionKind | None = None,
    agent_driven: bool = False,
) -> Speaker:
    """Who produced a user-role line.

    A person is ``userType`` ``external`` / ``human`` on a session a person
    is steering, or ``origin.kind == "human"`` anywhere. The opening line of
    a subagent, workflow, or sidechain is the spawning agent's brief. Claude
    stamps that line ``userType: "external"`` too, so the type alone is not
    enough, and the brief rarely starts with "You are".
    """
    inner = inner_payload(payload)
    if payload.get("synthetic_reason") or inner.get("synthetic_reason"):
        return "injected"
    text = first_user_text(payload).lstrip()
    # Before ``isMeta``: Claude marks a subagent's notification ``isMeta``,
    # and "injected" would hide what it is. Before the ``userType`` fallthrough:
    # these lines carry ``userType: "external"`` exactly like a person.
    if is_task_notification(payload, text):
        return "task_notification"
    if payload.get("isMeta") is True:
        return "injected"
    if not text:
        content = payload.get("message")
        if isinstance(content, dict) and isinstance(content.get("content"), list):
            for block in content["content"]:
                if isinstance(block, dict) and block.get("type") == "tool_result":
                    return "tool_result"
        return "system"
    if "<teammate-message" in text or payload.get("userType") == "teammate":
        return "teammate"
    if _origin_kind(payload, inner) == "peer" or text.lower().startswith("<agent-message"):
        return "parent_agent"
    if "<codex_delegation>" in text or "<source_thread_id>" in text:
        return "parent_agent"
    # Claude prepends a reminder to real prompts. A reminder-only line stays
    # injected. A reminder wrapped around a subagent's task is the brief.
    visible = _SYSTEM_REMINDER_RE.sub("", text).strip()
    raw_injected = _starts_injected(text)
    visible_injected = bool(visible) and _starts_injected(visible)
    if raw_injected and (not visible or visible_injected):
        return "injected"
    body = visible or text
    lowered = body.lower()
    if lowered.startswith(_ANOTHER_SESSION_PREFIX) or lowered.startswith(_BRIEF_PREFIXES):
        return "parent_agent"
    child = (
        agent_driven
        or kind in _CHILD_KINDS
        or _line_from_subagent(payload, inner)
    )
    if child and _origin_kind(payload, inner) != "human":
        return "parent_agent"
    if raw_injected:
        return "injected"
    # Empty userType (Grok / Cursor / Codex, and some Claude lines) is
    # unknown — never default to human. Claude humans arrive as
    # userType=external (or the explicit "human" label).
    user_type = (payload.get("userType") or inner.get("userType") or "").strip().lower()
    if user_type in {"external", "human"}:
        return "human"
    if not user_type:
        return "unknown"
    return "system"


#: Longest stored ``first_prompt_preview`` (the session subject).
SUBJECT_PREVIEW_CHARS = 180
#: Raw characters past the cut the redactor reads before :func:`preview` cuts.
PREVIEW_REDACT_LOOKAHEAD_CHARS = 4096


def preview(text: str | None, n: int = SUBJECT_PREVIEW_CHARS) -> str:
    """``text`` on one line, at most ``n`` characters, secrets redacted.

    Redacted BEFORE the cut: the subject is shown to the whole team, and a
    token clipped at the cut is too short for its pattern, so redacting the
    stored preview later would leak its prefix. The redactor reads a bounded
    head of the raw text (stepped back to whitespace so that edge does not
    split a token either); the whitespace is collapsed after redaction,
    because line structure is what some rules key on.
    """
    if not text:
        return ""
    return " ".join(redact_head(text, n, PREVIEW_REDACT_LOOKAHEAD_CHARS).split())[:n]


def trim_cut_subject(stored: str | None) -> str | None:
    """Drop the word a stored, already-cut subject may end inside.

    Rows ingested before :func:`preview` redacted first were cut raw at
    :data:`SUBJECT_PREVIEW_CHARS`; a secret straddling that cut is too short
    for its pattern, so its prefix would survive read-time redaction. A
    preview at the cut length loses its last (possibly partial) word.
    """
    if not stored or len(stored) < SUBJECT_PREVIEW_CHARS:
        return stored
    cut = stored.rstrip().rfind(" ")
    if cut > 0:
        return stored[:cut].rstrip() + "…"
    # No word to drop back to — a URL, JWT or base64 blob cut mid-run: drop
    # the token run itself, or the whole subject when that is all it was.
    kept = drop_partial_token(stored).rstrip()
    return kept + "…" if kept else None


def looks_like_system_prompt(text: str | None) -> bool:
    """True when *text* is a vendor harness prompt, not a user subject."""
    if not text or not isinstance(text, str):
        return False
    trimmed = text.strip()
    if not trimmed:
        return False
    return bool(_MODE_TAG_RE.match(trimmed) or _VENDOR_SYSTEM_RE.match(trimmed))


def looks_like_noise_prompt(text: str | None) -> bool:
    """True when *text* should not be stored or shown as a session subject.

    Only *known* shapes are noise — vendor harness prompts, context
    envelopes, bare control commands. A human may well open with
    ``<div>Login</div> should be centered`` or ``You are wrong about…``.
    """
    if not text or not isinstance(text, str) or not text.strip():
        return True
    trimmed = text.lstrip()
    if looks_like_system_prompt(trimmed) or _ROLE_TAG_RE.match(trimmed):
        return True
    if trimmed.startswith(INJECT_PREFIXES):
        return True
    # A background-task notice is never the session subject; this also hides
    # one already stored in ``first_prompt_preview`` (redacted, one line).
    if _TASK_NOTIFICATION_RE.match(trimmed) or trimmed.startswith(_SYSTEM_NOTIFICATION_PREAMBLE):
        return True
    return bool(_SLASH_CMD_RE.match(trimmed))


def usable_nick(nick: str | None) -> str | None:
    """Return a short display nick, or ``None`` for generic agent-type labels."""
    if not nick or not isinstance(nick, str):
        return None
    trimmed = nick.strip()
    if not trimmed:
        return None
    low = trimmed.lower()
    if low in _GENERIC_NICKS or low.startswith(("agent-", "wf_")):
        return None
    if looks_like_noise_prompt(trimmed):
        return None
    return preview(trimmed, n=80) or None


def subject_preview_from_text(text: str | None) -> str | None:
    """Collapse a first user/system blob into a listable subject, or ``None``.

    A Codex delegation blob carries the real request in ``<input>…</input>``;
    that wins. Otherwise noise (system prompts, context envelopes, bare slash
    commands) yields ``None`` so a later real message can fill the
    first-wins ``first_prompt_preview`` column instead.
    """
    if not text or not isinstance(text, str):
        return None
    raw = text.strip()
    if not raw:
        return None
    # Only a Codex delegation envelope carries its request in ``<input>``; a
    # prompt that merely *mentions* ``<input>`` keeps its own text.
    is_delegation = "<codex_delegation>" in raw or "<source_thread_id>" in raw
    match = _CODEX_INPUT_RE.search(raw) if is_delegation else None
    if match:
        inner = " ".join(match.group(1).split())
        if inner and not looks_like_noise_prompt(inner):
            return preview(inner) or None
    if looks_like_noise_prompt(raw):
        return None
    return preview(raw) or None


def display_session_subject(
    *,
    first_prompt_preview: str | None,
    nick: str | None = None,
) -> str | None:
    """Read-time subject: hide stored noise, fall back to a useful nick.

    Rows ingested before the write-side fix still hold ``You are Grok…`` in
    ``first_prompt_preview``; this hides them without a backfill.
    """
    if first_prompt_preview:
        subject = subject_preview_from_text(first_prompt_preview)
        if subject:
            return subject
    return usable_nick(nick)


def _is_assistant_payload(payload: dict[str, Any]) -> bool:
    """An assistant turn is never the session subject.

    Once a vendor harness prompt is skipped, the next text in the batch can
    be the model's own reply; storing it would lock a wrong title into the
    first-write-wins column.
    """
    inner = inner_payload(payload)
    msg = payload.get("message")
    role = msg.get("role") if isinstance(msg, dict) else None
    return (
        payload.get("type") == "assistant"
        or role == "assistant"
        or inner.get("role") == "assistant"
        or inner.get("type") == "agent_message"
    )


def _first_str(*values: Any) -> str | None:
    for value in values:
        if isinstance(value, str) and value.strip():
            return value.strip()
    return None


def nick_from_payload(payload: dict[str, Any]) -> str | None:
    inner = inner_payload(payload)
    return _first_str(
        inner.get("agent_nickname"),
        payload.get("agent_nickname"),
        payload.get("description"),
        payload.get("name"),
        payload.get("workflowName"),
        payload.get("agentType"),
        payload.get("agentId"),
        inner.get("agent_id"),
        payload.get("subagent_type"),
    )


def originator_from_payload(payload: dict[str, Any]) -> str | None:
    inner = inner_payload(payload)
    return _first_str(
        inner.get("originator"),
        payload.get("originator"),
        inner.get("source"),
        payload.get("source"),
    )


def agent_path_from_payload(payload: dict[str, Any]) -> str | None:
    inner = inner_payload(payload)
    return _first_str(inner.get("agent_path"), payload.get("agent_path"))


def session_identity_from_payloads(
    payloads: list[dict[str, Any]],
    *,
    atomic_id: str,
    tool: str | None = None,
) -> dict[str, Any]:
    """First-wins merge of identity fields across a batch of raw payloads.

    ``kind`` is the strongest of what the external id proves
    (:func:`session_kind_from_external_id`, needs ``tool``) and what any
    payload says (:func:`session_kind_from_payload`), ranked by
    :func:`stronger_kind` — so the id can only raise it.
    """
    first_user_payload: dict[str, Any] | None = None
    ident: dict[str, Any] = {
        "family_id": None,
        "parent_external_id": None,
        # How the parent was read (``parent_id_from_payload``'s ``via``).
        "parent_via": None,
        "kind": session_kind_from_external_id(tool, atomic_id),
        "nick": None,
        "agent_path": None,
        "originator": None,
        "cwd": None,
        "branch": None,
        "repo_owner": None,
        "repo_name": None,
        "github_issue": None,
        "first_speaker": None,
        "first_prompt_preview": None,
        "workflow_id": None,
        "repo_source": None,
        "git_root": None,
    }
    for payload in payloads:
        if not isinstance(payload, dict):
            continue
        ident["kind"] = stronger_kind(ident["kind"], session_kind_from_payload(payload))
        if ident["family_id"] is None:
            ident["family_id"] = family_id_from_payload(payload, atomic_id)
        # First parent wins, except that a structural link (a vendor's own
        # parent field) replaces a text or fork one met earlier in the batch.
        if ident["parent_external_id"] is None or not is_lineage_via(ident["parent_via"]):
            parent, via = parent_id_from_payload(payload, atomic_id)
            if parent and (ident["parent_external_id"] is None or is_lineage_via(via)):
                ident["parent_external_id"] = parent
                ident["parent_via"] = via
        if ident["nick"] is None:
            ident["nick"] = nick_from_payload(payload)
        if ident["agent_path"] is None:
            ident["agent_path"] = agent_path_from_payload(payload)
        if ident["originator"] is None:
            orig = originator_from_payload(payload)
            if orig and not orig.startswith("{"):
                ident["originator"] = orig
        git = extract_cwd_git(payload)
        for key in ("cwd", "branch", "repo_owner", "repo_name", "git_root"):
            if ident[key] is None:
                ident[key] = git.get(key)
        if ident["repo_source"] is None and git.get("repo_source"):
            ident["repo_source"] = git.get("repo_source")
        elif ident["repo_source"] != "git_remote" and git.get("repo_source") == "git_remote":
            ident["repo_source"] = "git_remote"
            if git.get("repo_owner"):
                ident["repo_owner"] = git["repo_owner"]
            if git.get("repo_name"):
                ident["repo_name"] = git["repo_name"]
        text = first_user_text(payload)
        if text and ident["first_prompt_preview"] is None and not _is_assistant_payload(payload):
            speaker = classify_speaker(payload, kind=ident["kind"])
            # first_speaker CHECK is not widened in this slice — only
            # persist values the 008 constraint already accepts. A vendor
            # harness prompt or context envelope is skipped so a later real
            # prompt can fill the first-write-wins column.
            if speaker in {"human", "parent_agent", "unknown"}:
                subject = subject_preview_from_text(text)
                if subject:
                    if first_user_payload is None:
                        first_user_payload = payload
                    if speaker != "unknown":
                        ident["first_speaker"] = speaker
                    ident["first_prompt_preview"] = subject
        if ident["github_issue"] is None:
            ident["github_issue"] = github_issue_from_text(
                text,
                repo_owner=ident.get("repo_owner"),
                repo_name=ident.get("repo_name"),
                branch=ident.get("branch"),
            )
        wf = (
            payload.get("workflow_id")
            or inner_payload(payload).get("workflow_id")
            or payload.get("runId")
            or payload.get("run_id")
        )
        if ident["workflow_id"] is None and isinstance(wf, str):
            ident["workflow_id"] = wf
        state = payload.get("state") if isinstance(payload.get("state"), dict) else {}
        if ident["workflow_id"] is None and isinstance(state.get("run_id"), str):
            ident["workflow_id"] = state["run_id"]
    if ident["kind"] is None:
        ident["kind"] = "human_root" if not ident["parent_external_id"] else "spawned_subagent"
    if ident["family_id"] is None:
        ident["family_id"] = atomic_id
    # Kind and parent are often on a later line than the opening prompt.
    # Classifying that prompt in the loop above uses whatever was known
    # then, so a subagent's task lands as ``human`` when it arrives first.
    if first_user_payload is not None:
        from neura.telemetry.session_prompt import session_prompt_context

        driven = session_prompt_context(
            tool=tool or "",
            kind=ident["kind"],
            external_session_id=atomic_id,
            parent_external_id=ident.get("parent_external_id"),
            originator=ident.get("originator"),
        ).agent_driven
        final = classify_speaker(
            first_user_payload, kind=ident["kind"], agent_driven=driven
        )
        if final == "human":
            ident["first_speaker"] = "human"
        elif final == "parent_agent":
            ident["first_speaker"] = "parent_agent"
        elif ident["first_speaker"] == "human":
            ident["first_speaker"] = None
    return ident


def edges_from_payload(
    payload: dict[str, Any],
    *,
    atomic_id: str,
    tool: str,
) -> list[dict[str, str]]:
    """Edges implied by a single raw event. Sqlite edges are supplied separately."""
    parent, via = parent_id_from_payload(payload, atomic_id)
    if not parent:
        return []
    kind = session_kind_from_payload(payload)
    rel: EdgeRel
    if kind == "workflow_run":
        rel = "started_workflow"
    elif kind == "workflow_agent":
        rel = "workflow_spawned"
    elif payload.get("isSidechain"):
        rel = "sidechain"
    else:
        rel = "spawned_subagent"
    return [
        {
            "src_external_id": parent,
            "dst_external_id": atomic_id,
            "tool": tool,
            "rel": rel,
            "via": via,
            "label": nick_from_payload(payload) or "",
        }
    ]
