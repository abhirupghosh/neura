"""Deterministic session failure-mode detection (project 033 §3).

Pure functions, no I/O. :mod:`neura.telemetry.prompt_quality_derivation`
loads one interactive session's raw events, its human prompts (the same
prompts, in the same order, as ``telemetry_fact_prompts``), its changed files
(``telemetry_fact_file_access``), its agent questions
(``telemetry_fact_agent_questions``) and its shape row
(``telemetry_fact_sessions``), and :func:`detect_failure_modes` returns one
:class:`Detection` per mode that fired. Rows land in
``telemetry_fact_session_failure_modes`` (telemetry migration 020).

Every event is first normalised into provider-neutral :class:`Step` s
(:func:`build_steps`) — tool calls, their paired results, agent text,
compaction markers and human prompts — reusing
:func:`neura.telemetry.session_prs.event_parts` for the Claude / Codex / Grok
call and result shapes. Codex writes each call twice (``function_call`` and
``exec_command_end``): calls and results are de-duplicated by call id.
A Codex command that yields (``Process running with session ID N``) is left
pending; its outcome comes from the later ``write_stdin`` poll that reports
the exit (or from its ``exec_command_end``), never from the yield itself.
Shell commands are classified by their executable (:func:`validation_kind`),
after splitting on ``&&`` / ``||`` / ``;`` / ``|`` and unwrapping env
assignments and runners (``uv run``, ``npx``, ``poetry run``, ``bash -c`` ...),
so ``rg pytest pyproject.toml`` is a search, not a test run.
Subagent (sidechain) events are dropped: an ``Explore`` subagent reading 30
files is doing its job, not looping.

Rules (each carries its own version in :data:`RULE_VERSIONS`; bump it when
the rule or a constant it reads changes):

==========================  =================================================
mode                        rule
==========================  =================================================
``correction_loop``         a human (non-slash) prompt after agent activity
                            opens with a correction (:data:`CORRECTION_START_RE`)
                            or says ``still broken|failing|wrong``
``retry_spiral``            the same normalised shell command
                            (:func:`normalize_command`) fails
                            :data:`RETRY_MIN_FAILURES` times with no success
                            of it and no file edit in between
``search_loop``             :data:`SEARCH_LOOP_MIN` consecutive read / search
                            calls with no edit, validation or other action
``thrashing``               a file whose earlier in-session edits were undone
                            by :data:`THRASH_MIN_REVERTED_EDITS` later edits
                            (lines an edit removed that an earlier edit had
                            added), or a ``git restore`` / ``checkout --`` /
                            ``reset --hard`` / ``clean -f`` after the first edit
``false_progress``          agent text claims a validation category passes
                            (tests / lint-typecheck / build, or "all checks"
                            for any) while none of that category ran or its
                            last run failed; or claims done / fixed while
                            the last test run failed
``post_compaction_loss``    after a compaction marker: a correction prompt, or
                            :data:`COMPACTION_REREAD_MIN` files re-read that
                            were already read before it
``scope_creep``             :data:`SCOPE_CREEP_MIN_FILES` changed files never
                            mentioned by any prompt, in a session whose
                            prompts named at least one path
``avoidable_question``      an agent question whose answer (a path, id,
                            number, URL or quoted value) already appeared in
                            an earlier human prompt
``interruption``            ``telemetry_fact_sessions.interruption_count``
``tool_denial``             ``telemetry_fact_sessions.tool_denial_count``
``stuck_loop``              ``telemetry_fact_sessions.stuck_loop_detected``
``bad_outcome``             ``session_outcome`` abandoned / error_exit /
                            stuck_loop_terminated
``rewound_branch``          abandoned forks from
                            :func:`neura.telemetry.branching.classify_branches`
==========================  =================================================

Research grounding: arXiv 2605.29442, 2607.09510, 2607.06184, 2603.24631,
2511.00197 (see the project spec).
"""

from __future__ import annotations

import json
import re
import shlex
from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Literal

from neura.telemetry.branching import classify_branches
from neura.telemetry.prompt_features import extract_path_refs
from neura.telemetry.session_prs import event_parts

StepKind = Literal["prompt", "call", "result", "agent_text", "compaction"]
Category = Literal["read", "search", "edit", "validation", "shell", "neutral", "other"]

RULE_VERSIONS: dict[str, str] = {
    "correction_loop": "correction_loop.v1",
    "retry_spiral": "retry_spiral.v2",
    "search_loop": "search_loop.v2",
    "thrashing": "thrashing.v1",
    "false_progress": "false_progress.v2",
    "post_compaction_loss": "post_compaction_loss.v1",
    "scope_creep": "scope_creep.v1",
    "avoidable_question": "avoidable_question.v1",
    "interruption": "interruption.v1",
    "tool_denial": "tool_denial.v1",
    "stuck_loop": "stuck_loop.v1",
    "bad_outcome": "bad_outcome.v1",
    "rewound_branch": "rewound_branch.v1",
}
MODES: tuple[str, ...] = tuple(RULE_VERSIONS)

#: Event ids kept per detection (first N in time order).
MAX_EVIDENCE = 20

RETRY_MIN_FAILURES = 3
SEARCH_LOOP_MIN = 10
THRASH_MIN_REVERTED_EDITS = 3
#: Edited lines shorter than this (after stripping) never count as reverted work.
THRASH_MIN_LINE_CHARS = 8
COMPACTION_REREAD_MIN = 3
#: Main-thread calls after a compaction marker that its window covers.
COMPACTION_WINDOW_CALLS = 60
#: Human prompts after a compaction marker that its window covers.
COMPACTION_WINDOW_PROMPTS = 2
#: Markers closer than this (seconds) are one compaction (Claude logs two lines).
COMPACTION_DEDUP_SEC = 120.0
SCOPE_CREEP_MIN_FILES = 2
BAD_OUTCOMES: frozenset[str] = frozenset({"abandoned", "error_exit", "stuck_loop_terminated"})

# ---------------------------------------------------------------- lexicons

#: Correction openers (spec §3), matched at the start of the prompt.
CORRECTION_START_RE = re.compile(
    r"^(?:no\b|nope\b|not what|that'?s not|that is not|i meant|i said|wrong\b|actually,"
    r"|instead\b|revert\b|undo\b|you (?:broke|missed|forgot|didn'?t)\b)",
    re.I,
)
CORRECTION_ANYWHERE_RE = re.compile(r"\bstill (?:broken|failing|fails|wrong|not working)\b", re.I)
#: "No" that is not a correction ("no worries", "no need to ...").
CORRECTION_EXCLUDE_RE = re.compile(
    r"^no\s+(?:worries|problem|problems|rush|need|thanks|pressure|big deal|hurry|changes? needed)\b"
    r"|^no[,.!]?\s*(?:that'?s|it'?s|looks)\s+(?:fine|good|great|perfect)",
    re.I,
)

TOOL_CATEGORIES: dict[str, Category] = {
    # edits
    "edit": "edit",
    "multiedit": "edit",
    "write": "edit",
    "notebookedit": "edit",
    "apply_patch": "edit",
    "search_replace": "edit",
    "str_replace": "edit",
    "str_replace_editor": "edit",
    "str_replace_based_edit_tool": "edit",
    "write_file": "edit",
    "create_file": "edit",
    "edit_file": "edit",
    # reads
    "read": "read",
    "read_file": "read",
    "view_image": "read",
    "notebookread": "read",
    "view": "read",
    "open_file": "read",
    "webfetch": "read",
    "web_fetch": "read",
    # searches
    "grep": "search",
    "glob": "search",
    "ls": "search",
    "list_dir": "search",
    "list_directory": "search",
    "codebase_search": "search",
    "file_search": "search",
    "grep_search": "search",
    "find": "search",
    "websearch": "search",
    "web_search": "search",
    "toolsearch": "search",
    # bookkeeping that neither searches nor acts
    "todowrite": "neutral",
    "todoread": "neutral",
    "update_plan": "neutral",
    "exitplanmode": "neutral",
    "exit_plan_mode": "neutral",
    "think": "neutral",
    "taskoutput": "neutral",
    "bashoutput": "neutral",
    "write_stdin": "neutral",
}
SHELL_TOOLS: frozenset[str] = frozenset(
    {
        "bash",
        "exec_command",
        "shell",
        "local_shell",
        "local_shell_call",
        "run_terminal_cmd",
        "run_command",
        "exec",
        "terminal",
        "powershell",
    }
)
#: Shell commands that only read or search.
READ_COMMANDS: frozenset[str] = frozenset(
    {"cat", "head", "tail", "less", "more", "nl", "bat", "wc", "file", "stat", "diff"}
)
SEARCH_COMMANDS: frozenset[str] = frozenset(
    {"rg", "grep", "egrep", "fgrep", "ag", "ack", "find", "fd", "ls", "tree", "locate", "pwd"}
)
READ_GIT_SUBCOMMANDS: frozenset[str] = frozenset(
    {"log", "show", "diff", "status", "blame", "grep", "ls-files", "branch", "rev-parse"}
)
ValidationKind = Literal["tests", "lint", "build", "http"]

#: Executables that run a test suite / lint-or-typecheck on their own.
TEST_EXECUTABLES: frozenset[str] = frozenset(
    {
        "pytest",
        "py.test",
        "unittest",
        "jest",
        "vitest",
        "mocha",
        "rspec",
        "phpunit",
        "ctest",
        "tox",
        "nox",
        "ava",
        "karma",
    }
)
LINT_EXECUTABLES: frozenset[str] = frozenset(
    {
        "ruff",
        "mypy",
        "pyright",
        "tsc",
        "eslint",
        "biome",
        "flake8",
        "pylint",
        "golangci-lint",
        "stylelint",
        "shellcheck",
        "basedpyright",
        "ty",
    }
)
#: ``<tool> <subcommand>`` pairs -> kind (``go test``, ``cargo clippy`` ...).
SUBCOMMAND_KINDS: dict[str, dict[str, ValidationKind]] = {
    "go": {"test": "tests", "vet": "lint", "build": "build"},
    "cargo": {
        "test": "tests",
        "nextest": "tests",
        "check": "lint",
        "clippy": "lint",
        "build": "build",
    },
    "dotnet": {"test": "tests", "build": "build"},
    "mix": {"test": "tests", "compile": "build"},
    "mvn": {"test": "tests", "verify": "tests", "compile": "build", "package": "build"},
    "gradle": {"test": "tests", "check": "lint", "build": "build"},
    "gradlew": {"test": "tests", "check": "lint", "build": "build"},
    "playwright": {"test": "tests"},
    "deno": {"test": "tests", "lint": "lint", "check": "lint"},
    "pre-commit": {"run": "lint"},
    "vite": {"build": "build"},
    "next": {"build": "build", "lint": "lint"},
}
#: Package-script / make-target names -> kind (``npm run lint``, ``make test``).
SCRIPT_KINDS: dict[str, ValidationKind] = {
    "test": "tests",
    "t": "tests",
    "e2e": "tests",
    "lint": "lint",
    "typecheck": "lint",
    "type-check": "lint",
    "check": "lint",
    "tsc": "lint",
    "build": "build",
}
_SCRIPT_RUNNERS = frozenset({"npm", "pnpm", "yarn", "bun", "make", "just", "task"})
#: ``<runner> run`` prefixes dropped before classification (``uv run pytest``).
_RUN_WRAPPERS = frozenset({"uv", "poetry", "pipenv", "pdm", "hatch", "rye", "uvx"})
_EXEC_WRAPPERS = frozenset({"npx", "bunx", "pnpx"})
_PREFIX_COMMANDS = frozenset({"time", "nice", "sudo", "exec", "command", "env", "nohup"})
#: Wrapper options that take a separate value (``uv run --extra dev pytest``).
_WRAPPER_VALUE_OPTS = frozenset(
    {
        "--extra",
        "--with",
        "--python",
        "-p",
        "--group",
        "--package",
        "--directory",
        "--project",
        "--env-file",
        "--from",
        "-n",
        "-s",
        "--signal",
        "-k",
        "--kill-after",
    }
)
_SHELLS = frozenset({"bash", "sh", "zsh", "dash"})
_SEGMENT_SEPARATORS = frozenset({"&&", "||", ";", "|", "&", "|&", ";;", "(", ")"})
_YIELDED_RE = re.compile(r"Process running with session ID (\d+)")
GIT_DISCARD_RE = re.compile(
    r"\bgit\b[^\n;&|]*?\b(?:restore\b|checkout\s+(?:\S+\s+)?--\s|reset\s+--hard\b"
    r"|clean\s+-\w*f|stash\s+drop\b)",
    re.I,
)
_SHELL_EDIT_RE = re.compile(r"\bsed\s+-i|\bperl\s+-p?i|(?<![<>&0-9])>(?!&)\s*[\w./~-]+")

_PASSES = (
    r"\s+(?:now\s+|all\s+|still\s+)?(?:pass(?:es|ed|ing)?|succeed(?:s|ed)?|(?:are|is)\s+"
    r"(?:green|passing|clean)|(?:is|are)\s+now\s+(?:green|passing|clean))\b"
)
#: Claims of passing tests (checked on agent text with code removed).
TEST_CLAIM_RE = re.compile(
    r"\b(?:all\s+)?(?:the\s+)?(?:unit\s+|integration\s+|e2e\s+)?(?:tests?|test suite|suite)"
    + _PASSES
    + r"|\ball tests (?:are )?(?:green|passing)\b",
    re.I,
)
#: Claims that lint / type checking passes.
LINT_CLAIM_RE = re.compile(
    r"\b(?:the\s+)?(?:lint(?:er|ing)?|ruff|mypy|pyright|eslint|tsc|type ?checks?"
    r"|type[- ]checking|typecheck(?:ing)?)" + _PASSES + r"|\blint(?:er|ing)? is clean\b"
    r"|\bno (?:lint|type) errors\b",
    re.I,
)
#: Claims that the build passes / compiles.
BUILD_CLAIM_RE = re.compile(
    r"\b(?:the\s+)?build" + _PASSES + r"|\b(?:it|everything) (?:now )?(?:builds|compiles)\b",
    re.I,
)
#: Category-free claims ("all checks pass", "everything is green"): satisfied by
#: any validation that ran, provided no category's last run failed.
ANY_CLAIM_RE = re.compile(
    r"\b(?:all\s+)?(?:the\s+)?checks" + _PASSES + r"|\ball checks (?:are )?(?:green|passing)\b"
    r"|\beverything (?:is )?green\b|\ball green\b",
    re.I,
)
#: Claim kind -> (pattern, validation categories it asserts; empty = any).
CLAIM_PATTERNS: tuple[tuple[str, re.Pattern[str], tuple[str, ...]], ...] = (
    ("tests_pass", TEST_CLAIM_RE, ("tests",)),
    ("lint_pass", LINT_CLAIM_RE, ("lint",)),
    ("build_pass", BUILD_CLAIM_RE, ("build",)),
    ("checks_pass", ANY_CLAIM_RE, ()),
)
DONE_CLAIM_RE = re.compile(
    r"(?:^|(?<=[.!\n]\s)|(?<=\n))(?:done|fixed|all set)\b"
    r"|\b(?:is|are|has been|have been|now)\s+(?:fixed|resolved|working)\b|\bit works\b",
    re.I | re.M,
)
#: Words just before a claim that make it hypothetical or negated.
CLAIM_GUARD_RE = re.compile(
    r"(?:\bnot|n't|\bnever|\bno longer|\bonce|\buntil|\bif|\bwhen|\bwhether|\bafter|\bbefore"
    r"|\bensure|\bmake sure|\bshould|\bwill|\bwould|\bto|\bcan|\bcould|\bmight|\bmay|\bverify"
    r"|\bconfirm|\bcheck)\b[^.!?\n]{0,30}$",
    re.I,
)

LOCKFILE_NAMES: frozenset[str] = frozenset(
    {
        "package-lock.json",
        "uv.lock",
        "bun.lock",
        "bun.lockb",
        "yarn.lock",
        "pnpm-lock.yaml",
        "poetry.lock",
        "cargo.lock",
        "go.sum",
        "gemfile.lock",
        "composer.lock",
        "changelog.md",
    }
)
_TEST_STEM_RE = re.compile(r"^(?:test_)?(.+?)(?:_test|\.test|\.spec|_spec)?$")

_FENCE_RE = re.compile(r"```.*?(?:```|\Z)", re.S)
_INLINE_CODE_RE = re.compile(r"`[^`\n]*`")
_HEREDOC_RE = re.compile(r"<<-?\s*(['\"]?)(\w+)\1[^\n]*\n.*?\n\s*\2(?=\s|$)", re.S)
_NUM_RE = re.compile(r"(?<![\w.])\d{3,}(?![\w.])")
_HEX_RE = re.compile(r"\b[0-9a-f]{7,40}\b")
_UUID_RE = re.compile(r"\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b", re.I)
_TMP_RE = re.compile(r"/tmp/[\w./-]+")
_PIPE_FILTER_RE = re.compile(
    r"\s*\|\s*(?:tail|head|grep|tee|cat|less|wc|sort|uniq|cut|awk|sed)\b[^|]*$"
)
_ENV_PREFIX_RE = re.compile(r"^(?:[A-Z_][A-Z0-9_]*=\S*\s+)+")
_CD_PREFIX_RE = re.compile(r"^cd\s+\S+\s*(?:&&|;)\s*")
_TIMEOUT_PREFIX_RE = re.compile(r"^timeout\s+\S+\s+")
_REDIRECT_RE = re.compile(r"\s*\d?>&\d|\s*2>/dev/null")

_ANSWER_TOKEN_RE = re.compile(
    r"https?://\S+|`[^`]{2,80}`|\"[^\"]{3,80}\"|'[^']{3,80}'"
    r"|\b[\w.-]*\d[\w.-]*\b|\b[a-z]+(?:_[a-z0-9]+)+\b|\b[a-z]+(?:[A-Z][a-z0-9]+)+\b",
)
#: Answer tokens too generic to prove the prompt already held the answer.
GENERIC_ANSWER_TOKENS: frozenset[str] = frozenset(
    {"yes", "no", "ok", "okay", "other", "none", "all", "both", "option", "the first one"}
)


# ---------------------------------------------------------------- models


@dataclass(frozen=True)
class RawEvent:
    """One ``telemetry_events`` row as the derivation loads it."""

    id: str
    provider: str
    event_type: str
    payload: Mapping[str, Any]
    ts: float
    seq: int


@dataclass(frozen=True)
class PromptRef:
    """A human prompt (``telemetry_fact_prompts`` order) with its full text."""

    index: int
    ts: float
    text: str
    kind: str = "human"


@dataclass
class Step:
    kind: StepKind
    ts: float
    seq: int
    event_id: str | None = None
    text: str = ""
    call_id: str | None = None
    tool_name: str | None = None
    command: str | None = None
    category: Category = "other"
    is_test: bool = False
    #: Validation kind of a call / its result (:func:`validation_kind`).
    check: str | None = None
    paths: tuple[str, ...] = ()
    #: ``path -> (removed lines, added lines, full_rewrite)`` for edit calls.
    changes: dict[str, tuple[frozenset[str], frozenset[str], bool]] = field(default_factory=dict)
    failed: bool | None = None  # calls: outcome of the paired result (None = no result)
    prompt_index: int | None = None


@dataclass(frozen=True)
class ChangedFile:
    """One ``telemetry_fact_file_access`` write (edit / write / patch)."""

    path: str
    event_id: str
    ts: float


@dataclass(frozen=True)
class AgentQuestion:
    """One ``telemetry_fact_agent_questions`` row."""

    event_id: str
    ts: float
    question: str
    answer: str
    answered: bool
    rejected: bool = False
    is_plan_approval: bool = False
    in_subagent: bool = False


@dataclass(frozen=True)
class SessionSignals:
    """The ``telemetry_fact_sessions`` columns reused as existing modes."""

    interruption_count: int = 0
    tool_denial_count: int = 0
    stuck_loop_detected: bool = False
    stuck_loop_tool: str | None = None
    session_outcome: str | None = None


@dataclass
class Detection:
    mode: str
    count: int
    first_ts: float | None = None
    evidence: list[str] = field(default_factory=list)
    details: dict[str, Any] = field(default_factory=dict)

    @property
    def rule_version(self) -> str:
        return RULE_VERSIONS[self.mode]


@dataclass
class _Hits:
    """Accumulates one mode's hits in time order."""

    mode: str
    count: int = 0
    first_ts: float | None = None
    evidence: list[str] = field(default_factory=list)
    details: dict[str, Any] = field(default_factory=dict)

    def add(self, ts: float | None, event_ids: Iterable[str | None] = (), n: int = 1) -> None:
        self.count += n
        if ts is not None and (self.first_ts is None or ts < self.first_ts):
            self.first_ts = ts
        for eid in event_ids:
            if eid and eid not in self.evidence and len(self.evidence) < MAX_EVIDENCE:
                self.evidence.append(eid)

    def detection(self) -> Detection | None:
        if self.count <= 0:
            return None
        return Detection(self.mode, self.count, self.first_ts, self.evidence, self.details)


# ---------------------------------------------------------------- normalisation


def _str(value: Any) -> str | None:
    return value if isinstance(value, str) and value else None


def _decode(value: Any) -> Any:
    if isinstance(value, str) and value[:1] in "{[":
        try:
            return json.loads(value)
        except (json.JSONDecodeError, ValueError):
            return value
    return value


def is_sidechain(payload: Mapping[str, Any]) -> bool:
    return bool(payload.get("isSidechain") is True or payload.get("agentId"))


def _norm_line(line: str) -> str | None:
    s = line.strip()
    if len(s) < THRASH_MIN_LINE_CHARS or not re.search(r"[A-Za-z0-9]", s):
        return None
    return s


def _lines(text: Any) -> frozenset[str]:
    if not isinstance(text, str):
        return frozenset()
    return frozenset(n for n in (_norm_line(x) for x in text.splitlines()) if n)


def parse_patch(text: str) -> dict[str, tuple[frozenset[str], frozenset[str], bool]]:
    """``apply_patch`` envelope -> ``path -> (removed, added, rewrite)``."""
    out: dict[str, tuple[set[str], set[str], bool]] = {}
    current: str | None = None
    for raw in text.splitlines():
        m = re.match(r"^\*\*\* (Update|Add|Delete) File: (.+)$", raw)
        if m:
            current = m.group(2).strip()
            out.setdefault(current, (set(), set(), m.group(1) != "Update"))
            continue
        if current is None or raw.startswith(("***", "@@")):
            continue
        if raw.startswith("+"):
            n = _norm_line(raw[1:])
            if n:
                out[current][1].add(n)
        elif raw.startswith("-"):
            n = _norm_line(raw[1:])
            if n:
                out[current][0].add(n)
    return {p: (frozenset(r), frozenset(a), w) for p, (r, a, w) in out.items()}


def edit_changes(
    tool_name: str | None, args: Any
) -> dict[str, tuple[frozenset[str], frozenset[str], bool]]:
    """Removed / added lines per file for one edit call (all providers)."""
    name = (tool_name or "").lower()
    args = _decode(args)
    if name == "apply_patch":
        text = args if isinstance(args, str) else ""
        if isinstance(args, Mapping):
            text = _str(args.get("input")) or _str(args.get("patch")) or ""
        return parse_patch(text)
    if not isinstance(args, Mapping):
        return {}
    path = (
        _str(args.get("file_path"))
        or _str(args.get("path"))
        or _str(args.get("target_file"))
        or _str(args.get("filename"))
        or _str(args.get("notebook_path"))
    )
    if not path:
        return {}
    if name == "multiedit" and isinstance(args.get("edits"), list):
        removed: set[str] = set()
        added: set[str] = set()
        for e in args["edits"]:
            if isinstance(e, Mapping):
                removed |= _lines(e.get("old_string"))
                added |= _lines(e.get("new_string"))
        return {path: (frozenset(removed), frozenset(added), False)}
    content = args.get("content") if "content" in args else args.get("contents")
    if isinstance(content, str) and "old_string" not in args and "old_str" not in args:
        return {path: (frozenset(), _lines(content), True)}
    old = args.get("old_string") if "old_string" in args else args.get("old_str")
    new = args.get("new_string") if "new_string" in args else args.get("new_str")
    return {path: (_lines(old), _lines(new), False)}


def _strip_heredocs(command: str) -> str:
    return _HEREDOC_RE.sub(" ", command)


def normalize_command(command: str | None) -> str:
    """Canonical form of a shell command for retry detection.

    Drops heredoc bodies, a leading ``cd <dir> &&``, env assignments,
    ``timeout N``, stderr redirects and trailing output filters
    (``| tail -20``), then masks volatile tokens (UUIDs, hashes, long numbers,
    ``/tmp`` paths) and collapses whitespace. ``pytest -x 2>&1 | tail -30``
    and ``pytest -x`` normalise to the same string.
    """
    if not command:
        return ""
    cmd = _strip_heredocs(command).strip()
    cmd = re.sub(r"^(?:bash|sh|zsh)\s+-l?c\s+(['\"])(.*)\1$", r"\2", cmd, flags=re.S)
    for _ in range(3):
        cmd = _CD_PREFIX_RE.sub("", cmd)
        cmd = _ENV_PREFIX_RE.sub("", cmd)
        cmd = _TIMEOUT_PREFIX_RE.sub("", cmd)
    prev = None
    while prev != cmd:
        prev = cmd
        cmd = _PIPE_FILTER_RE.sub("", cmd)
    cmd = _REDIRECT_RE.sub("", cmd)
    cmd = _UUID_RE.sub("<uuid>", cmd)
    cmd = _TMP_RE.sub("<tmp>", cmd)
    cmd = _HEX_RE.sub("<hex>", cmd)
    cmd = _NUM_RE.sub("<n>", cmd)
    return re.sub(r"\s+", " ", cmd).strip()


def _tokenize(line: str) -> list[str]:
    """Shell tokens with ``&&`` / ``|`` / ``;`` ... as their own tokens (quotes respected)."""
    try:
        lex = shlex.shlex(line, posix=True, punctuation_chars=True)
        lex.whitespace_split = True
        return list(lex)
    except ValueError:
        return re.sub(r"(&&|\|\||;|\|)", r" \1 ", line).split()


def _drop_options(tokens: list[str]) -> list[str]:
    """Leading ``-x`` / ``--opt [value]`` tokens of a wrapper, removed."""
    i = 0
    while i < len(tokens) and tokens[i].startswith("-"):
        i += 2 if tokens[i] in _WRAPPER_VALUE_OPTS and "=" not in tokens[i] else 1
    return tokens[i:]


def _unwrap(tokens: list[str], depth: int = 0) -> list[list[str]]:
    """The real executable segment(s) behind env assignments and runner wrappers."""
    while tokens:
        head = tokens[0].rsplit("/", 1)[-1]
        if re.match(r"^[A-Za-z_][A-Za-z0-9_]*=", tokens[0]):
            tokens = tokens[1:]
        elif head == "timeout":
            rest = _drop_options(tokens[1:])
            tokens = rest[1:]  # the duration
        elif head in _PREFIX_COMMANDS:
            tokens = _drop_options(tokens[1:])
        elif head in _RUN_WRAPPERS and len(tokens) > 1 and tokens[1] == "run":
            tokens = _drop_options(tokens[2:])
        elif head == "uvx" or head in _EXEC_WRAPPERS:
            tokens = _drop_options(tokens[1:])
        elif head in ("pnpm", "yarn") and len(tokens) > 1 and tokens[1] in ("exec", "dlx"):
            tokens = _drop_options(tokens[2:])
        elif re.match(r"^python[\d.]*$|^py$", head) and len(tokens) > 2 and tokens[1] == "-m":
            tokens = tokens[2:]
        elif head in _SHELLS and len(tokens) > 2 and re.match(r"^-\w*c\w*$", tokens[1]):
            if depth >= 3:
                return []
            return [t for seg in _segments(tokens[2]) for t in _unwrap(seg, depth + 1)]
        else:
            break
    return [tokens] if tokens else []


def _segments(command: str) -> list[list[str]]:
    """Executable segments of a command line (split on ``&&`` ``||`` ``;`` ``|`` newlines)."""
    body = _strip_heredocs(command)
    out: list[list[str]] = []
    for line in body.splitlines():
        current: list[str] = []
        tokens = _tokenize(line)
        i = 0
        while i <= len(tokens):
            tok = tokens[i] if i < len(tokens) else ";"
            i += 1
            if tok in _SEGMENT_SEPARATORS:
                out.extend(_unwrap(current))
                current = []
            elif tok and set(tok) <= set("<>&") and ("<" in tok or ">" in tok):
                i += 1  # redirection operator + its target
            else:
                current.append(tok)
    return out


def _segment_check(tokens: list[str]) -> ValidationKind | None:
    """Validation kind of one executable segment, by its executable (not substrings)."""
    head = tokens[0].rsplit("/", 1)[-1].lower()
    args = [t for t in tokens[1:] if not t.startswith("-")]
    sub = args[0].lower() if args else ""
    if head in TEST_EXECUTABLES:
        return "tests"
    if head in LINT_EXECUTABLES:
        if head == "ruff" and sub == "format" and "--check" not in tokens:
            return None
        return "lint"
    if head == "prettier":
        return "lint" if "--check" in tokens else None
    if head in ("curl", "http", "httpie"):
        return "http"
    if head in SUBCOMMAND_KINDS:
        return SUBCOMMAND_KINDS[head].get(sub)
    if head in _SCRIPT_RUNNERS:
        script = args[1].lower() if sub == "run" and len(args) > 1 else sub
        if head == "make" and not args:
            return "build"
        return SCRIPT_KINDS.get(script) or SCRIPT_KINDS.get(script.split(":", 1)[0])
    return None


def validation_kind(command: str | None) -> ValidationKind | None:
    """``tests`` / ``lint`` / ``build`` / ``http`` for the first validating segment, else None."""
    if not command:
        return None
    kinds = [k for seg in _segments(command) if (k := _segment_check(seg))]
    for preferred in ("tests", "lint", "build", "http"):
        if preferred in kinds:
            return preferred  # type: ignore[return-value]
    return None


def _segment_category(tokens: list[str]) -> Category:
    head = tokens[0].rsplit("/", 1)[-1]
    if head in ("cd", "pushd", "popd", "echo", "printf", "true", "sleep", "export", "source"):
        return "neutral"
    if head == "sed":
        return "edit" if any(t.startswith("-i") for t in tokens[1:]) else "read"
    if head in READ_COMMANDS:
        return "read"
    if head in SEARCH_COMMANDS:
        return "search"
    if head == "git":
        sub = next((t for t in tokens[1:] if not t.startswith("-")), "")
        return "read" if sub in READ_GIT_SUBCOMMANDS else "shell"
    return "shell"


def classify_command(command: str | None) -> tuple[Category, bool]:
    """``(category, is_test)`` for a shell command line."""
    if not command:
        return "shell", False
    kind = validation_kind(command)
    if kind is not None:
        return "validation", kind == "tests"
    cats = [_segment_category(t) for t in _segments(command)]
    cats = [c for c in cats if c != "neutral"] or ["read"]
    if _SHELL_EDIT_RE.search(_strip_heredocs(command)) or "edit" in cats:
        return "edit", False
    if all(c in ("read", "search") for c in cats):
        return ("search" if "search" in cats else "read"), False
    return "shell", False


def classify_tool(tool_name: str | None, command: str | None) -> tuple[Category, bool]:
    name = (tool_name or "").lower()
    if name in TOOL_CATEGORIES:
        return TOOL_CATEGORIES[name], False
    if name.startswith("mcp__") or "__" in name:
        return "other", False
    if name in SHELL_TOOLS or (not name and command):
        return classify_command(command)
    if command and name in ("", "tool"):
        return classify_command(command)
    return "other", False


def _read_paths(tool_name: str | None, args: Any, command: str | None, cat: Category) -> list[str]:
    if cat != "read":
        return []
    args = _decode(args)
    if isinstance(args, Mapping):
        for key in ("file_path", "path", "target_file", "filename", "notebook_path"):
            value = _str(args.get(key))
            if value:
                return [value]
    if command:
        paths: list[str] = []
        for tokens in _segments(command):
            if tokens[0].rsplit("/", 1)[-1] in READ_COMMANDS | {"sed"}:
                paths.extend(
                    t for t in tokens[1:] if not t.startswith("-") and ("/" in t or "." in t)
                )
        return paths
    return []


def _raw_args(provider: str, event_type: str, payload: Mapping[str, Any]) -> dict[str, Any]:
    """``call_id -> raw arguments`` for the calls in one event (edit parsing needs them)."""
    out: dict[str, Any] = {}
    if provider == "codex":
        inner = payload.get("payload")
        if isinstance(inner, Mapping):
            cid = _str(inner.get("call_id")) or _str(inner.get("id")) or ""
            args = inner.get("arguments")
            if args is None:
                args = inner.get("input")
            out[cid] = args
        return out
    if provider == "grok":
        for call in payload.get("tool_calls") or []:
            if isinstance(call, Mapping):
                fn = call.get("function") if isinstance(call.get("function"), Mapping) else call
                cid = _str(call.get("id")) or _str(call.get("tool_call_id")) or ""
                out[cid] = fn.get("arguments")
        if event_type == "tool_call":
            cid = _str(payload.get("tool_call_id")) or _str(payload.get("id")) or ""
            out[cid] = payload.get("arguments", payload.get("input"))
        return out
    message = payload.get("message")
    content = message.get("content") if isinstance(message, Mapping) else None
    if isinstance(content, list):
        for block in content:
            if isinstance(block, Mapping) and block.get("type") == "tool_use":
                out[_str(block.get("id")) or ""] = block.get("input")
    if event_type == "tool_call":
        cid = _str(payload.get("tool_use_id")) or _str(payload.get("id")) or ""
        out[cid] = payload.get("args") if "args" in payload else payload.get("input")
    return out


def agent_texts(provider: str, event_type: str, payload: Mapping[str, Any]) -> list[str]:
    """Assistant prose in one event (Claude text blocks, Codex agent messages, Grok content)."""
    if provider == "codex":
        inner = payload.get("payload")
        if not isinstance(inner, Mapping):
            return []
        if inner.get("type") == "agent_message":
            return [t] if (t := _str(inner.get("message"))) else []
        return []  # the response_item ``message`` copy duplicates agent_message
    if provider == "grok":
        if event_type == "assistant_message" or payload.get("role") == "assistant":
            content = payload.get("content")
            if isinstance(content, str) and content.strip():
                return [content]
        return []
    if event_type != "assistant_message":
        return []
    message = payload.get("message")
    content = message.get("content") if isinstance(message, Mapping) else None
    if isinstance(content, str):
        return [content] if content.strip() else []
    texts: list[str] = []
    if isinstance(content, list):
        for block in content:
            if isinstance(block, Mapping) and block.get("type") == "text" and block.get("text"):
                texts.append(str(block["text"]))
    return texts


def is_compaction(provider: str, event_type: str, payload: Mapping[str, Any]) -> bool:
    """A context-compaction marker (Claude boundary / summary, Codex ``compacted``)."""
    if payload.get("subtype") == "compact_boundary" or payload.get("isCompactSummary") is True:
        return True
    ptype = payload.get("type")
    inner = payload.get("payload")
    itype = inner.get("type") if isinstance(inner, Mapping) else None
    if ptype == "compacted" or itype in ("compacted", "context_compacted"):
        return True
    return event_type in ("compaction", "compact_boundary")


def _poll_session_id(tool_name: str | None, args: Any) -> str | None:
    """The process session a Codex ``write_stdin`` call polls, if it is one."""
    if (tool_name or "").lower() != "write_stdin":
        return None
    args = _decode(args)
    if isinstance(args, Mapping) and args.get("session_id") is not None:
        return str(args["session_id"])
    return None


def build_steps(events: Sequence[RawEvent], prompts: Sequence[PromptRef]) -> list[Step]:
    """Normalise a session's events into main-thread :class:`Step` s, in time order.

    Calls are de-duplicated by call id and carry the outcome of their paired
    result (``failed``); a result with no call id pairs with the most recent
    unanswered call. Human prompts come from ``prompts`` (not re-classified
    here) and are placed by timestamp.
    """
    steps: list[Step] = []
    calls_by_id: dict[str, Step] = {}
    open_calls: list[Step] = []
    last_compaction: float | None = None
    #: Codex process session id -> the call that yielded it (outcome still unknown).
    pending: dict[str, Step] = {}
    #: ``id(write_stdin call)`` -> the pending call it polls.
    polls: dict[int, Step] = {}

    def resolve(call: Step, ev: RawEvent, failed: bool) -> None:
        call.failed = bool(call.failed) or failed
        for sid in [k for k, v in pending.items() if v is call]:
            del pending[sid]
        steps.append(
            Step(
                "result",
                ev.ts,
                ev.seq,
                ev.id,
                call_id=call.call_id,
                category=call.category,
                is_test=call.is_test,
                check=call.check,
                failed=failed,
            )
        )

    for ev in sorted(events, key=lambda e: (e.ts, e.seq)):
        payload = ev.payload
        if not isinstance(payload, Mapping) or is_sidechain(payload):
            continue
        if is_compaction(ev.provider, ev.event_type, payload):
            if last_compaction is None or ev.ts - last_compaction > COMPACTION_DEDUP_SEC:
                steps.append(Step("compaction", ev.ts, ev.seq, ev.id))
            last_compaction = ev.ts
            continue
        for text in agent_texts(ev.provider, ev.event_type, payload):
            steps.append(Step("agent_text", ev.ts, ev.seq, ev.id, text=text))
        raw_args: dict[str, Any] | None = None
        for part in event_parts(ev.provider, ev.event_type, payload):
            if part.kind == "call":
                if part.call_id and part.call_id in calls_by_id:
                    continue
                if raw_args is None:
                    raw_args = _raw_args(ev.provider, ev.event_type, payload)
                args = raw_args.get(part.call_id or "", part.text)
                cat, is_test = classify_tool(part.tool_name, part.command)
                step = Step(
                    "call",
                    ev.ts,
                    ev.seq,
                    ev.id,
                    call_id=part.call_id,
                    tool_name=part.tool_name,
                    command=part.command,
                    category=cat,
                    is_test=is_test,
                    check=validation_kind(part.command) if cat == "validation" else None,
                    paths=tuple(_read_paths(part.tool_name, args, part.command, cat)),
                    changes=edit_changes(part.tool_name, args) if cat == "edit" else {},
                )
                steps.append(step)
                if part.call_id:
                    calls_by_id[part.call_id] = step
                open_calls.append(step)
                sid = _poll_session_id(part.tool_name, args)
                if sid is not None and sid in pending:
                    polls[id(step)] = pending[sid]
            elif part.kind == "result":
                target = calls_by_id.get(part.call_id) if part.call_id else None
                if target is None and not part.call_id and open_calls:
                    target = next((c for c in reversed(open_calls) if c.failed is None), None)
                if target is None:
                    continue
                yielded = _YIELDED_RE.search(part.text or "")
                polled = polls.pop(id(target), None)
                if polled is not None:
                    # A write_stdin poll: the poll itself is bookkeeping; its
                    # output carries the pending command's outcome once it exits.
                    target.failed = part.failed
                    if not yielded and polled.failed is None:
                        resolve(polled, ev, part.failed)
                    continue
                if yielded and not part.failed and target.failed is None:
                    pending[yielded.group(1)] = target  # outcome arrives later
                    continue
                resolve(target, ev, part.failed)
    for p in prompts:
        steps.append(
            Step("prompt", p.ts, -1, None, text=p.text, prompt_index=p.index, tool_name=p.kind)
        )
    steps.sort(key=lambda s: (s.ts, 0 if s.kind == "prompt" else 1, s.seq))
    return steps


# ---------------------------------------------------------------- rules


def _prose(text: str) -> str:
    return _INLINE_CODE_RE.sub(" ", _FENCE_RE.sub(" ", text or ""))


def is_correction(text: str) -> bool:
    """Spec §3 correction regex on a human prompt's prose."""
    body = _prose(text).strip().lstrip("\"'>*-_ ")
    if not body:
        return False
    if CORRECTION_EXCLUDE_RE.search(body):
        return False
    return bool(CORRECTION_START_RE.search(body) or CORRECTION_ANYWHERE_RE.search(body))


def _correction_prompts(steps: Sequence[Step]) -> list[Step]:
    """Human prompts that are corrections of the agent's previous turn."""
    out: list[Step] = []
    agent_active = False
    for s in steps:
        if s.kind == "prompt":
            if agent_active and s.tool_name != "slash" and is_correction(s.text):
                out.append(s)
            agent_active = False
        elif s.kind in ("call", "agent_text"):
            agent_active = True
    return out


def detect_correction_loop(steps: Sequence[Step]) -> _Hits:
    hits = _Hits("correction_loop")
    corrections = _correction_prompts(steps)
    for s in corrections:
        hits.add(s.ts)
    hits.details = {"prompt_indexes": [s.prompt_index for s in corrections][:MAX_EVIDENCE]}
    return hits


def detect_retry_spiral(steps: Sequence[Step], min_failures: int = RETRY_MIN_FAILURES) -> _Hits:
    hits = _Hits("retry_spiral")
    streaks: dict[str, list[Step]] = {}
    commands: list[str] = []
    for s in steps:
        if s.kind == "prompt":
            streaks.clear()
            continue
        if s.kind != "call":
            continue
        if s.category == "edit":
            streaks.clear()
            continue
        if s.category not in ("shell", "validation") or s.failed is None:
            continue
        key = normalize_command(s.command)
        if not key:
            continue
        if not s.failed:
            streaks.pop(key, None)
            continue
        streak = streaks.setdefault(key, [])
        streak.append(s)
        if len(streak) == min_failures:
            hits.add(streak[0].ts, (x.event_id for x in streak))
            commands.append(key[:200])
        elif len(streak) > min_failures:
            hits.add(None, [s.event_id], n=0)
    hits.details = {"commands": commands[:MAX_EVIDENCE]}
    return hits


def detect_search_loop(steps: Sequence[Step], min_run: int = SEARCH_LOOP_MIN) -> _Hits:
    hits = _Hits("search_loop")
    run: list[Step] = []
    lengths: list[int] = []

    def close() -> None:
        if len(run) >= min_run:
            hits.add(run[0].ts, [run[0].event_id, run[-1].event_id])
            lengths.append(len(run))
        run.clear()

    for s in steps:
        if s.kind == "prompt":
            close()
        elif s.kind == "call":
            if s.category in ("read", "search"):
                run.append(s)
            elif s.category != "neutral":
                close()
    close()
    hits.details = {"run_lengths": lengths[:MAX_EVIDENCE]}
    return hits


def detect_thrashing(steps: Sequence[Step], min_reverted: int = THRASH_MIN_REVERTED_EDITS) -> _Hits:
    hits = _Hits("thrashing")
    added: dict[str, dict[str, str | None]] = defaultdict(dict)
    reverted: dict[str, list[Step]] = defaultdict(list)
    discards: list[Step] = []
    edited = False
    for s in steps:
        if s.kind != "call":
            continue
        if s.category == "edit" and s.changes:
            edited = True
            for path, (removed, new, rewrite) in s.changes.items():
                have = added[path]
                if rewrite:
                    undone = {line for line in have if line not in new}
                else:
                    undone = {line for line in removed if line in have and line not in new}
                if undone:
                    reverted[path].append(s)
                    for line in undone:
                        have.pop(line, None)
                for line in new:
                    have.setdefault(line, s.event_id)
        elif s.category == "edit":
            edited = True
        elif edited and s.command and GIT_DISCARD_RE.search(_strip_heredocs(s.command)):
            if "--staged" in s.command and "--worktree" not in s.command:
                continue
            discards.append(s)
    files = {p: v for p, v in reverted.items() if len(v) >= min_reverted}
    for edits in files.values():
        hits.add(edits[0].ts, (e.event_id for e in edits))
    for d in discards:
        hits.add(d.ts, [d.event_id])
    hits.details = {
        "files": sorted(files)[:MAX_EVIDENCE],
        "reverted_edits": {p: len(v) for p, v in sorted(files.items())[:MAX_EVIDENCE]},
        "discard_commands": [(d.command or "")[:200] for d in discards][:MAX_EVIDENCE],
    }
    return hits


def _claim_spans(text: str, rx: re.Pattern[str]) -> list[str]:
    body = _prose(text)
    body = "\n".join(line for line in body.splitlines() if not line.lstrip().startswith(">"))
    found: list[str] = []
    for m in rx.finditer(body):
        before = body[max(0, m.start() - 60) : m.start()]
        if CLAIM_GUARD_RE.search(before):
            continue
        found.append(m.group(0))
    return found


def _unsupported_claim(text: str, last: Mapping[str, bool]) -> str | None:
    """``<claim>:none_ran|last_failed`` for the first claim its category does not back."""
    for name, rx, categories in CLAIM_PATTERNS:
        if not _claim_spans(text, rx):
            continue
        # A category-free claim ("all checks pass") is backed by every category that ran.
        wanted = categories or tuple(last)
        outcomes = [last[c] for c in wanted if c in last]
        if not outcomes:
            return f"{name}:none_ran"
        if not all(outcomes):
            return f"{name}:last_failed"
    return None


def detect_false_progress(steps: Sequence[Step]) -> _Hits:
    hits = _Hits("false_progress")
    #: Validation category -> outcome of its last run (True = passed).
    last: dict[str, bool] = {}
    kinds: list[str] = []
    for s in steps:
        if s.kind == "result" and s.check in ("tests", "lint", "build"):
            last[s.check] = not s.failed
        elif s.kind == "agent_text":
            claim = _unsupported_claim(s.text, last)
            if claim:
                hits.add(s.ts, [s.event_id])
                kinds.append(claim)
            elif _claim_spans(s.text, DONE_CLAIM_RE) and last.get("tests") is False:
                hits.add(s.ts, [s.event_id])
                kinds.append("done:last_failed")
    hits.details = {"claims": kinds[:MAX_EVIDENCE]}
    return hits


def detect_post_compaction_loss(
    steps: Sequence[Step], min_rereads: int = COMPACTION_REREAD_MIN
) -> _Hits:
    hits = _Hits("post_compaction_loss")
    corrections = {id(s) for s in _correction_prompts(steps)}
    read_before: set[str] = set()
    windows: list[dict[str, Any]] = []
    i = 0
    while i < len(steps):
        s = steps[i]
        if s.kind == "call" and s.category == "read":
            read_before.update(s.paths)
        if s.kind != "compaction":
            i += 1
            continue
        calls = prompts = 0
        rereads: dict[str, Step] = {}
        fixes: list[Step] = []
        j = i + 1
        while j < len(steps) and steps[j].kind != "compaction":
            t = steps[j]
            if t.kind == "prompt":
                prompts += 1
                if prompts > COMPACTION_WINDOW_PROMPTS:
                    break
                if id(t) in corrections:
                    fixes.append(t)
            elif t.kind == "call":
                calls += 1
                if calls > COMPACTION_WINDOW_CALLS:
                    break
                if t.category == "read":
                    for p in t.paths:
                        if p in read_before and p not in rereads:
                            rereads[p] = t
            j += 1
        if fixes or len(rereads) >= min_rereads:
            ts = min([x.ts for x in fixes] + [x.ts for x in rereads.values()])
            hits.add(ts, [s.event_id, *(x.event_id for x in rereads.values())])
            windows.append(
                {"corrections": len(fixes), "rereads": len(rereads), "files": sorted(rereads)[:10]}
            )
        # Reads inside the window count as "before" for the next marker.
        for t in steps[i + 1 : j]:
            if t.kind == "call" and t.category == "read":
                read_before.update(t.paths)
        i = j
    hits.details = {"compactions": windows[:MAX_EVIDENCE]}
    return hits


def _stem(path: str) -> str:
    base = path.rstrip("/").rsplit("/", 1)[-1].lower()
    return base.split(".", 1)[0] if "." in base.strip(".") else base


def _test_subject(path: str) -> str | None:
    stem = _stem(path)
    parts = path.lower().split("/")
    is_test = (
        stem.startswith("test_")
        or stem.endswith(("_test", ".test", ".spec", "_spec"))
        or any(p in ("tests", "test", "__tests__", "spec") for p in parts[:-1])
        or ".test." in path.lower()
        or ".spec." in path.lower()
    )
    if not is_test:
        return None
    m = _TEST_STEM_RE.match(stem)
    return m.group(1) if m else stem


def file_is_mentioned(path: str, prompt_text: str, prompt_paths: Iterable[str]) -> bool:
    """True when ``path`` (a changed file) is named or covered by the prompts.

    Named: the relative path, its basename, or its stem (4+ chars) appears in
    the prompt text. Covered: a path ref from the prompts is a directory
    prefix of it, or ends with it.
    """
    low = prompt_text.lower()
    rel = path.lower().lstrip("./")
    base = rel.rsplit("/", 1)[-1]
    stem = _stem(rel)
    if rel in low or base in low or (len(stem) >= 4 and re.search(rf"\b{re.escape(stem)}\b", low)):
        return True
    for ref in prompt_paths:
        r = ref.lower().lstrip("./~").rstrip("/")
        if not r:
            continue
        if rel.startswith(r + "/") or rel.endswith("/" + r) or rel == r or r.endswith("/" + rel):
            return True
    return False


def detect_scope_creep(
    prompts: Sequence[PromptRef],
    changed: Sequence[ChangedFile],
    min_files: int = SCOPE_CREEP_MIN_FILES,
) -> _Hits:
    hits = _Hits("scope_creep")
    text = "\n".join(p.text for p in prompts)
    refs = [r for p in prompts for r in extract_path_refs(p.text)]
    if not refs or not changed:
        return hits
    first: dict[str, ChangedFile] = {}
    for c in sorted(changed, key=lambda c: c.ts):
        first.setdefault(c.path, c)
    mentioned = {p for p in first if file_is_mentioned(p, text, refs)}
    mentioned_stems = {_stem(p) for p in mentioned}
    unmentioned: list[ChangedFile] = []
    for path, c in first.items():
        if path in mentioned or path.rsplit("/", 1)[-1].lower() in LOCKFILE_NAMES:
            continue
        subject = _test_subject(path)
        if subject is not None and (
            subject in text.lower()
            or any(len(m) >= 4 and (m in subject or subject in m) for m in mentioned_stems)
        ):
            continue
        unmentioned.append(c)
    if len(unmentioned) >= min_files:
        unmentioned.sort(key=lambda c: c.ts)
        hits.add(unmentioned[0].ts, (c.event_id for c in unmentioned), n=len(unmentioned))
        hits.details = {
            "changed_files": len(first),
            "unmentioned_files": [c.path for c in unmentioned][:MAX_EVIDENCE],
        }
    return hits


def answer_tokens(answer: str) -> list[str]:
    """Specific values in an answer: paths, ids, numbers, URLs, quoted strings."""
    tokens = list(extract_path_refs(answer))
    for m in _ANSWER_TOKEN_RE.finditer(answer or ""):
        tok = m.group(0).strip("`\"'").strip()
        if len(tok) >= 3 and tok.lower() not in GENERIC_ANSWER_TOKENS:
            tokens.append(tok)
    seen: dict[str, None] = {}
    for t in tokens:
        seen.setdefault(t, None)
    return list(seen)


def detect_avoidable_questions(
    prompts: Sequence[PromptRef], questions: Sequence[AgentQuestion]
) -> _Hits:
    hits = _Hits("avoidable_question")
    matched: list[dict[str, Any]] = []
    for q in sorted(questions, key=lambda q: q.ts):
        if q.is_plan_approval or q.in_subagent or not q.answered or q.rejected:
            continue
        earlier = [p for p in prompts if p.ts < q.ts]
        if not earlier:
            continue
        history = "\n".join(p.text for p in earlier).lower()
        for tok in answer_tokens(q.answer):
            if tok.lower() in history:
                hits.add(q.ts, [q.event_id])
                matched.append({"token": tok[:80], "question": q.question[:120]})
                break
    hits.details = {"matches": matched[:MAX_EVIDENCE]}
    return hits


def detect_existing(signals: SessionSignals | None) -> list[_Hits]:
    if signals is None:
        return []
    out: list[_Hits] = []
    if signals.interruption_count > 0:
        h = _Hits("interruption")
        h.add(None, n=signals.interruption_count)
        out.append(h)
    if signals.tool_denial_count > 0:
        h = _Hits("tool_denial")
        h.add(None, n=signals.tool_denial_count)
        out.append(h)
    if signals.stuck_loop_detected:
        h = _Hits("stuck_loop", details={"tool": signals.stuck_loop_tool})
        h.add(None)
        out.append(h)
    if signals.session_outcome in BAD_OUTCOMES:
        h = _Hits("bad_outcome", details={"outcome": signals.session_outcome})
        h.add(None)
        out.append(h)
    return out


def detect_rewound_branches(events: Sequence[RawEvent]) -> _Hits:
    hits = _Hits("rewound_branch")
    rows: list[dict[str, Any]] = []
    by_seq: dict[int, RawEvent] = {}
    for ev in events:
        payload = ev.payload if isinstance(ev.payload, Mapping) else {}
        uuid = payload.get("uuid")
        if not isinstance(uuid, str):
            continue
        by_seq[ev.seq] = ev
        rows.append(
            {
                "seq": ev.seq,
                "uuid": uuid,
                "parent_uuid": payload.get("parentUuid"),
                "type": ev.event_type,
                "is_sidechain": payload.get("isSidechain"),
                "occurred_at": ev.ts,
            }
        )
    if len(rows) < 2:
        return hits
    rows.sort(key=lambda r: r["seq"])
    result = classify_branches(rows)
    if result.status != "computed" or not result.forks:
        return hits
    for fork in result.forks:
        ev = by_seq.get(fork.start_seq)
        hits.add(ev.ts if ev else None, [ev.id if ev else None])
    hits.details = {"abandoned_events": sum(f.event_count for f in result.forks)}
    return hits


# ---------------------------------------------------------------- entry point


def detect_failure_modes(
    *,
    events: Sequence[RawEvent],
    prompts: Sequence[PromptRef],
    changed_files: Sequence[ChangedFile] = (),
    questions: Sequence[AgentQuestion] = (),
    signals: SessionSignals | None = None,
    steps: Sequence[Step] | None = None,
) -> list[Detection]:
    """Every mode that fired for one interactive session (see module doc).

    ``steps`` may be passed when the caller already ran :func:`build_steps` on the same
    events and prompts (the jev window builder reuses one timeline).
    """
    if steps is None:
        steps = build_steps(events, prompts)
    all_hits = [
        detect_correction_loop(steps),
        detect_retry_spiral(steps),
        detect_search_loop(steps),
        detect_thrashing(steps),
        detect_false_progress(steps),
        detect_post_compaction_loss(steps),
        detect_scope_creep(prompts, changed_files),
        detect_avoidable_questions(prompts, questions),
        *detect_existing(signals),
        detect_rewound_branches(events),
    ]
    return [d for d in (h.detection() for h in all_hits) if d is not None]


#: Widened thresholds for jev candidate generation (project 033 ingestion scoring). Rules become
#: high-recall candidate generators: a candidate that only fires under these thresholds is stored
#: with ``rule_fired = false`` and only counts once jev confirms it.
CANDIDATE_THRESHOLDS: dict[str, int] = {
    "retry_spiral": 2,
    "search_loop": 7,
    "thrashing": 2,
    "post_compaction_loss": 2,
    "scope_creep": 1,
}


def detect_failure_mode_candidates(
    steps: Sequence[Step],
    prompts: Sequence[PromptRef],
    changed_files: Sequence[ChangedFile] = (),
) -> list[Detection]:
    """Detections under :data:`CANDIDATE_THRESHOLDS` (a superset of the strict rules' modes).

    Only the thresholded rules are widened; every other mode's strict detection already is its
    candidate. Each detection's ``details`` records ``candidate_threshold``.
    """
    t = CANDIDATE_THRESHOLDS
    hits = [
        detect_retry_spiral(steps, t["retry_spiral"]),
        detect_search_loop(steps, t["search_loop"]),
        detect_thrashing(steps, t["thrashing"]),
        detect_post_compaction_loss(steps, t["post_compaction_loss"]),
        detect_scope_creep(prompts, changed_files, t["scope_creep"]),
    ]
    out: list[Detection] = []
    for h in hits:
        d = h.detection()
        if d is not None:
            d.details = {**d.details, "candidate_threshold": t[d.mode]}
            out.append(d)
    return out
