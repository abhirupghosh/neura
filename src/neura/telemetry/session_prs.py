"""Deterministic session -> PR / branch extraction (project 033, pipeline §1).

Pure functions, no I/O. :mod:`neura.telemetry.session_pr_derivation` feeds
them raw ``telemetry_events`` rows and writes the results to
``telemetry_session_prs`` / ``telemetry_session_branches`` (telemetry
migration 019).

Three signals:

* **PR URLs** (``source='url'``) — ``https://github.com/<o>/<r>/pull/<n>``
  found in tool output, tool calls and prompts, across Claude
  (``tool_use`` / ``tool_result`` blocks), Codex (``function_call`` /
  ``function_call_output`` / ``exec_command_*``) and Grok (``tool_calls`` /
  flat ``tool_call`` / ``tool_result`` events). Each mention is graded:

  ============  ==========  ====================================================
  confidence    evidence    meaning
  ============  ==========  ====================================================
  ``high``      ``gh_pr_create``           URL printed by ``gh pr create``
  ``high``      ``mcp_create_pull_request`` output of a create-PR MCP tool
  ``high``      ``gh_pr_create_existing``  ``gh pr create`` refused: "a pull
                                           request for branch ... already
                                           exists: <url>" (the branch's PR)
  ``high``      ``git_push_existing_pr``   ``git push`` remote hint "View pull
                                           request for <branch>: <url>"
  ``medium``    ``tool_output``            any other URL in tool output / input
  ``low``       ``prompt``                 URL only in a user prompt
  ============  ==========  ====================================================

  A URL the human pasted into a prompt *before* a ``gh pr create`` printed
  it is never graded as created (it is ``tool_output``): the agent did not
  make that PR in this session.

* **Branches** — every branch the session was on: the per-event
  ``gitBranch`` / ``git.branch`` fields (same precedence as
  :func:`neura.telemetry.chat_network.extract_cwd_git`, see
  :data:`EVENT_BRANCH_SQL`) plus branches created by ``git checkout -b`` /
  ``switch -c`` / ``worktree add -b`` commands and the branch named in a
  ``git push`` "Create a pull request for '<b>'" hint.

* **Branch candidates** (``source='branch'``) — a session branch equal to a
  ``github_prs.head_branch`` in the session's repo whose lifetime overlaps the
  session (:func:`match_branch_prs`). Long-lived branches
  (:data:`PROTECTED_BRANCHES`) never link.
"""

from __future__ import annotations

import json
import re
import shlex
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any, Literal

from neura.telemetry.chat_network import extract_cwd_git
from neura.telemetry.prompt_classifier import extract_user_text

Confidence = Literal["high", "medium", "low"]
PartKind = Literal["call", "result", "prompt"]

CONFIDENCE_RANK: dict[str, int] = {"low": 1, "medium": 2, "high": 3}

PROTECTED_BRANCHES = frozenset(
    {"main", "master", "develop", "development", "dev", "staging", "production", "trunk", "HEAD"}
)
_PROTECTED_LOWER = frozenset(b.lower() for b in PROTECTED_BRANCHES)

# ``owner`` follows GitHub's login rules; ``repo`` allows dots. ``pull/new/<b>``
# (the push hint for a branch *without* a PR) never matches because the
# number group requires digits right after ``pull/``.
PR_URL_RE = re.compile(
    r"https?://(?:www\.)?github\.com/([A-Za-z0-9](?:[A-Za-z0-9-]{0,38}))/"
    r"([A-Za-z0-9._-]{1,100})/pull/(\d{1,9})(?!\d)"
)
_GH_PR_CREATE_RE = re.compile(r"\bgh\s+pr\s+create\b")
_GIT_PUSH_RE = re.compile(r"\bgit\b[^\n;&|]*\bpush\b")
_CREATE_PR_TOOL_RE = re.compile(r"create_pull_request|create_pr\b|createPullRequest", re.I)
_ALREADY_EXISTS_RE = re.compile(r"already exists", re.I)
_VIEW_PR_HINT_RE = re.compile(r"View pull request for", re.I)
_PULL_NEW_RE = re.compile(
    r"github\.com/[A-Za-z0-9-]+/[A-Za-z0-9._-]+/pull/new/([^\s'\"<>)\]]+)", re.I
)
# Cheap pre-filter for commands worth tokenizing.
_BRANCH_CMD_HINT_RE = re.compile(r"\bgit\b.*\b(checkout|switch|worktree)\b", re.S)
_CMD_SPLIT_RE = re.compile(r"&&|\|\||;|\n|\|")
_GIT_GLOBAL_OPTS_WITH_ARG = frozenset({"-C", "-c", "--git-dir", "--work-tree", "--namespace"})

_CLAUDE_TOOL_OUTPUT_KEYS = ("content", "text", "output", "stdout", "stderr")
_CODEX_CALL_TYPES = frozenset(
    {"function_call", "local_shell_call", "custom_tool_call", "exec_command_begin"}
)
_CODEX_RESULT_TYPES = frozenset(
    {
        "function_call_output",
        "local_shell_call_output",
        "custom_tool_call_output",
        "exec_command_end",
        "mcp_tool_call_end",
    }
)

#: SQL mirror of the branch precedence in ``extract_cwd_git`` (``payload``
#: is a ``telemetry_events.payload`` column): Claude top-level
#: ``gitBranch``, Codex ``payload.gitBranch`` / ``payload.branch``, the
#: GitHub ``head_branch``, then ``git.branch`` (nested or top-level). Kept
#: next to :func:`event_branch` so the two change together;
#: ``tests/test_telemetry_session_prs.py`` pins the key list.
EVENT_BRANCH_KEYS: tuple[tuple[str, ...], ...] = (
    ("gitBranch",),
    ("payload", "gitBranch"),
    ("payload", "branch"),
    ("head_branch",),
    ("payload", "git", "branch"),
    ("git", "branch"),
)
EVENT_BRANCH_SQL = (
    "COALESCE("
    + ", ".join(
        "NULLIF(btrim(payload" + "".join(f"->'{k}'" for k in path[:-1]) + f"->>'{path[-1]}'), '')"
        for path in EVENT_BRANCH_KEYS
    )
    + ")"
)


# ---------------------------------------------------------------- models


@dataclass(frozen=True)
class PrRef:
    owner: str
    repo: str
    number: int

    @property
    def full_name(self) -> str:
        return f"{self.owner}/{self.repo}"


@dataclass(frozen=True)
class EventRow:
    """One raw event, as the derivation loads it."""

    provider: str
    event_type: str
    payload: Mapping[str, Any]
    ts: float
    seq: int


@dataclass(frozen=True)
class Part:
    """A provider-neutral piece of an event: a tool call, its output, or a prompt."""

    kind: PartKind
    text: str = ""
    call_id: str | None = None
    tool_name: str | None = None
    command: str | None = None


@dataclass
class PrLink:
    ref: PrRef
    source: str
    confidence: Confidence
    evidence: str
    first_seen_ts: float


@dataclass
class BranchSighting:
    branch: str
    first_seen_ts: float
    first_seq: int


@dataclass
class SessionExtraction:
    prs: list[PrLink] = field(default_factory=list)
    branches: list[BranchSighting] = field(default_factory=list)


# ---------------------------------------------------------------- text helpers


def find_pr_urls(text: str | None) -> list[PrRef]:
    """Distinct PR refs in ``text``, in order of first appearance (repo lower-cased)."""
    if not text or "/pull/" not in text:
        return []
    seen: dict[PrRef, None] = {}
    for m in PR_URL_RE.finditer(text):
        repo = m.group(2)
        if repo.endswith(".git"):
            repo = repo[:-4]
        seen.setdefault(PrRef(m.group(1).lower(), repo.lower(), int(m.group(3))), None)
    return list(seen)


def _as_text(value: Any) -> str:
    """Flatten a tool output (str, block list, dict) into searchable text."""
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    if isinstance(value, list):
        return "\n".join(_as_text(v) for v in value)
    if isinstance(value, dict):
        for key in ("text", "content", "output", "aggregated_output", "stdout"):
            if key in value:
                rest = _as_text(value.get(key))
                if rest:
                    return rest
        return json.dumps(value, default=str)
    return str(value)


def _command_from_args(args: Any) -> str | None:
    if isinstance(args, str):
        try:
            decoded = json.loads(args)
        except (json.JSONDecodeError, ValueError):
            return args or None
        args = decoded
    if isinstance(args, dict):
        for key in ("command", "cmd", "script"):
            value = args.get(key)
            if isinstance(value, list):
                return " ".join(str(v) for v in value)
            if isinstance(value, str) and value:
                return value
        return None
    if isinstance(args, list):
        return " ".join(str(v) for v in args)
    return None


def _args_text(args: Any) -> str:
    if args is None:
        return ""
    return args if isinstance(args, str) else json.dumps(args, default=str)


def _str(value: Any) -> str | None:
    return value if isinstance(value, str) and value else None


# ---------------------------------------------------------------- per-provider parts


def event_parts(provider: str, event_type: str, payload: Mapping[str, Any]) -> list[Part]:
    """Normalize one raw event into :class:`Part` s. Never raises on odd shapes."""
    if not isinstance(payload, Mapping):
        return []
    if provider == "codex":
        return _codex_parts(event_type, payload)
    if provider == "grok":
        return _grok_parts(event_type, payload)
    return _claude_parts(event_type, payload)


def _prompt_part(payload: Mapping[str, Any]) -> list[Part]:
    text, is_tool_result = extract_user_text(payload)
    return [] if is_tool_result or not text else [Part("prompt", text=text)]


def _claude_parts(event_type: str, payload: Mapping[str, Any]) -> list[Part]:
    parts: list[Part] = []
    message = payload.get("message")
    content = message.get("content") if isinstance(message, Mapping) else None
    if event_type == "assistant_message" and isinstance(content, list):
        for block in content:
            if isinstance(block, Mapping) and block.get("type") == "tool_use":
                args = block.get("input")
                parts.append(
                    Part(
                        "call",
                        text=_args_text(args),
                        call_id=_str(block.get("id")),
                        tool_name=_str(block.get("name")),
                        command=_command_from_args(args),
                    )
                )
    elif event_type == "user_message":
        if isinstance(content, list) and any(
            isinstance(b, Mapping) and b.get("type") == "tool_result" for b in content
        ):
            for block in content:
                if isinstance(block, Mapping) and block.get("type") == "tool_result":
                    parts.append(
                        Part(
                            "result",
                            text=_as_text(block.get("content")),
                            call_id=_str(block.get("tool_use_id")),
                        )
                    )
        else:
            parts.extend(_prompt_part(payload))
    elif event_type == "tool_call":  # flat ``{tool, args}`` fallback shape
        args = payload.get("args") if "args" in payload else payload.get("input")
        parts.append(
            Part(
                "call",
                text=_args_text(args),
                call_id=_str(payload.get("tool_use_id")) or _str(payload.get("id")),
                tool_name=_str(payload.get("tool")) or _str(payload.get("name")),
                command=_command_from_args(args),
            )
        )
    elif event_type == "tool_result":
        parts.append(_flat_result(payload))
    return parts


def _codex_parts(event_type: str, payload: Mapping[str, Any]) -> list[Part]:
    inner = payload.get("payload")
    if not isinstance(inner, Mapping):
        return [_flat_result(payload)] if event_type == "tool_result" else []
    inner_type = inner.get("type")
    call_id = _str(inner.get("call_id")) or _str(inner.get("id"))
    if inner_type in _CODEX_CALL_TYPES:
        args = inner.get("arguments")
        if args is None:
            args = inner.get("input")
        if args is None and isinstance(inner.get("action"), Mapping):
            args = inner["action"]
        if args is None:
            args = inner.get("command")
        return [
            Part(
                "call",
                text=_args_text(args),
                call_id=call_id,
                tool_name=_str(inner.get("name"))
                or ("exec_command" if inner_type == "exec_command_begin" else None),
                command=_command_from_args(args),
            )
        ]
    if inner_type in _CODEX_RESULT_TYPES:
        if inner_type == "exec_command_end":
            text = _as_text(
                inner.get("aggregated_output")
                or inner.get("formatted_output")
                or "\n".join(_as_text(inner.get(k)) for k in ("stdout", "stderr"))
            )
        elif inner_type == "mcp_tool_call_end":
            text = _as_text(inner.get("result"))
        else:
            text = _as_text(inner.get("output"))
        invocation = inner.get("invocation")
        tool_name = _str(invocation.get("tool")) if isinstance(invocation, Mapping) else None
        return [
            Part(
                "result",
                text=text,
                call_id=call_id,
                tool_name=tool_name,
                command=_command_from_args(inner.get("command")),
            )
        ]
    if event_type == "user_message" or (
        inner_type == "user_message" or (inner_type == "message" and inner.get("role") == "user")
    ):
        return _prompt_part(payload)
    return []


def _grok_parts(event_type: str, payload: Mapping[str, Any]) -> list[Part]:
    if event_type == "assistant_message":
        parts = []
        for call in payload.get("tool_calls") or []:
            if not isinstance(call, Mapping):
                continue
            fn = call.get("function") if isinstance(call.get("function"), Mapping) else call
            args = fn.get("arguments")
            parts.append(
                Part(
                    "call",
                    text=_args_text(args),
                    call_id=_str(call.get("id")) or _str(call.get("tool_call_id")),
                    tool_name=_str(fn.get("name")),
                    command=_command_from_args(args),
                )
            )
        return parts
    if event_type == "tool_call":
        args = payload.get("arguments")
        if args is None:
            args = payload.get("input")
        return [
            Part(
                "call",
                text=_args_text(args),
                call_id=_str(payload.get("tool_call_id")) or _str(payload.get("id")),
                tool_name=_str(payload.get("tool_name")) or _str(payload.get("name")),
                command=_command_from_args(args),
            )
        ]
    if event_type == "tool_result" or payload.get("role") == "tool":
        return [_flat_result(payload)]
    if event_type == "user_message":
        return _prompt_part(payload)
    return []


def _flat_result(payload: Mapping[str, Any]) -> Part:
    text = ""
    for key in _CLAUDE_TOOL_OUTPUT_KEYS:
        if payload.get(key):
            text = _as_text(payload.get(key))
            break
    call_id = None
    for key in ("tool_use_id", "tool_call_id", "call_id", "id"):
        call_id = _str(payload.get(key))
        if call_id:
            break
    return Part(
        "result",
        text=text,
        call_id=call_id,
        tool_name=_str(payload.get("tool_name")) or _str(payload.get("name")),
        command=_command_from_args(payload.get("command")),
    )


# ---------------------------------------------------------------- classification


def classify_output(
    text: str, *, command: str | None, tool_name: str | None
) -> list[tuple[PrRef, Confidence, str]]:
    """Grade every PR URL in one tool output by the command that produced it."""
    refs = find_pr_urls(text)
    if not refs:
        return []
    out: list[tuple[PrRef, Confidence, str]] = [(r, "medium", "tool_output") for r in refs]
    cmd = command or ""
    if _GH_PR_CREATE_RE.search(cmd):
        # ``gh`` prints the new PR's URL last; on refusal it names the
        # branch's existing PR after "already exists". Either way the last
        # URL is the one the command is about.
        evidence = "gh_pr_create_existing" if _ALREADY_EXISTS_RE.search(text) else "gh_pr_create"
        out[-1] = (refs[-1], "high", evidence)
    elif tool_name and _CREATE_PR_TOOL_RE.search(tool_name):
        out[-1] = (refs[-1], "high", "mcp_create_pull_request")
    elif _GIT_PUSH_RE.search(cmd) or _VIEW_PR_HINT_RE.search(text):
        hint = _VIEW_PR_HINT_RE.search(text)
        if hint is not None:
            after = set(find_pr_urls(text[hint.end() :]))
            out = [
                (r, "high", "git_push_existing_pr") if r in after else (r, c, e) for r, c, e in out
            ]
    return out


def branches_from_command(command: str | None) -> list[str]:
    """Branches a shell command creates: ``checkout -b|-B``, ``switch -c|-C|--create``,
    ``worktree add -b|-B``. Plain ``git checkout <x>`` is ignored — it is
    indistinguishable from a file checkout without the repo's refs."""
    if not command or not _BRANCH_CMD_HINT_RE.search(command):
        return []
    found: list[str] = []
    for segment in _CMD_SPLIT_RE.split(command):
        try:
            tokens = shlex.split(segment, posix=True)
        except ValueError:
            tokens = segment.split()
        if "git" not in tokens:
            continue
        i = tokens.index("git") + 1
        while i < len(tokens) and tokens[i].startswith("-"):
            opt = tokens[i]
            i += 2 if opt in _GIT_GLOBAL_OPTS_WITH_ARG else 1
        if i >= len(tokens):
            continue
        sub, rest = tokens[i], tokens[i + 1 :]
        flags: tuple[str, ...]
        if sub == "checkout":
            flags = ("-b", "-B")
        elif sub == "switch":
            flags = ("-c", "-C", "--create", "--force-create")
        elif sub == "worktree" and rest[:1] == ["add"]:
            flags = ("-b", "-B")
            rest = rest[1:]
        else:
            continue
        for j, tok in enumerate(rest):
            name: str | None = None
            if tok in flags and j + 1 < len(rest):
                name = rest[j + 1]
            elif tok.startswith("--create=") or tok.startswith("--force-create="):
                name = tok.split("=", 1)[1]
            if name and _valid_branch(name):
                found.append(name)
                break
    return found


def branches_from_output(text: str | None) -> list[str]:
    """The branch in a ``git push`` "Create a pull request for '<b>'" hint."""
    if not text or "/pull/new/" not in text:
        return []
    return [b for b in (m.group(1).rstrip(".,") for m in _PULL_NEW_RE.finditer(text)) if b]


def _valid_branch(name: str) -> bool:
    return bool(name) and not name.startswith("-") and "$" not in name and " " not in name


def event_branch(payload: Mapping[str, Any]) -> str | None:
    """The branch an event says the session is on (``extract_cwd_git`` rules)."""
    if not isinstance(payload, Mapping):
        return None
    return extract_cwd_git(dict(payload))["branch"]


# ---------------------------------------------------------------- session driver


class _Accumulator:
    def __init__(self) -> None:
        self.prs: dict[PrRef, PrLink] = {}
        self.branches: dict[str, BranchSighting] = {}
        self.prompt_refs: set[PrRef] = set()

    def pr(self, ref: PrRef, confidence: Confidence, evidence: str, ts: float) -> None:
        cur = self.prs.get(ref)
        if cur is None:
            self.prs[ref] = PrLink(ref, "url", confidence, evidence, ts)
            return
        cur.first_seen_ts = min(cur.first_seen_ts, ts)
        if CONFIDENCE_RANK[confidence] > CONFIDENCE_RANK[cur.confidence]:
            cur.confidence, cur.evidence = confidence, evidence

    def branch(self, name: str | None, ts: float, seq: int) -> None:
        if not name:
            return
        cur = self.branches.get(name)
        if cur is None:
            self.branches[name] = BranchSighting(name, ts, seq)
        elif (ts, seq) < (cur.first_seen_ts, cur.first_seq):
            cur.first_seen_ts, cur.first_seq = ts, seq


def extract_session(
    events: Iterable[EventRow],
    *,
    event_branches: Iterable[BranchSighting] = (),
) -> SessionExtraction:
    """Extract PR links and branch sightings from one session's events.

    ``events`` must be in ``(occurred_at, seq)`` order: the created-vs-
    mentioned rule depends on whether a URL appeared in a prompt *before*
    the command that printed it. ``event_branches`` are branch sightings
    already aggregated in SQL (:data:`EVENT_BRANCH_SQL`); they merge with
    the ones found in commands and push hints.
    """
    acc = _Accumulator()
    for b in event_branches:
        acc.branch(b.branch, b.first_seen_ts, b.first_seq)
    calls: dict[str, Part] = {}
    for ev in events:
        for part in event_parts(ev.provider, ev.event_type, ev.payload):
            if part.kind == "prompt":
                for ref in find_pr_urls(part.text):
                    acc.prompt_refs.add(ref)
                    acc.pr(ref, "low", "prompt", ev.ts)
                continue
            if part.kind == "call":
                if part.call_id:
                    calls[part.call_id] = part
                for name in branches_from_command(part.command):
                    acc.branch(name, ev.ts, ev.seq)
                for ref in find_pr_urls(part.text):
                    # A URL the agent passes *to* a tool (``gh pr view <url>``)
                    # is a mention, and only medium if it did not come from a prompt.
                    acc.pr(ref, "low" if ref in acc.prompt_refs else "medium", "tool_input", ev.ts)
                continue
            call = calls.get(part.call_id) if part.call_id else None
            command = part.command or (call.command if call else None)
            tool_name = part.tool_name or (call.tool_name if call else None)
            if part.command:
                for name in branches_from_command(part.command):
                    acc.branch(name, ev.ts, ev.seq)
            for name in branches_from_output(part.text):
                acc.branch(name, ev.ts, ev.seq)
            for ref, confidence, evidence in classify_output(
                part.text, command=command, tool_name=tool_name
            ):
                if evidence == "gh_pr_create" and ref in acc.prompt_refs:
                    confidence, evidence = "medium", "tool_output"
                acc.pr(ref, confidence, evidence, ev.ts)
    return SessionExtraction(
        prs=sorted(acc.prs.values(), key=lambda p: (p.first_seen_ts, p.ref.number)),
        branches=sorted(acc.branches.values(), key=lambda b: (b.first_seen_ts, b.first_seq)),
    )


# ---------------------------------------------------------------- branch -> PR matching


@dataclass(frozen=True)
class PrHead:
    """A ``github_prs`` row reduced to what branch matching needs."""

    repo_full_name: str
    pr_number: int
    head_branch: str
    created_at: datetime | None
    ended_at: datetime | None  # merged_at, else closed_at; None while open


@dataclass(frozen=True)
class SessionWindow:
    session_id: str
    repo_owner: str | None
    repo_name: str | None
    started_at: datetime | None
    last_event_at: datetime | None


#: A session may start on a branch this long before its PR is opened.
BRANCH_LEAD = timedelta(days=14)
#: ...and keep touching it this long after the PR merged/closed.
BRANCH_TRAIL = timedelta(days=1)


def linkable_branch(branch: str | None) -> bool:
    return bool(branch) and branch.lower() not in _PROTECTED_LOWER


def match_branch_prs(
    window: SessionWindow,
    branches: Sequence[BranchSighting],
    heads: Sequence[PrHead],
) -> list[PrLink]:
    """Branch-based candidate links for one session.

    A PR matches when its repo equals the session's repo (case-insensitive),
    its ``head_branch`` is one of the session's non-protected branches, and
    ``[created - BRANCH_LEAD, ended + BRANCH_TRAIL]`` overlaps the session's
    ``[started_at, last_event_at]``. One PR per branch → ``medium``; several
    (a reused branch name) → each ``low`` with ``;ambiguous`` in evidence.
    """
    if not window.repo_owner or not window.repo_name:
        return []
    repo = f"{window.repo_owner}/{window.repo_name}".lower()
    first_seen = {b.branch: b.first_seen_ts for b in branches if linkable_branch(b.branch)}
    if not first_seen:
        return []
    s_start = window.started_at
    s_end = window.last_event_at or window.started_at
    by_branch: dict[str, list[PrHead]] = {}
    for h in heads:
        if h.repo_full_name.lower() != repo or h.head_branch not in first_seen:
            continue
        if s_start is not None and h.ended_at is not None and h.ended_at + BRANCH_TRAIL < s_start:
            continue
        if s_end is not None and h.created_at is not None and h.created_at - BRANCH_LEAD > s_end:
            continue
        by_branch.setdefault(h.head_branch, []).append(h)
    links: list[PrLink] = []
    for branch, matched in sorted(by_branch.items()):
        ambiguous = len({h.pr_number for h in matched}) > 1
        for h in sorted(matched, key=lambda x: x.pr_number):
            owner, _, name = h.repo_full_name.lower().partition("/")
            links.append(
                PrLink(
                    PrRef(owner, name, h.pr_number),
                    "branch",
                    "low" if ambiguous else "medium",
                    f"head_branch={branch}" + (";ambiguous" if ambiguous else ""),
                    first_seen[branch],
                )
            )
    return links
