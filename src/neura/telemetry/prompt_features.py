"""Deterministic prompt-quality features for one human prompt (project 033 §2).

Pure functions, no I/O and no ML. :func:`extract_prompt_features` turns the
text of one human prompt into a :class:`PromptFeatures` record, and
:mod:`neura.telemetry.prompt_quality_derivation` writes one row per prompt to
``telemetry_fact_prompt_features`` (telemetry migration 020), keyed like
``telemetry_fact_prompts``.

Why these features. Putting a verification step in the prompt was the top
predictor of the agent's code being adopted across 265 OSS PR prompts
(arXiv 2606.19644); knowledge gaps (no file, no error, no expected result)
showed up in 44.6% of prompts from ineffective conversations vs 12.6% of
effective ones (arXiv 2501.11709). Every feature is a transparent regex /
lexicon match; every lexicon is a module constant so it can be reviewed,
tuned and re-versioned without reading the matching code.

The text is split before matching:

* **code** — fenced blocks (```` ``` ````) and inline code spans (`` `x` ``);
* **URLs** — ``http(s)://`` / ``www.`` links;
* **prose** — everything else.

Features about intent (constraints, acceptance criteria, vagueness, mood,
asks) read prose only, so ``don't`` inside a pasted snippet is not a
constraint and ``/etc/hosts`` is not the vagueness word "etc". Path refs never
read URLs, so ``https://github.com/o/r/blob/main/x.py`` is a link, not a path.
Error traces read everything (they are usually pasted in a fence).

Bump :data:`RULE_VERSION` whenever a lexicon, regex or weight changes: the
version is stored on every row so reruns and labelled samples stay
traceable.
"""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field
from typing import Any

from neura.telemetry.productivity import length_bucket

RULE_VERSION = "prompt_features.v2"

#: Matches kept per feature in :attr:`PromptFeatures.matches` (audit / labelling).
MAX_MATCHES_PER_FEATURE = 5
MAX_MATCH_CHARS = 80

#: Feature matching reads at most this many characters: the first and last
#: ``MAX_PROCESSED_CHARS // 2`` of the prompt, joined by a newline. Intent (the
#: ask, the paths, the acceptance criteria) sits at the start and the pasted
#: error or the "run the tests" line at the end; the middle of a huge paste is
#: log noise. ``chars`` / ``words`` / ``length_bin`` always use the full text.
#: Every regex below is also linear-time on its own (no overlapping unbounded
#: quantifiers, ``[ \t]`` instead of ``\s`` inside ``^``-anchored patterns),
#: so the cap bounds cost rather than being the only defence against ReDoS.
MAX_PROCESSED_CHARS = 40_000
#: At most this many path refs are blanked out of prose before identifier /
#: vagueness matching (``str.replace`` per path is O(len) each).
MAX_STRIPPED_PATHS = 200

# ---------------------------------------------------------------- lexicons

#: Directory names that make a two-segment ``a/b`` token a path even with no
#: extension and no leading ``/`` (``src/neura``), while ``and/or`` is not.
KNOWN_DIRS: frozenset[str] = frozenset(
    {
        "src",
        "lib",
        "libs",
        "tests",
        "spec",
        "app",
        "apps",
        "docs",
        "doc",
        "scripts",
        "frontend",
        "backend",
        "packages",
        "components",
        "pages",
        "api",
        "config",
        "configs",
        "migrations",
        "public",
        "server",
        "client",
        "cmd",
        "internal",
        "pkg",
        "bin",
        "tools",
        "infra",
        "deploy",
        ".github",
        ".claude",
        ".codex",
        "node_modules",
    }
)

#: File extensions that make a bare token (``config.py``) a file reference.
FILE_EXTENSIONS: frozenset[str] = frozenset(
    {
        "py",
        "pyi",
        "ts",
        "tsx",
        "js",
        "jsx",
        "mjs",
        "cjs",
        "md",
        "mdx",
        "json",
        "jsonl",
        "yaml",
        "yml",
        "toml",
        "ini",
        "cfg",
        "sql",
        "sh",
        "bash",
        "zsh",
        "rs",
        "java",
        "kt",
        "rb",
        "php",
        "swift",
        "c",
        "h",
        "cc",
        "cpp",
        "hpp",
        "cs",
        "css",
        "scss",
        "html",
        "vue",
        "svelte",
        "txt",
        "csv",
        "lock",
        "env",
        "xml",
        "proto",
        "graphql",
        "tf",
        "ipynb",
        "dockerfile",
    }
)

#: Words that must never be read as tickets even though they look like ``ABC-12``.
NON_TICKET_PREFIXES: frozenset[str] = frozenset(
    {"UTF", "ISO", "SHA", "GPT", "HTTP", "TLS", "SSL", "MP", "IPV", "PG", "ES", "COVID", "X", "H"}
)

#: Verbs (and polite request openers) that make a sentence / list item an ask.
IMPERATIVE_VERBS: frozenset[str] = frozenset(
    {
        "add",
        "fix",
        "make",
        "create",
        "update",
        "remove",
        "delete",
        "implement",
        "write",
        "run",
        "change",
        "refactor",
        "rename",
        "move",
        "use",
        "check",
        "look",
        "investigate",
        "find",
        "build",
        "deploy",
        "open",
        "review",
        "help",
        "debug",
        "replace",
        "convert",
        "extract",
        "merge",
        "push",
        "commit",
        "revert",
        "undo",
        "show",
        "explain",
        "document",
        "migrate",
        "install",
        "configure",
        "ensure",
        "verify",
        "try",
        "keep",
        "drop",
        "split",
        "rewrite",
        "clean",
        "handle",
        "generate",
        "send",
        "wire",
        "bump",
        "backfill",
        "ship",
        "summarize",
        "summarise",
        "compare",
        "analyze",
        "analyse",
        "research",
        "please",
        "do",
        "continue",
        "proceed",
        "start",
        "stop",
        "resume",
    }
)
#: Request openers that turn a question into an ask ("can you fix X?").
REQUEST_OPENERS: tuple[str, ...] = (
    "can you",
    "could you",
    "would you",
    "will you",
    "can we",
    "could we",
    "let's",
    "lets",
    "let us",
    "i want you to",
    "i need you to",
    "i'd like you to",
    "please",
)
#: Openers of a real question (asked for information, not work).
INTERROGATIVES: frozenset[str] = frozenset(
    {
        "what",
        "why",
        "how",
        "where",
        "when",
        "which",
        "who",
        "whose",
        "is",
        "are",
        "was",
        "were",
        "does",
        "do",
        "did",
        "should",
        "would",
        "could",
        "can",
        "will",
        "has",
        "have",
        "any",
    }
)

#: Vagueness lexicon (prose only). Phrases, matched on word boundaries.
VAGUE_PHRASES: tuple[str, ...] = (
    "fix it",
    "fix this",
    "fix that",
    "fix the issue",
    "fix the bug",
    "clean up",
    "cleanup",
    "clean it up",
    "better",
    "somehow",
    "etc",
    "stuff",
    "things",
    "something",
    "make it work",
    "make this work",
    "improve",
    "whatever",
    "and so on",
    "some kind of",
    "kinda",
    "sort of",
    "just work",
    "properly",
    "nicer",
    "as needed",
    "you know",
)

# ---------------------------------------------------------------- regexes

_FENCE_RE = re.compile(r"```.*?(?:```|\Z)", re.S)
_INLINE_CODE_RE = re.compile(r"`([^`\n]{1,200})`")
_URL_RE = re.compile(r"(?:https?://|www\.)[^\s<>()\[\]{}\"'`]+", re.I)

#: A slash-separated token (letters required somewhere, trailing punctuation dropped).
_SLASH_TOKEN_RE = re.compile(
    r"(?<![\w@/.:()\[\]-])(~?/|\.{1,2}/)?((?:[\w@()\[\]-][\w.@()\[\]-]*/)+[\w.@*()\[\]-]*)"
    r"|(?<![\w@/.:()\[\]-])(~/|\.{1,2}/)([\w.@*-]+)"
)
_BARE_FILE_RE = re.compile(r"(?<![\w/.-])([\w-]+(?:\.[\w-]+)*\.([A-Za-z]{1,10}))(?![\w/-])")
_PATH_LINE_SUFFIX_RE = re.compile(r":\d+(?::\d+)?$")

_SNAKE_RE = re.compile(r"\b[a-z][a-z0-9]*(?:_[a-z0-9]+)+\b")
_CAMEL_RE = re.compile(r"\b[a-z]+(?:[A-Z][a-z0-9]+)+\b")
_PASCAL_RE = re.compile(r"\b[A-Z][a-z0-9]+(?:[A-Z][a-z0-9]+)+\b")
_CALL_RE = re.compile(r"(?<![\w.])[A-Za-z_][\w.]{0,200}\(\)")

#: Strong signs of a pasted error / stack trace (checked on the whole text).
ERROR_TRACE_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"Traceback \(most recent call last\)"),
    re.compile(r'^[ \t]*File "[^"\n]{1,500}", line \d+', re.M),
    # JS/TS frame: "  at fn (file.js:1:2)" / "  at file.js:1:2". The lazy body can
    # only stop at a ":<digits>:<digits>" tail that ends the line, so each line is
    # scanned once (the old overlapping character classes backtracked quadratically).
    re.compile(r"^[ \t]+at [^\n]*?:\d+:\d+\)?[ \t]*$", re.M),
    re.compile(r"\b[A-Z][A-Za-z]*(?:Error|Exception|Failure)\b(?::|\s*\()"),
    re.compile(r"^(?:FAILED|ERROR) [\w/.-]+(?:::\w+)?", re.M),
    re.compile(r"npm ERR!|panic: |error\[E\d{4}\]|error TS\d{3,5}:|Uncaught \w+"),
    re.compile(r"^[ \t]*E[ \t]{2,}\w", re.M),
    re.compile(r"\bexit(?:ed with)? code:? [1-9]\d*\b", re.I),
    re.compile(r"\bHTTP(?:/\d(?:\.\d)?)? [45]\d\d\b|\bstatus(?: code)? [45]\d\d\b", re.I),
)

ACCEPTANCE_RE = re.compile(
    r"\b(?:should(?!\s+(?:i|we|you)\b)|must(?!\s*(?:not|n't)\b)|expect(?:ed|s)?|done when"
    r"|so that|acceptance criteria|success criteria|definition of done)\b",
    re.I,
)
VERIFICATION_RE = re.compile(
    r"\b(?:run (?:the )?(?:tests?|test suite|suite|linters?|lint|checks?|e2e)|pytest|jest"
    r"|vitest|npm test|bun test|go test|cargo test|make test|verify|verification|screenshots?"
    r"|curl|playwright|e2e|end-to-end|test (?:it|this|that)|ruff|mypy|tsc|typecheck"
    r"|make sure (?:it|the tests?|tests?) (?:works?|pass(?:es)?)|confirm (?:it|that))\b",
    re.I,
)
CONSTRAINT_RE = re.compile(
    r"(?<![\w'])(?:don['’]?t|do not|only|without|must not|mustn['’]t|never|avoid"
    r"|no need to|leave .{1,30}? (?:alone|as is|unchanged)|keep .{1,30}? unchanged)(?![\w'])",
    re.I,
)
EXAMPLE_MARKER_RE = re.compile(
    r"\b(?:e\.g\.|for example|for instance|such as|like this|example:|i\.e\.)", re.I
)
REPRO_PHRASE_RE = re.compile(
    r"\b(?:steps to reproduce|to reproduce|repro(?:duce)?:|str:|reproduction steps)"
    r"|\bexpected\b[^.\n]{0,200}\bactual\b|\bactual\b[^.\n]{0,200}\bexpected\b",
    re.I,
)
_NUMBERED_LINE_RE = re.compile(r"^[ \t]*\d{1,2}[.)][ \t]+\S", re.M)
_REPRO_ACTION_RE = re.compile(
    r"\b(?:click|open|run|go to|navigate|type|enter|call|send|load|visit|submit|press)\b", re.I
)
_LIST_ITEM_RE = re.compile(r"^[ \t]*(?:[-*•]|\d{1,2}[.)])[ \t]+(\S[^\n]*)$", re.M)

_GITHUB_LINK_RE = re.compile(r"github\.com/[\w.-]+/[\w.-]+/(?:pull|issues)/\d+", re.I)
_LINEAR_LINK_RE = re.compile(r"linear\.app/[\w-]+/issue/[A-Z]+-\d+", re.I)
_TICKET_ID_RE = re.compile(r"(?<![\w-])([A-Z][A-Z0-9]{1,9})-(\d{1,6})(?![\w-])")
_HASH_REF_RE = re.compile(r"(?:(?<=\s)|(?<=^)|(?<=\())(?:[\w.-]+/[\w.-]+)?#\d{1,6}\b", re.M)

_SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?])\s+|\n+")
_WORD_RE = re.compile(r"[A-Za-z']+")
_ALSO_RE = re.compile(r"\balso,?\s+([a-z]+)", re.I)

_VAGUE_RE = re.compile(
    r"(?<![\w-])(?:" + "|".join(re.escape(p) for p in VAGUE_PHRASES) + r")(?![\w-])", re.I
)

# ---------------------------------------------------------------- weights

#: Points added to :attr:`PromptFeatures.specificity_score` when a feature is
#: present. Sum = 100 with :data:`LENGTH_BONUS`; penalties below are then
#: subtracted and the result clamped to 0..100.
SCORE_WEIGHTS: dict[str, int] = {
    "path_ref": 15,
    "acceptance_criteria": 15,
    "verification": 15,
    "identifier_ref": 10,
    "error_trace": 10,
    "constraint": 10,
    "repro_steps": 10,
    "example": 5,
    "link_ref": 5,
}
#: Awarded when the prompt has at least :data:`LENGTH_BONUS_MIN_WORDS` words.
LENGTH_BONUS = 5
LENGTH_BONUS_MIN_WORDS = 30
#: Subtracted per vagueness hit, capped at :data:`VAGUE_PENALTY_CAP`.
VAGUE_PENALTY = 5
VAGUE_PENALTY_CAP = 20
#: Subtracted when the prompt has fewer than :data:`SHORT_PROMPT_WORDS` words.
SHORT_PENALTY = 10
SHORT_PROMPT_WORDS = 4


# ---------------------------------------------------------------- model


@dataclass
class PromptFeatures:
    """Feature record for one human prompt. Counts are distinct matches."""

    rule_version: str
    chars: int
    words: int
    length_bin: str
    mood: str  # question | imperative | mixed | statement
    path_refs: int = 0
    identifier_refs: int = 0
    has_error_trace: bool = False
    acceptance_criteria: int = 0
    verification: int = 0
    constraints: int = 0
    code_fences: int = 0
    example_markers: int = 0
    has_repro_steps: bool = False
    link_refs: int = 0
    vague_hits: int = 0
    asks: int = 0
    specificity_score: int = 0
    #: Feature -> up to :data:`MAX_MATCHES_PER_FEATURE` matched snippets.
    matches: dict[str, list[str]] = field(default_factory=dict)

    @property
    def has_example(self) -> bool:
        return self.code_fences > 0 or self.example_markers > 0

    @property
    def multiple_asks(self) -> bool:
        return self.asks >= 2

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class _Split:
    prose: str
    inline_code: list[str]
    fences: list[str]
    urls: list[str]


# ---------------------------------------------------------------- helpers


def split_text(text: str) -> _Split:
    """Separate fenced code, inline code and URLs from prose (see module doc)."""
    fences = _FENCE_RE.findall(text)
    rest = _FENCE_RE.sub("\n", text)
    inline = _INLINE_CODE_RE.findall(rest)
    rest = _INLINE_CODE_RE.sub(" ", rest)
    urls = _URL_RE.findall(rest)
    rest = _URL_RE.sub(" ", rest)
    return _Split(prose=rest, inline_code=inline, fences=fences, urls=urls)


def _distinct(items: list[str]) -> list[str]:
    seen: dict[str, None] = {}
    for item in items:
        key = item.strip()
        if key:
            seen.setdefault(key, None)
    return list(seen)


def _clip(items: list[str]) -> list[str]:
    return [i[:MAX_MATCH_CHARS] for i in items[:MAX_MATCHES_PER_FEATURE]]


def _has_extension(token: str) -> bool:
    base = token.rstrip("/").rsplit("/", 1)[-1]
    if "." not in base.strip("."):
        return base.lower() in {"dockerfile", "makefile", "procfile", "justfile"}
    return base.rsplit(".", 1)[-1].lower() in FILE_EXTENSIONS


def extract_path_refs(text: str) -> list[str]:
    """Distinct file / directory references in ``text``, URLs excluded.

    A slash token is a path when it has a known file extension, starts with
    ``/`` / ``./`` / ``../`` / ``~/`` and has two or more segments, has three
    or more segments, or starts with a :data:`KNOWN_DIRS` name. A bare token
    is a path when it ends in a known extension (``config.py``). Line
    suffixes (``app.py:42``) are dropped. ``and/or``, ``1/2`` and ``/review``
    are not paths.
    """
    if not text:
        return []
    body = _URL_RE.sub(" ", text)
    found: list[str] = []
    for m in _SLASH_TOKEN_RE.finditer(body):
        lead = m.group(1) or m.group(3) or ""
        rest = (m.group(2) or m.group(4) or "").rstrip(".,;:!?'\"")
        if rest.endswith(")") and rest.count(")") > rest.count("("):
            rest = rest[:-1]
        rest = _PATH_LINE_SUFFIX_RE.sub("", rest)
        if not re.search(r"[A-Za-z]", rest):
            continue
        segments = [s for s in rest.split("/") if s]
        if not segments:
            continue
        is_path = (
            _has_extension(rest)
            or (lead and len(segments) >= 2)
            or (lead in ("./", "../", "~/") and len(segments) >= 1)
            or len(segments) >= 3
            or segments[0].lower() in KNOWN_DIRS
        )
        if is_path:
            found.append(lead + rest)
    spans = [(m.start(), m.end()) for m in _SLASH_TOKEN_RE.finditer(body)]
    for m in _BARE_FILE_RE.finditer(body):
        if any(a <= m.start() < b for a, b in spans):
            continue
        token = _PATH_LINE_SUFFIX_RE.sub("", m.group(1))
        if m.group(2).lower() in FILE_EXTENSIONS and re.search(r"[A-Za-z]", token.split(".")[0]):
            found.append(token)
    return _distinct(found)


def _strip_paths(prose: str, paths: list[str]) -> str:
    """``prose`` with every path ref blanked (so ``/etc/hosts`` is not the word etc)."""
    for path in sorted(paths[:MAX_STRIPPED_PATHS], key=len, reverse=True):
        prose = prose.replace(path, " ")
    return prose


def _identifiers(inline_code: list[str], prose: str) -> list[str]:
    found = [c for c in inline_code if c.strip()]
    for rx in (_SNAKE_RE, _CAMEL_RE, _PASCAL_RE, _CALL_RE):
        found.extend(rx.findall(prose))
    return _distinct(found)


def _error_matches(text: str) -> list[str]:
    hits: list[str] = []
    for rx in ERROR_TRACE_PATTERNS:
        m = rx.search(text)
        if m:
            hits.append(m.group(0).strip())
    return hits


def _links(split: _Split, text: str) -> list[str]:
    found: list[str] = []
    for url in split.urls:
        m = _GITHUB_LINK_RE.search(url) or _LINEAR_LINK_RE.search(url)
        if m:
            found.append(m.group(0))
    for m in _TICKET_ID_RE.finditer(split.prose):
        if m.group(1).upper() not in NON_TICKET_PREFIXES:
            found.append(m.group(0))
    found.extend(m.group(0) for m in _HASH_REF_RE.finditer(split.prose))
    return _distinct(found)


def _repro(prose: str, text: str) -> list[str]:
    hits = [m.group(0) for m in REPRO_PHRASE_RE.finditer(prose)]
    numbered = _NUMBERED_LINE_RE.findall(text)
    if len(numbered) >= 2 and _REPRO_ACTION_RE.search(prose) and _error_matches(text):
        hits.append("numbered steps + error")
    return hits


def _sentences(prose: str) -> list[str]:
    return [s.strip() for s in _SENTENCE_SPLIT_RE.split(prose) if s and s.strip()]


def _first_words(sentence: str, n: int = 4) -> list[str]:
    return [w.lower() for w in _WORD_RE.findall(sentence)[:n]]


def _is_request(sentence: str) -> bool:
    low = sentence.lower().lstrip("-*•0123456789.) ")
    if low.startswith(REQUEST_OPENERS):
        return True
    if low.rstrip().endswith("?"):
        return False
    words = _first_words(low, 1)
    return bool(words) and words[0] in IMPERATIVE_VERBS


def _is_question(sentence: str) -> bool:
    if not sentence.rstrip().endswith("?"):
        return False
    low = sentence.lower().lstrip("-*•0123456789.) ")
    return not low.startswith(REQUEST_OPENERS)


def _mood(sentences: list[str]) -> str:
    q = any(_is_question(s) for s in sentences)
    i = any(_is_request(s) for s in sentences)
    if q and i:
        return "mixed"
    if q:
        return "question"
    if i:
        return "imperative"
    return "statement"


def _asks(prose: str) -> list[str]:
    """Units (list items / sentences) that ask for work, plus mid-sentence ``also`` asks."""
    asks: list[str] = []
    items = [m.group(1) for m in _LIST_ITEM_RE.finditer(prose)]
    body = _LIST_ITEM_RE.sub("\n", prose)
    for unit in items + _sentences(body):
        if _is_request(unit):
            asks.append(unit)
    for m in _ALSO_RE.finditer(prose):
        if m.group(1).lower() in IMPERATIVE_VERBS:
            asks.append(m.group(0))
    return asks


def score(features: PromptFeatures) -> int:
    """The transparent 0..100 specificity score (weights: :data:`SCORE_WEIGHTS`)."""
    present = {
        "path_ref": features.path_refs > 0,
        "acceptance_criteria": features.acceptance_criteria > 0,
        "verification": features.verification > 0,
        "identifier_ref": features.identifier_refs > 0,
        "error_trace": features.has_error_trace,
        "constraint": features.constraints > 0,
        "repro_steps": features.has_repro_steps,
        "example": features.has_example,
        "link_ref": features.link_refs > 0,
    }
    total = sum(SCORE_WEIGHTS[k] for k, v in present.items() if v)
    if features.words >= LENGTH_BONUS_MIN_WORDS:
        total += LENGTH_BONUS
    total -= min(VAGUE_PENALTY_CAP, VAGUE_PENALTY * features.vague_hits)
    if features.words < SHORT_PROMPT_WORDS:
        total -= SHORT_PENALTY
    return max(0, min(100, total))


# ---------------------------------------------------------------- entry point


def _cap(text: str) -> str:
    """``text`` limited to :data:`MAX_PROCESSED_CHARS` (head + tail, see its doc)."""
    if len(text) <= MAX_PROCESSED_CHARS:
        return text
    half = MAX_PROCESSED_CHARS // 2
    return text[:half] + "\n" + text[-half:]


def extract_prompt_features(text: str) -> PromptFeatures:
    """Compute every feature (and the score) for one human prompt's text."""
    full = text or ""
    text = _cap(full)
    split = split_text(text)
    prose = split.prose
    non_url = _URL_RE.sub(" ", text)
    paths = extract_path_refs(non_url)
    bare = _strip_paths(prose, paths)
    idents = _identifiers(split.inline_code, bare)
    errors = _error_matches(text)
    acceptance = [m.group(0) for m in ACCEPTANCE_RE.finditer(prose)]
    verification = [
        m.group(0) for chunk in (prose, *split.inline_code) for m in VERIFICATION_RE.finditer(chunk)
    ]
    constraints = [m.group(0) for m in CONSTRAINT_RE.finditer(prose)]
    examples = [m.group(0) for m in EXAMPLE_MARKER_RE.finditer(prose)]
    repro = _repro(prose, text)
    links = _links(split, text)
    vague = [m.group(0) for m in _VAGUE_RE.finditer(bare)]
    asks = _asks(prose)
    sentences = _sentences(prose)
    words = len(full.split())
    feats = PromptFeatures(
        rule_version=RULE_VERSION,
        chars=len(full),
        words=words,
        length_bin=length_bucket(len(full)),
        mood=_mood(sentences),
        path_refs=len(paths),
        identifier_refs=len(idents),
        has_error_trace=bool(errors),
        acceptance_criteria=len(acceptance),
        verification=len(verification),
        constraints=len(constraints),
        code_fences=len(split.fences),
        example_markers=len(examples),
        has_repro_steps=bool(repro),
        link_refs=len(links),
        vague_hits=len(vague),
        asks=len(asks),
    )
    feats.matches = {
        k: _clip(v)
        for k, v in (
            ("path_refs", paths),
            ("identifier_refs", idents),
            ("error_trace", errors),
            ("acceptance_criteria", acceptance),
            ("verification", verification),
            ("constraints", constraints),
            ("examples", examples),
            ("repro_steps", repro),
            ("link_refs", links),
            ("vague", vague),
            ("asks", asks),
        )
        if v
    }
    feats.specificity_score = score(feats)
    return feats
