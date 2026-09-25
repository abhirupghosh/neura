"""Deterministic classification of PR review comments (Project 033, spec §4).

Pure function, no I/O: :func:`classify_comment` maps one cached
``github_pr_comments`` row (plus a little thread context) to exactly one
class. The first matching rule wins, in this order::

    excluded (CI bot / empty / PR author's own comment)
    ai-summary (reviewer walkthroughs: counted as ``other``)
    spec_mismatch → AI structured tag → defect → missing_tests → design
    → docs → nit → question → ack → other

``spec_mismatch`` runs before AI tags on purpose: a Greptile ``P1`` that
says "the ticket asks for X" is a requirements miss, not a code defect.
Every other keyword rule runs after the AI tag, because a structured
severity marker is the reviewer's own label and beats our regexes.

Before matching, the body is *cleaned*: fenced code blocks (including
```` ```suggestion ```` blocks, recorded as ``has_suggestion``), quoted
lines (``> …``), HTML comments, ``<details>`` bodies, inline code and
image/badge markup are removed. Quoted reviewer text therefore never
re-classifies a reply, and a word inside a code sample never fires a rule.

Every result carries the matched ``rule_id`` and :data:`RULE_VERSION`.
**Any change to a pattern, the rule order, or the cleaning step must bump
``RULE_VERSION``** — ``scripts/backfill_comment_facts.py`` reclassifies
every fact row stamped with an older version.

Classes (constrained by ``ck_github_pr_comment_facts_class`` in migration
``076``): see :data:`COMMENT_CLASSES`. ``excluded`` rows are kept in the
facts table (so the backfill does not revisit them) but must be filtered
out of every aggregate; the rollup view does so.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

#: Bump on ANY rule / order / cleaning change. The backfill reclassifies
#: rows whose ``rule_version`` is lower.
RULE_VERSION = 1

#: Review-feedback classes, in first-match-wins order (spec §4).
FEEDBACK_CLASSES: tuple[str, ...] = (
    "spec_mismatch",
    "defect",
    "missing_tests",
    "design",
    "docs",
    "nit",
    "question",
    "ack",
    "other",
)

#: Every class a fact row may carry. Must match the migration 076 CHECK.
COMMENT_CLASSES: frozenset[str] = frozenset({*FEEDBACK_CLASSES, "excluded"})


@dataclass(frozen=True)
class CommentInput:
    """The fields of one comment the classifier looks at.

    ``kind`` is ``issue_comment`` / ``review_comment`` / ``review``;
    ``state`` is the lowercased review state for ``kind='review'``.
    ``pr_author_login`` is the thread context that marks the PR author's
    own replies as non-feedback.
    """

    body: str | None
    kind: str
    reviewer_kind: str = "unknown"
    author_login: str | None = None
    is_bot: bool = False
    state: str | None = None
    path: str | None = None
    line: int | None = None
    in_reply_to_id: int | None = None
    pr_author_login: str | None = None


@dataclass(frozen=True)
class Classification:
    comment_class: str
    rule_id: str
    rule_version: int
    has_suggestion: bool


# ---------------------------------------------------------------------------
# Cleaning
# ---------------------------------------------------------------------------

_SUGGESTION_RE = re.compile(r"```[ \t]*suggestion\b", re.IGNORECASE)
_FENCE_RE = re.compile(r"(```|~~~).*?(\1|\Z)", re.DOTALL)
_HTML_COMMENT_RE = re.compile(r"<!--.*?(-->|\Z)", re.DOTALL)
_DETAILS_RE = re.compile(r"<details\b.*?(</details>|\Z)", re.DOTALL | re.IGNORECASE)
_IMG_RE = re.compile(r"<img\b[^>]*>|!\[[^\]]*\]\([^)]*\)", re.IGNORECASE)
_TAG_RE = re.compile(r"</?[a-zA-Z][^>]*>")
_INLINE_CODE_RE = re.compile(r"`[^`\n]*`")
_QUOTE_LINE_RE = re.compile(r"^[ \t]*>.*$", re.MULTILINE)


def has_suggestion_block(body: str | None) -> bool:
    """Whether the body carries a GitHub ```` ```suggestion ```` block."""
    return bool(body and _SUGGESTION_RE.search(body))


def clean_body(body: str | None) -> str:
    """Strip everything that is not the reviewer's own prose."""
    if not body:
        return ""
    text = _HTML_COMMENT_RE.sub(" ", body)
    text = _FENCE_RE.sub(" ", text)
    text = _DETAILS_RE.sub(" ", text)
    text = _QUOTE_LINE_RE.sub(" ", text)
    text = _IMG_RE.sub(" ", text)
    text = _TAG_RE.sub(" ", text)
    text = _INLINE_CODE_RE.sub(" ", text)
    return re.sub(r"\s+", " ", text).strip()


# ---------------------------------------------------------------------------
# AI-reviewer structure (matched against the RAW body: the markers live in
# HTML / emphasis markup that cleaning removes)
# ---------------------------------------------------------------------------

# Whole-PR walkthroughs. They mention "bug", "tests", … while describing
# the PR, so they must never reach the keyword rules.
_AI_SUMMARY_RULES: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("ai.greptile.summary", re.compile(r"greptile summary|confidence score:\s*\d", re.I)),
    (
        "ai.coderabbit.summary",
        re.compile(
            r"auto-generated comment: (summarize|release notes) by coderabbit"
            r"|actionable comments posted:\s*\d|^#+\s*walkthrough\b",
            re.I | re.M,
        ),
    ),
    ("ai.copilot.summary", re.compile(r"^#+\s*pull request overview\b", re.I | re.M)),
)

# Per-finding severity / category markers → class.
_AI_TAG_RULES: tuple[tuple[str, re.Pattern[str], str], ...] = (
    # Greptile badges: <img alt="P1" src=".../badges/p1.svg">.
    ("ai.greptile.p0_p1", re.compile(r"badges/p[01]\.svg|alt=\"p[01]\"", re.I), "defect"),
    ("ai.greptile.p2", re.compile(r"badges/p2\.svg|alt=\"p2\"", re.I), "defect"),
    ("ai.greptile.p3", re.compile(r"badges/p3\.svg|alt=\"p3\"", re.I), "nit"),
    # Greptile legacy inline prefixes.
    ("ai.greptile.logic", re.compile(r"^\s*\*\*(logic|syntax):\*\*", re.I), "defect"),
    ("ai.greptile.style", re.compile(r"^\s*\*\*style:\*\*", re.I), "nit"),
    # CodeRabbit category line: _⚠️ Potential issue_ | _🟠 Major_ ...
    ("ai.coderabbit.potential_issue", re.compile(r"_\W*potential issue_", re.I), "defect"),
    ("ai.coderabbit.refactor", re.compile(r"_\W*refactor suggestion_", re.I), "design"),
    ("ai.coderabbit.nitpick", re.compile(r"_\W*nitpick\b[^_]*_", re.I), "nit"),
    # Cursor Bugbot findings.
    ("ai.bugbot.bug", re.compile(r"BUGBOT_BUG_ID|^#+\s*bug:", re.I | re.M), "defect"),
    # Copilot marks low-priority remarks with a leading [nitpick].
    ("ai.copilot.nitpick", re.compile(r"^\s*\[nitpick\]", re.I), "nit"),
)


# ---------------------------------------------------------------------------
# Keyword rules (matched against the CLEANED, lowercased body)
# ---------------------------------------------------------------------------

_NEGATED_DEFECT_RE = re.compile(
    r"\b(no|not an?|isn't an?|without any|nothing)\s+(real\s+)?(bug|issue|problem|wrong)\b"
)

_KEYWORD_RULES: tuple[tuple[str, str, re.Pattern[str]], ...] = (
    (
        "spec_mismatch.phrase",
        "spec_mismatch",
        re.compile(
            r"not what (i|we|they|was|were) (asked|wanted|meant|agreed)"
            r"|out of scope|scope creep"
            r"|the (ticket|issue|spec|requirements?|design doc|prd) (says|asks|said|asked|requires)"
            r"|misunderstood|misread the (ticket|issue|spec|requirement)"
            r"|(doesn't|does not|don't|do not) match the (spec|ticket|issue|requirements?)"
            r"|acceptance criteria"
        ),
    ),
    (
        "defect.keyword",
        "defect",
        re.compile(
            r"\b(bugs?|buggy|crash(es|ed|ing)?|broken|breaks|regression|race condition"
            r"|deadlock|memory leak|leaks?|off[- ]by[- ]one|null pointer|npe"
            r"|incorrect(ly)?|wrong|will fail|would fail|fails? (to|when|if)"
            r"|throws?|unhandled|exception|infinite loop|vulnerab\w*|injection"
            r"|security (issue|hole|risk)|data loss|corrupt\w*|never (be )?(called|reached|set)"
            r"|undefined behaviou?r|typeerror|keyerror|attributeerror|n\+1)\b"
        ),
    ),
    (
        "missing_tests.keyword",
        "missing_tests",
        re.compile(
            r"\b(add|adding|missing|need|needs|no|without|write|include)\b[\w\s,']{0,25}"
            r"\b(tests?|test cases?|test coverage|unit tests?|regression tests?|specs?)\b"
            r"|\buntested\b|\bnot (covered|tested)\b|\bcoverage\b"
        ),
    ),
    (
        "design.keyword",
        "design",
        re.compile(
            r"\b(refactor\w*|abstraction|coupl\w+|separation of concerns|single responsibility"
            r"|duplicat\w+|reuse|architecture|over-?engineer\w*|layering"
            r"|extract (this|it|that)|move (this|it|that) (to|into)"
            r"|should (live|belong|be moved) (in|to)|belongs? in"
            r"|consider (using|extracting|moving|splitting)|split (this|it) (up|into)"
            r"|simplif(y|ied|ication)|too complex|god (class|object))\b"
        ),
    ),
    (
        "docs.keyword",
        "docs",
        re.compile(
            r"\b(docstrings?|documentation|document (this|it|that|why)|readme|changelog"
            r"|jsdoc|add a comment|comment explaining|explain(ing)? (why|what) in a comment"
            r"|outdated comment|stale comment|update the docs)\b"
        ),
    ),
    (
        "nit.keyword",
        "nit",
        re.compile(
            r"(^|[\s(\[])nit(pick)?s?\b|\bnitpick\w*|\bminor:|\bstyle\b|\bformatting\b"
            r"|\bwhitespace\b|\btypos?\b|\brename\b|\bnaming\b|\bindent\w*|\btrailing\b"
            r"|\blint\w*\b|\bunused (import|variable)s?\b|\bspelling\b"
        ),
    ),
    (
        "question.mark",
        "question",
        re.compile(r"\?\s*$|\?\s+\S|^(why|what|how|is|are|does|do|can|could|should|would)\b"),
    ),
    (
        "ack.phrase",
        "ack",
        re.compile(
            r"^(lgtm|looks good|looks great|thanks|thank you|ty|nice|great|awesome|approved"
            r"|ship it|\+1|👍|🚀|done|fixed|sgtm|makes sense)(?!\w)"
        ),
    ),
)

# An ack must be short; "looks good, but this crashes…" already matched
# defect, and a long "thanks" preamble usually wraps real feedback.
_ACK_MAX_WORDS = 12


def _excluded(c: CommentInput, raw: str) -> str | None:
    if c.reviewer_kind == "ci_bot":
        return "excluded.ci_bot"
    if (
        c.pr_author_login
        and c.author_login
        and c.author_login.lower() == c.pr_author_login.lower()
        and c.reviewer_kind != "ai_reviewer"
    ):
        return "excluded.pr_author"
    if not raw.strip():
        if c.kind == "review" and c.state == "approved":
            return None  # classified as ack below
        return "excluded.empty"
    return None


def classify_comment(c: CommentInput) -> Classification:
    """Classify one comment. Deterministic; first match wins."""
    raw = c.body or ""
    suggestion = has_suggestion_block(raw)

    def result(cls: str, rule: str) -> Classification:
        return Classification(cls, rule, RULE_VERSION, suggestion)

    excluded = _excluded(c, raw)
    if excluded:
        return result("excluded", excluded)
    if not raw.strip():
        return result("ack", "ack.review_approved_empty")

    for rule_id, pattern in _AI_SUMMARY_RULES:
        if pattern.search(raw):
            return result("other", rule_id)

    text = clean_body(raw).lower()

    spec_rule = _KEYWORD_RULES[0]
    if spec_rule[2].search(text):
        return result(spec_rule[1], spec_rule[0])

    for rule_id, pattern, cls in _AI_TAG_RULES:
        if pattern.search(raw):
            return result(cls, rule_id)

    for rule_id, cls, pattern in _KEYWORD_RULES[1:]:
        if cls == "defect" and pattern.search(text):
            if _NEGATED_DEFECT_RE.search(text) and not _strip_negated(text, pattern):
                continue
            return result(cls, rule_id)
        if cls == "ack":
            if len(text.split()) <= _ACK_MAX_WORDS and pattern.search(text):
                return result(cls, rule_id)
            continue
        if cls != "defect" and pattern.search(text):
            return result(cls, rule_id)

    if suggestion:
        return result("nit", "nit.suggestion_only")
    if c.kind == "review" and c.state == "approved":
        return result("ack", "ack.review_approved")
    return result("other", "other.fallthrough")


def _strip_negated(text: str, pattern: re.Pattern[str]) -> bool:
    """Whether a defect keyword survives once negated phrases are removed."""
    return bool(pattern.search(_NEGATED_DEFECT_RE.sub(" ", text)))
