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
  ``high``      ``gh_pr_create``           URL printed by ``gh pr create``:
                                           the first URL after gh's "Creating
                                           pull request for ... in <o>/<r>"
                                           header, or the only URL when nothing
                                           else on the command line can print
                                           one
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
  make that PR in this session. Neither is a URL in a combined output
  (``gh pr create --fill && gh pr view 99``) that cannot be tied to the
  create step: every URL there stays ``medium``.

* **Branches** — every branch the session was on: the per-event
  ``gitBranch`` / ``git.branch`` fields (same precedence as
  :func:`neura.telemetry.chat_network.extract_cwd_git`, see
  :data:`EVENT_BRANCH_SQL`) plus branches created by ``git checkout -b`` /
  ``switch -c`` / ``worktree add -b`` commands *that succeeded* (a paired
  tool result with no error flag, no non-zero exit and no ``fatal:``), and
  the branch named in a ``git push`` "Create a pull request for '<b>'" hint.

  Every sighting carries the repo it was seen in (:class:`RepoResolver`):
  the command's ``-C`` / ``cd`` directory, else the tool's workdir or the
  event's cwd, resolved through the host's git-context roots (telemetry
  migration 017) or the session's own cwd. A directory that cannot be
  resolved leaves the repo unset, and such a sighting never links.

* **Branch candidates** (``source='branch'``) — a session branch equal to a
  ``github_prs.head_branch`` in the *sighting's* repo whose lifetime overlaps
  the session (:func:`match_branch_prs`). Long-lived branches
  (:data:`PROTECTED_BRANCHES`) never link.
"""

from __future__ import annotations

import json
import posixpath
import re
import shlex
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta
from typing import Any, Literal

from neura.telemetry.chat_network import extract_cwd_git
from neura.telemetry.git_context import RootIndex, path_under_root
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
#: ``git commit`` / ``cherry-pick`` / ``merge`` summary line: ``[main 1a2b3c4] message``,
#: ``[feat/x (root-commit) 1a2b3c4] …``, ``[detached HEAD 1a2b3c4] …``.
COMMIT_OUTPUT_RE = re.compile(
    r"^\[(?P<branch>detached HEAD|[^\s\]]+)(?: \(root-commit\))? (?P<sha>[0-9a-f]{7,40})\] ",
    re.M,
)
#: The same shape over ``payload::text`` (JSON-escaped, so not line-anchored). Postgres ARE.
COMMIT_OUTPUT_SQL_RE = r"\[(detached HEAD|[^] \t\"\\]+)( \(root-commit\))? [0-9a-f]{7,40}\] "
_CREATE_PR_TOOL_RE = re.compile(r"create_pull_request|create_pr\b|createPullRequest", re.I)
#: Postgres twin of :data:`_CREATE_PR_TOOL_RE` for the derivation's SQL
#: prefilter (``payload::text ~* ...``; ``\y`` is Postgres' word boundary).
#: ``tests/test_telemetry_session_prs.py`` pins the two to the same names.
CREATE_PR_TOOL_SQL_RE = r"create_pull_request|create_pr\y|createpullrequest"
_GH_CREATE_HEADER_RE = re.compile(
    r"Creating (?:draft )?pull request for \S+ into \S+ in ([A-Za-z0-9-]+)/([A-Za-z0-9._-]+)",
    re.I,
)
_ALREADY_EXISTS_RE = re.compile(r"already exists", re.I)
_VIEW_PR_HINT_RE = re.compile(r"View pull request for", re.I)
_PULL_NEW_RE = re.compile(
    r"github\.com/([A-Za-z0-9-]+)/([A-Za-z0-9._-]+)/pull/new/([^\s'\"<>)\]]+)", re.I
)
# Cheap pre-filter for commands worth tokenizing.
_BRANCH_CMD_HINT_RE = re.compile(r"\bgit\b.*\b(checkout|switch|worktree)\b", re.S)
_CMD_SPLIT_RE = re.compile(r"&&|\|\||;|\n|\|")
_GIT_GLOBAL_OPTS_WITH_ARG = frozenset({"-C", "-c", "--git-dir", "--work-tree", "--namespace"})
_SHELL_SEPARATORS = frozenset({";", "&&", "||", "|", "&", "|&", ";;"})
_HEREDOC_RE = re.compile(r"<<-?\s*(['\"]?)(\w+)\1[^\n]*\n.*?\n\s*\2(?=\s|$)", re.S)
#: Commands that cannot print a PR URL of their own next to ``gh pr create``.
_QUIET_COMMANDS = frozenset(
    {"cd", "pushd", "popd", "export", "set", "source", ".", "true", "sleep", "tee", "head", "tail"}
)
_QUIET_GIT_SUBCOMMANDS = frozenset(
    {"add", "commit", "push", "fetch", "pull", "checkout", "switch", "stash", "status", "rebase"}
)
#: Failure reported in a tool result's text (not every Codex / Grok shape has
#: a structured error flag or exit code).
_FAILED_OUTPUT_RE = re.compile(
    r"^\s*(?:fatal|error): |(?:exit code|exited with code)[:\s]+-?[1-9]\d*", re.I | re.M
)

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
#: Same for the cwd an event reports (``extract_cwd_git``'s ``cwd``).
EVENT_CWD_KEYS: tuple[tuple[str, ...], ...] = (
    ("cwd",),
    ("payload", "cwd"),
    ("git_root_dir",),
    ("payload", "git_root_dir"),
    ("git_root",),
)


def _coalesce_sql(paths: tuple[tuple[str, ...], ...]) -> str:
    return (
        "COALESCE("
        + ", ".join(
            "NULLIF(btrim(payload" + "".join(f"->'{k}'" for k in p[:-1]) + f"->>'{p[-1]}'), '')"
            for p in paths
        )
        + ")"
    )


EVENT_BRANCH_SQL = _coalesce_sql(EVENT_BRANCH_KEYS)
EVENT_CWD_SQL = _coalesce_sql(EVENT_CWD_KEYS)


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
    """A provider-neutral piece of an event: a tool call, its output, or a prompt.

    ``workdir`` is the directory a call says it runs in (Codex ``workdir``);
    ``failed`` is set on results that report an error or a non-zero exit.
    """

    kind: PartKind
    text: str = ""
    call_id: str | None = None
    tool_name: str | None = None
    command: str | None = None
    workdir: str | None = None
    failed: bool = False


@dataclass
class PrLink:
    ref: PrRef
    source: str
    confidence: Confidence
    evidence: str
    first_seen_ts: float


@dataclass
class BranchSighting:
    """A branch the session was on.

    ``repo`` is the lower-cased ``owner/name`` the branch was seen in, or
    None when it could not be resolved (then it never links). ``workdir``
    is the directory it was seen from, when known — kept for audit.
    """

    branch: str
    first_seen_ts: float
    first_seq: int
    repo: str | None = None
    workdir: str | None = None


@dataclass
class CommitSighting:
    """A commit the session made, from ``git commit`` output (``[branch abc1234] msg``).

    ``short_sha`` is lower-case and as abbreviated as git printed it (7+ hex);
    ``repo`` is resolved like a branch's (None when unresolved).
    """

    short_sha: str
    first_seen_ts: float
    repo: str | None = None
    branch: str | None = None


@dataclass
class SessionExtraction:
    prs: list[PrLink] = field(default_factory=list)
    branches: list[BranchSighting] = field(default_factory=list)
    commits: list[CommitSighting] = field(default_factory=list)


# ---------------------------------------------------------------- repo provenance


def _repo_key(owner: str | None, name: str | None) -> str | None:
    return f"{owner}/{name}".lower() if owner and name else None


@dataclass(frozen=True)
class RepoResolver:
    """Map the directory a branch was seen from to a repo.

    ``session_repo`` / ``session_cwd`` come from ``telemetry_sessions``;
    ``roots`` are the git-context roots of the session's host. A directory
    under a root takes that root's repo (None for a non-GitHub remote); else
    one under the session's cwd takes the session's repo; else it is
    unresolved. With no directory at all — or, when the session cwd is
    unknown, a directory the command did not explicitly choose — the branch
    is the session's own and takes the session's repo.
    """

    session_repo: str | None = None
    session_cwd: str | None = None
    roots: RootIndex | None = None

    @classmethod
    def for_session(
        cls,
        repo_owner: str | None,
        repo_name: str | None,
        cwd: str | None,
        roots: RootIndex | None = None,
    ) -> RepoResolver:
        base = cwd.rstrip("/") or cwd if cwd else None
        return cls(_repo_key(repo_owner, repo_name), base, roots)

    def resolve(self, workdir: str | None, *, explicit: bool) -> str | None:
        if workdir is None:
            return None if explicit else self.session_repo
        if self.roots:
            hit = self.roots.match(workdir)
            if hit is not None:
                return _repo_key(hit.repo_owner, hit.repo_name)
        if self.session_cwd:
            return self.session_repo if path_under_root(workdir, self.session_cwd) else None
        return None if explicit else self.session_repo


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


def _decode_args(args: Any) -> Any:
    if isinstance(args, str):
        try:
            return json.loads(args)
        except (json.JSONDecodeError, ValueError):
            return args
    return args


def _command_from_args(args: Any) -> str | None:
    args = _decode_args(args)
    if isinstance(args, str):
        return args or None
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


def _workdir_from_args(args: Any) -> str | None:
    args = _decode_args(args)
    if isinstance(args, dict):
        for key in ("workdir", "cwd", "working_directory"):
            value = _str(args.get(key))
            if value:
                return value
    return None


def _args_text(args: Any) -> str:
    if args is None:
        return ""
    return args if isinstance(args, str) else json.dumps(args, default=str)


def _str(value: Any) -> str | None:
    return value if isinstance(value, str) and value else None


def _exit_code_failed(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value != 0


def _result_failed(text: str, *, flags: Iterable[Any] = (), exit_code: Any = None) -> bool:
    """True when a tool result reports failure (flag, exit code, or its text)."""
    if any(f is True for f in flags) or _exit_code_failed(exit_code):
        return True
    decoded = _decode_args(text) if text[:1] == "{" else None
    if isinstance(decoded, dict):
        meta = decoded.get("metadata")
        if isinstance(meta, dict) and _exit_code_failed(meta.get("exit_code")):
            return True
        if _exit_code_failed(decoded.get("exit_code")):
            return True
    return bool(_FAILED_OUTPUT_RE.search(text))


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


def _call_part(args: Any, call_id: str | None, tool_name: str | None) -> Part:
    return Part(
        "call",
        text=_args_text(args),
        call_id=call_id,
        tool_name=tool_name,
        command=_command_from_args(args),
        workdir=_workdir_from_args(args),
    )


def _claude_parts(event_type: str, payload: Mapping[str, Any]) -> list[Part]:
    parts: list[Part] = []
    message = payload.get("message")
    content = message.get("content") if isinstance(message, Mapping) else None
    if event_type == "assistant_message" and isinstance(content, list):
        for block in content:
            if isinstance(block, Mapping) and block.get("type") == "tool_use":
                parts.append(
                    _call_part(block.get("input"), _str(block.get("id")), _str(block.get("name")))
                )
    elif event_type == "user_message":
        if isinstance(content, list) and any(
            isinstance(b, Mapping) and b.get("type") == "tool_result" for b in content
        ):
            for block in content:
                if isinstance(block, Mapping) and block.get("type") == "tool_result":
                    text = _as_text(block.get("content"))
                    parts.append(
                        Part(
                            "result",
                            text=text,
                            call_id=_str(block.get("tool_use_id")),
                            failed=_result_failed(text, flags=(block.get("is_error"),)),
                        )
                    )
        else:
            parts.extend(_prompt_part(payload))
    elif event_type == "tool_call":  # flat ``{tool, args}`` fallback shape
        args = payload.get("args") if "args" in payload else payload.get("input")
        parts.append(
            _call_part(
                args,
                _str(payload.get("tool_use_id")) or _str(payload.get("id")),
                _str(payload.get("tool")) or _str(payload.get("name")),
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
        part = _call_part(
            args,
            call_id,
            _str(inner.get("name"))
            or ("exec_command" if inner_type == "exec_command_begin" else None),
        )
        if part.workdir is None and _str(inner.get("cwd")):
            part = replace(part, workdir=inner["cwd"])
        return [part]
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
                workdir=_str(inner.get("cwd")),
                failed=_result_failed(
                    text, flags=(inner.get("is_error"),), exit_code=inner.get("exit_code")
                ),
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
            parts.append(
                _call_part(
                    fn.get("arguments"),
                    _str(call.get("id")) or _str(call.get("tool_call_id")),
                    _str(fn.get("name")),
                )
            )
        return parts
    if event_type == "tool_call":
        args = payload.get("arguments")
        if args is None:
            args = payload.get("input")
        return [
            _call_part(
                args,
                _str(payload.get("tool_call_id")) or _str(payload.get("id")),
                _str(payload.get("tool_name")) or _str(payload.get("name")),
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
        workdir=_str(payload.get("cwd")),
        failed=_result_failed(
            text,
            flags=(payload.get("is_error"), payload.get("error") not in (None, "", False)),
            exit_code=payload.get("exit_code"),
        ),
    )


# ---------------------------------------------------------------- classification


def _shell_segments(command: str) -> list[list[str]] | None:
    """Split a shell line into simple commands (heredoc bodies dropped).

    Quoted arguments stay whole, so a multi-line ``--body "$(cat <<EOF ...)"``
    is one token. None when the line does not tokenize.
    """
    stripped = _HEREDOC_RE.sub(" ", command)
    try:
        lexer = shlex.shlex(stripped, posix=True, punctuation_chars=True)
        lexer.whitespace_split = True
        tokens = list(lexer)
    except ValueError:
        return None
    segments: list[list[str]] = [[]]
    for tok in tokens:
        if tok in _SHELL_SEPARATORS:
            segments.append([])
        elif tok not in ("(", ")", "{", "}"):
            segments[-1].append(tok)
    return [s for s in segments if s]


def _is_gh_pr_create(tokens: Sequence[str]) -> bool:
    return any(tokens[i : i + 3] == ["gh", "pr", "create"] for i in range(len(tokens)))


def _is_quiet(tokens: Sequence[str]) -> bool:
    words = [t for t in tokens if "=" not in t or t.startswith("-")]  # drop ``VAR=x`` prefixes
    if not words:
        return True
    head = posixpath.basename(words[0])
    if head in _QUIET_COMMANDS:
        return True
    if head == "git":
        rest = [t for t in words[1:] if not t.startswith("-")]
        return bool(rest) and rest[0] in _QUIET_GIT_SUBCOMMANDS
    return False


def _create_is_only_url_source(command: str) -> bool:
    """``gh pr create`` is the only command on the line that could print a PR URL."""
    segments = _shell_segments(command)
    if not segments:
        return False
    creates = [s for s in segments if _is_gh_pr_create(s)]
    return len(creates) == 1 and all(_is_quiet(s) for s in segments if not _is_gh_pr_create(s))


def _gh_create_ref(text: str, command: str) -> tuple[PrRef, str] | None:
    """The PR a ``gh pr create`` output is about, when it can be told apart."""
    exists = _ALREADY_EXISTS_RE.search(text)
    if exists is not None:
        after = find_pr_urls(text[exists.end() :])
        if after:
            return after[0], "gh_pr_create_existing"
    header = _GH_CREATE_HEADER_RE.search(text)
    if header is not None:
        repo = f"{header.group(1)}/{header.group(2)}".lower()
        for ref in find_pr_urls(text[header.end() :]):
            if ref.full_name == repo:
                return ref, "gh_pr_create"
    refs = find_pr_urls(text)
    if len(refs) == 1 and _create_is_only_url_source(command):
        return refs[0], "gh_pr_create"
    return None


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
        # Only an unambiguous creation result is graded ``created``; a
        # combined output (``gh pr create && gh pr view 99``) that cannot be
        # tied to the create step leaves every URL ``medium``.
        hit = _gh_create_ref(text, cmd)
        if hit is not None:
            out = [(r, "high", hit[1]) if r == hit[0] else (r, c, e) for r, c, e in out]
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


@dataclass(frozen=True)
class BranchCommand:
    """A branch a command creates, and the directory it creates it in.

    ``explicit`` is True when the command chose the directory (``-C`` or a
    ``cd`` earlier on the line); ``workdir`` is then None if that directory
    could not be made absolute (relative with no base, ``~``, ``$VAR``).
    Otherwise ``workdir`` is the base directory passed in (possibly None).
    """

    branch: str
    workdir: str | None
    explicit: bool


def _join_dir(base: str | None, path: str) -> str | None:
    if not path or path.startswith(("~", "$", "-")) or "$" in path:
        return None
    if path.startswith("/"):
        return posixpath.normpath(path)
    return posixpath.normpath(posixpath.join(base, path)) if base else None


#: git subcommands whose output carries a ``[branch sha] msg`` line for a commit they made.
_COMMIT_SUBCOMMANDS = frozenset(
    {"commit", "merge", "cherry-pick", "revert", "rebase", "am", "pull"}
)


def commit_commands(
    command: str | None, cwd: str | None = None, *, cwd_explicit: bool = False
) -> list[tuple[str | None, bool]]:
    """``(directory, explicit)`` of each commit-making ``git`` invocation in ``command``.

    ``cwd_explicit``: the tool call chose ``cwd`` itself (Codex ``workdir``)."""
    if not command or "git" not in command:
        return []
    found: list[tuple[str | None, bool]] = []
    cur, explicit = cwd, cwd_explicit
    for segment in _CMD_SPLIT_RE.split(command):
        try:
            tokens = shlex.split(segment, posix=True)
        except ValueError:
            tokens = segment.split()
        if "git" not in tokens:
            if "cd" in tokens or "pushd" in tokens:
                i = tokens.index("cd" if "cd" in tokens else "pushd")
                target = tokens[i + 1] if i + 1 < len(tokens) else "~"
                cur, explicit = _join_dir(cur, target), True
            continue
        i = tokens.index("git") + 1
        where, where_explicit = cur, explicit
        while i < len(tokens) and tokens[i].startswith("-"):
            opt = tokens[i]
            if opt == "-C" and i + 1 < len(tokens):
                where, where_explicit = _join_dir(where, tokens[i + 1]), True
            i += 2 if opt in _GIT_GLOBAL_OPTS_WITH_ARG else 1
        if i < len(tokens) and tokens[i] in _COMMIT_SUBCOMMANDS:
            found.append((where, where_explicit))
    return found


def branch_commands(command: str | None, cwd: str | None = None) -> list[BranchCommand]:
    """Branches a shell command creates: ``checkout -b|-B``, ``switch -c|-C|--create``,
    ``worktree add -b|-B`` — with the directory each runs in. Plain
    ``git checkout <x>`` is ignored: it is indistinguishable from a file
    checkout without the repo's refs."""
    if not command or not _BRANCH_CMD_HINT_RE.search(command):
        return []
    found: list[BranchCommand] = []
    cur, explicit = cwd, False
    for segment in _CMD_SPLIT_RE.split(command):
        try:
            tokens = shlex.split(segment, posix=True)
        except ValueError:
            tokens = segment.split()
        if "git" not in tokens:
            if "cd" in tokens or "pushd" in tokens:
                i = tokens.index("cd" if "cd" in tokens else "pushd")
                target = tokens[i + 1] if i + 1 < len(tokens) else "~"
                cur, explicit = _join_dir(cur, target), True
            continue
        i = tokens.index("git") + 1
        where, where_explicit = cur, explicit
        while i < len(tokens) and tokens[i].startswith("-"):
            opt = tokens[i]
            if opt == "-C" and i + 1 < len(tokens):
                where, where_explicit = _join_dir(where, tokens[i + 1]), True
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
                found.append(BranchCommand(name, where, where_explicit))
                break
    return found


def branches_from_command(command: str | None) -> list[str]:
    """Branch names only (see :func:`branch_commands`)."""
    return [b.branch for b in branch_commands(command)]


def commits_from_output(text: str | None) -> list[tuple[str | None, str]]:
    """``(branch, short_sha)`` per commit summary line in ``text`` (branch None if detached)."""
    if not text or "] " not in text:
        return []
    out: list[tuple[str | None, str]] = []
    for m in COMMIT_OUTPUT_RE.finditer(text):
        branch = m.group("branch")
        out.append((None if branch == "detached HEAD" else branch, m.group("sha").lower()))
    return out


def branches_from_output(text: str | None) -> list[str]:
    """The branch in a ``git push`` "Create a pull request for '<b>'" hint."""
    return [b for b, _repo in _pull_new_hints(text)]


def _pull_new_hints(text: str | None) -> list[tuple[str, str]]:
    """``(branch, owner/repo lower)`` from ``/pull/new/<b>`` push hints."""
    if not text or "/pull/new/" not in text:
        return []
    out: list[tuple[str, str]] = []
    for m in _PULL_NEW_RE.finditer(text):
        branch = m.group(3).rstrip(".,")
        repo = m.group(2)[:-4] if m.group(2).endswith(".git") else m.group(2)
        if branch:
            out.append((branch, f"{m.group(1)}/{repo}".lower()))
    return out


def _valid_branch(name: str) -> bool:
    return bool(name) and not name.startswith("-") and "$" not in name and " " not in name


def event_branch(payload: Mapping[str, Any]) -> str | None:
    """The branch an event says the session is on (``extract_cwd_git`` rules)."""
    if not isinstance(payload, Mapping):
        return None
    return extract_cwd_git(dict(payload))["branch"]


def _event_cwd(payload: Mapping[str, Any]) -> str | None:
    try:
        return extract_cwd_git(dict(payload))["cwd"]
    except Exception:  # odd shapes never break extraction
        return None


# ---------------------------------------------------------------- session driver


class _Accumulator:
    def __init__(self, resolver: RepoResolver) -> None:
        self.resolver = resolver
        self.prs: dict[PrRef, PrLink] = {}
        self.branches: dict[tuple[str, str | None], BranchSighting] = {}
        self.prompt_refs: set[PrRef] = set()
        self.commits: dict[tuple[str, str | None], CommitSighting] = {}

    def commit(self, sha: str, ts: float, repo: str | None, branch: str | None) -> None:
        key = (sha, repo)
        cur = self.commits.get(key)
        if cur is None:
            self.commits[key] = CommitSighting(sha, ts, repo, branch)
        elif ts < cur.first_seen_ts:
            cur.first_seen_ts = ts

    def pr(self, ref: PrRef, confidence: Confidence, evidence: str, ts: float) -> None:
        cur = self.prs.get(ref)
        if cur is None:
            self.prs[ref] = PrLink(ref, "url", confidence, evidence, ts)
            return
        cur.first_seen_ts = min(cur.first_seen_ts, ts)
        if CONFIDENCE_RANK[confidence] > CONFIDENCE_RANK[cur.confidence]:
            cur.confidence, cur.evidence = confidence, evidence

    def branch(
        self, name: str | None, ts: float, seq: int, repo: str | None, workdir: str | None
    ) -> None:
        if not name:
            return
        key = (name, repo)
        cur = self.branches.get(key)
        if cur is None:
            self.branches[key] = BranchSighting(name, ts, seq, repo, workdir)
        elif (ts, seq) < (cur.first_seen_ts, cur.first_seq):
            cur.first_seen_ts, cur.first_seq = ts, seq
            cur.workdir = workdir or cur.workdir

    def command_branch(self, bc: BranchCommand, ts: float, seq: int) -> None:
        repo = self.resolver.resolve(bc.workdir, explicit=bc.explicit)
        self.branch(bc.branch, ts, seq, repo, bc.workdir)


@dataclass
class _PendingCall:
    part: Part
    ts: float
    seq: int
    branches: list[BranchCommand]


def extract_session(
    events: Iterable[EventRow],
    *,
    event_branches: Iterable[BranchSighting] = (),
    resolver: RepoResolver | None = None,
) -> SessionExtraction:
    """Extract PR links and branch sightings from one session's events.

    ``events`` must be in ``(occurred_at, seq)`` order: the created-vs-
    mentioned rule depends on whether a URL appeared in a prompt *before*
    the command that printed it. ``event_branches`` are branch sightings
    already aggregated in SQL (:data:`EVENT_BRANCH_SQL`, with the event's
    cwd in ``workdir``); those without a ``repo`` are resolved here.

    A branch-creating command counts only once a paired result reports
    success — the call's own sighting (time, directory) is kept and
    recorded then. Calls whose result never arrives, or failed, add
    nothing.
    """
    res = resolver or RepoResolver()
    acc = _Accumulator(res)
    for b in event_branches:
        repo = b.repo if b.repo is not None else res.resolve(b.workdir, explicit=False)
        acc.branch(b.branch, b.first_seen_ts, b.first_seq, repo, b.workdir)
    calls: dict[str, _PendingCall] = {}
    for ev in events:
        ev_cwd: str | None = None
        ev_cwd_read = False
        for part in event_parts(ev.provider, ev.event_type, ev.payload):
            if part.kind == "prompt":
                for ref in find_pr_urls(part.text):
                    acc.prompt_refs.add(ref)
                    acc.pr(ref, "low", "prompt", ev.ts)
                continue
            if not ev_cwd_read:
                ev_cwd, ev_cwd_read = _event_cwd(ev.payload), True
            base = part.workdir or ev_cwd
            if part.kind == "call":
                if part.call_id:
                    calls[part.call_id] = _PendingCall(
                        part, ev.ts, ev.seq, branch_commands(part.command, base)
                    )
                for ref in find_pr_urls(part.text):
                    # A URL the agent passes *to* a tool (``gh pr view <url>``)
                    # is a mention, and only medium if it did not come from a prompt.
                    acc.pr(ref, "low" if ref in acc.prompt_refs else "medium", "tool_input", ev.ts)
                continue
            pending = calls.pop(part.call_id, None) if part.call_id else None
            call = pending.part if pending else None
            command = part.command or (call.command if call else None)
            tool_name = part.tool_name or (call.tool_name if call else None)
            if not part.failed:
                if pending is not None:
                    for bc in pending.branches:
                        acc.command_branch(bc, pending.ts, pending.seq)
                if part.command:  # Codex ``exec_command_end`` carries its own command
                    for bc in branch_commands(part.command, base):
                        acc.command_branch(bc, ev.ts, ev.seq)
            if not part.failed:
                # Only output of a command that makes commits counts (``cat old.log`` does
                # not), and the repo is where that git ran (``git -C``, ``cd x &&``).
                chosen = part.workdir or (call.workdir if call else None)
                call_dir = chosen or base or res.session_cwd  # relative ``git -C ../b``
                runs = [
                    (
                        res.resolve(where, explicit=explicit),
                        # Inside the session's own cwd, an unresolved repo is only an
                        # unknown owner: keep it ('' falls back to the session's repo).
                        explicit
                        and not (
                            where and res.session_cwd and path_under_root(where, res.session_cwd)
                        ),
                    )
                    for where, explicit in commit_commands(
                        command, call_dir, cwd_explicit=chosen is not None
                    )
                ]
                repos = {r for r, _ in runs}
                # One call committing in two repos cannot say which SHA is whose; an
                # explicit directory outside every known root is not the session's repo
                # (an implicit unresolved one stays '' and falls back to it at read time).
                lost = any(r is None and explicit for r, explicit in runs)
                if len(repos) == 1 and not lost:
                    repo = next(iter(repos))
                    for branch, sha in commits_from_output(part.text):
                        acc.commit(sha, ev.ts, repo, branch)
            for name, repo in _pull_new_hints(part.text):
                acc.branch(name, ev.ts, ev.seq, repo, None)
            for ref, confidence, evidence in classify_output(
                part.text, command=command, tool_name=tool_name
            ):
                if evidence == "gh_pr_create" and ref in acc.prompt_refs:
                    confidence, evidence = "medium", "tool_output"
                acc.pr(ref, confidence, evidence, ev.ts)
    return SessionExtraction(
        prs=sorted(acc.prs.values(), key=lambda p: (p.first_seen_ts, p.ref.number)),
        branches=sorted(
            acc.branches.values(), key=lambda b: (b.first_seen_ts, b.first_seq, b.repo or "")
        ),
        commits=sorted(
            acc.commits.values(), key=lambda c: (c.first_seen_ts, c.short_sha, c.repo or "")
        ),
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
    cwd: str | None = None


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

    A PR matches when its repo equals the repo the branch was *seen in*
    (``BranchSighting.repo``, case-insensitive — never merely the session's
    repo), its ``head_branch`` is that non-protected branch, and
    ``[created - BRANCH_LEAD, ended + BRANCH_TRAIL]`` overlaps the session's
    ``[started_at, last_event_at]``. Sightings with no resolved repo never
    match. One PR per branch → ``medium``; several (a reused branch name) →
    each ``low`` with ``;ambiguous`` in evidence.
    """
    first_seen: dict[tuple[str, str], float] = {}
    for b in branches:
        if b.repo and linkable_branch(b.branch):
            key = (b.repo.lower(), b.branch)
            first_seen[key] = min(first_seen.get(key, b.first_seen_ts), b.first_seen_ts)
    if not first_seen:
        return []
    s_start = window.started_at
    s_end = window.last_event_at or window.started_at
    by_branch: dict[tuple[str, str], list[PrHead]] = {}
    for h in heads:
        key = (h.repo_full_name.lower(), h.head_branch)
        if key not in first_seen:
            continue
        if s_start is not None and h.ended_at is not None and h.ended_at + BRANCH_TRAIL < s_start:
            continue
        if s_end is not None and h.created_at is not None and h.created_at - BRANCH_LEAD > s_end:
            continue
        by_branch.setdefault(key, []).append(h)
    links: list[PrLink] = []
    for (repo, branch), matched in sorted(by_branch.items()):
        ambiguous = len({h.pr_number for h in matched}) > 1
        owner, _, name = repo.partition("/")
        for h in sorted(matched, key=lambda x: x.pr_number):
            links.append(
                PrLink(
                    PrRef(owner, name, h.pr_number),
                    "branch",
                    "low" if ambiguous else "medium",
                    f"head_branch={branch}" + (";ambiguous" if ambiguous else ""),
                    first_seen[(repo, branch)],
                )
            )
    return links
