"""Recurring review themes and draft rules (project 033, ``insights-ui.md`` "GET /themes").

Deterministic, no model calls. Every eligible review comment gets:

* a ``slip_type`` from a curated lexicon run over the cleaned comment body
  (:func:`neura.github.comment_classifier.clean_body`) plus the classifier's ``rule_id``
  and ``class`` (``missing_tests`` → ``tests_missing``);
* a ``path_area``: the first two directories of the commented file plus its extension
  (``src/neura/server/api.py`` → ``src/neura/*.py``); comments with no path go to
  ``(general)``.

Comments are clustered on ``(slip_type, path_area)``; a cluster is kept when it has at
least :data:`MIN_COMMENTS` comments across :data:`MIN_PRS` PRs, and ranked by::

    score = n_comments_90d × (0.5 + preventable_share) × exp(-age_days / 30) × (1 + ln(n_prs))

Each kept theme carries a template-filled draft rule (:func:`draft_for`): the rule
sentence and a runnable check per ``slip_type``, the counts, a Do / Don't built from the
most typical exemplar (highest mean token-set Jaccard to the others) and three PR links.
Drafts are suggestions a person copies; nothing is applied automatically.
"""

from __future__ import annotations

import hashlib
import math
import re
import shlex
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

import yaml

from neura.github.comment_classifier import clean_body

MIN_COMMENTS = 3
#: Catch-all slip type; never becomes a theme (no shared fix to draft a rule from).
UNTHEMED_SLIP = "other"
MIN_PRS = 2
DEFAULT_WINDOW = timedelta(days=90)
RECENCY_DAYS = 30.0
PREVENTABLE_THRESHOLD = 0.5
MAX_EXEMPLARS = 3
#: Comments per cluster the (quadratic) typicality ranking looks at; a deterministic
#: sample by stable hash of the comment id.
MAX_TYPICALITY_SAMPLE = 60
PREVIEW_CHARS = 280
GENERAL_AREA = "(general)"

SLIP_TYPES: tuple[str, ...] = (
    "null_handling",
    "error_handling",
    "concurrency",
    "async_await",
    "sql_query",
    "security_input",
    "type_contract",
    "resource_cleanup",
    "tests_missing",
    "performance",
    "other",
)

SLIP_LABELS: dict[str, str] = {
    "null_handling": "Null / missing-value handling",
    "error_handling": "Error handling",
    "concurrency": "Concurrency and shared state",
    "async_await": "Async / await misuse",
    "sql_query": "SQL and query correctness",
    "security_input": "Untrusted input and security",
    "type_contract": "Type and API contract",
    "resource_cleanup": "Resource cleanup",
    "tests_missing": "Missing tests",
    "performance": "Performance",
    "other": "Other review findings",
}

# Order matters: first match wins, most specific first. Every pattern runs over the
# cleaned, lowercased body (quotes, fences and inline code already stripped), so code
# the reviewer pasted cannot trigger a type. Patterns are linear-time (no nested
# quantifiers over the same input).
_LEXICON: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "security_input",
        re.compile(
            r"\b(sql injection|injection|xss|csrf|ssrf|path traversal|directory traversal"
            r"|untrusted|unsanitized|unsanitised|sanitiz\w*|sanitis\w*|escap(e|ing) (the )?"
            r"(user )?input|user[- ]controlled|secrets?|credentials?|api keys?"
            r"|tokens? (leak|in log)"
            r"|auth(entication|orization)? (bypass|check)|privilege|permission check|open redirect"
            r"|vulnerab\w*|security (issue|hole|risk))\b"
        ),
    ),
    (
        "concurrency",
        re.compile(
            r"\b(race conditions?|racy|data race|deadlocks?|thread[- ]safe\w*|not thread|mutex"
            r"|locks?|locking|atomic(ally)?|concurrent(ly)?|concurrency|toctou|lost update"
            r"|double[- ](submit|write|insert)|idempoten\w*)\b"
        ),
    ),
    (
        "async_await",
        re.compile(
            r"\b(await|awaited|not awaited|missing await|unawaited|coroutine|event loop"
            r"|blocking call|blocks the (event )?loop|asyncio|promise|then\(\)"
            r"|async (function|call))"
            r"\b"
        ),
    ),
    (
        "sql_query",
        re.compile(
            r"\b(sql|query|queries|select \*|where clause|missing index|full (table )?scan"
            r"|transaction|n\+1|placeholders?|parameteri[sz]ed|on conflict|upsert)\b"
        ),
    ),
    (
        "null_handling",
        re.compile(
            r"\b(null|nil|undefined|nonetype|nullable|optional (value|field|param\w*)"
            r"|null pointer|npe|could be empty|may be empty|empty (list|string|array|dict)"
            r"|missing key|keyerror|falsy)\b"
            r"|\bnone\b(?! of\b)"
        ),
    ),
    (
        "resource_cleanup",
        re.compile(
            r"\b(leaks?|leaking|memory leak|not closed|never closed|isn't closed|cleanup|clean up"
            r"|close (the|this|that) (file|connection|session|client|handle|stream|cursor)"
            r"|context manager|dispose|finally block|file handles?|connections? (pool|leak)"
            r"|unsubscribe|teardown)\b"
        ),
    ),
    (
        "error_handling",
        re.compile(
            r"\b(exceptions?|bare except|try/except|try-except|catch(es|ing)?|swallow\w*|unhandled"
            r"|raises? (an? )?(\w+ )?(error|exception)|throws?|error handling|error path"
            r"|retr(y|ies)|timeouts?|fallback"
            r"|fail(s|ure)? silently|silently (fail|ignore)\w*)\b"
        ),
    ),
    (
        "type_contract",
        re.compile(
            r"\b(type hints?|typing|mypy|typeerror|wrong type|return type|signature|contract"
            r"|schema|pydantic|serializ\w*|serialis\w*|breaking change|backwards?[- ]compat\w*"
            r"|api shape|response shape|interface)\b"
        ),
    ),
    (
        "tests_missing",
        re.compile(
            r"\b(add|adding|missing|need|needs|no|without|write|include)\b[\w\s,']{0,25}"
            r"\b(tests?|test cases?|coverage|unit tests?|regression tests?)\b"
            r"|\buntested\b|\bnot (covered|tested)\b"
        ),
    ),
    (
        "performance",
        re.compile(
            r"\b(performance|perf|slow|slower|latency|o\(n\^?2\)|quadratic|expensive|hot path"
            r"|cache|caching|memoi[sz]\w*|allocat\w*|batch(ing)?|inefficient|unbounded)\b"
        ),
    ),
)

#: Classifier ``rule_id`` / ``class`` hints applied when the lexicon finds nothing.
_CLASS_HINTS: dict[str, str] = {"missing_tests": "tests_missing"}

RULE_SENTENCES: dict[str, str] = {
    "null_handling": (
        "Handle missing values explicitly: check for None / null / empty before using a value "
        "that can be absent, and say what happens when it is."
    ),
    "error_handling": (
        "Never swallow errors: catch the narrowest exception, log it with context, and either "
        "re-raise or return an explicit error the caller must handle."
    ),
    "concurrency": (
        "Treat shared state as concurrent: guard read-modify-write sequences with a lock, a "
        "transaction or an atomic operation, and make retried writes idempotent."
    ),
    "async_await": (
        "Await every coroutine and never call blocking I/O on the event loop; use the async "
        "client or run it in a thread."
    ),
    "sql_query": (
        "Write queries with bound parameters, scope them with the right WHERE / JOIN, and check "
        "the plan for indexes and N+1 loops before merging."
    ),
    "security_input": (
        "Treat all external input as untrusted: validate and bound it at the boundary, never "
        "interpolate it into SQL, shell or paths, and keep secrets out of logs."
    ),
    "type_contract": (
        "Keep types and API shapes stable: annotate signatures, validate at the boundary, and "
        "update every caller and schema in the same change."
    ),
    "resource_cleanup": (
        "Release every resource you acquire: use a context manager or finally block for files, "
        "connections, locks and subscriptions."
    ),
    "tests_missing": (
        "Ship a test with every behaviour change: cover the new path and the failure case the "
        "change could break."
    ),
    "performance": (
        "Keep hot paths bounded: avoid per-item queries or calls inside loops, cap unbounded "
        "work, and batch or cache repeated lookups."
    ),
    "other": (
        "Before opening the PR, re-read the diff against the recurring review findings below "
        "and fix the same class of issue proactively."
    ),
}

DO_SENTENCES: dict[str, str] = {
    "null_handling": "Guard the absent case first and return or raise with a clear message.",
    "error_handling": "Catch the specific exception, log it with context, then re-raise or "
    "return an explicit error.",
    "concurrency": "Wrap the read-modify-write in a lock or a single atomic statement.",
    "async_await": "`await` the call (or offload blocking work with `asyncio.to_thread`).",
    "sql_query": "Use bound parameters and one set-based query instead of a per-row loop.",
    "security_input": "Validate and bound the input where it enters, then pass it as a parameter.",
    "type_contract": "Annotate the signature and update every caller and schema together.",
    "resource_cleanup": "Acquire the resource in a `with` block so it is always released.",
    "tests_missing": "Add a test that fails without the change and passes with it.",
    "performance": "Batch the lookups outside the loop and cap the work.",
    "other": "Address the reviewer's point before requesting review.",
}

#: Runnable check per slip type; ``{dir}`` is the theme's directory (``.`` for general).
CHECKS: dict[str, str] = {
    "null_handling": r"rg -n '\.get\(|Optional\[|\| None' {dir}",
    "error_handling": r"rg -n 'except Exception|except:|catch \(e\) \{\s*\}|pass$' {dir}",
    "concurrency": r"rg -n 'global |threading|asyncio\.Lock|SELECT .* FOR UPDATE' {dir}",
    "async_await": r"rg -n 'requests\.|time\.sleep\(|open\(' {dir}",
    "sql_query": r"rg -n 'f\"SELECT|f\"INSERT|f\"UPDATE|\.format\(.*(SELECT|WHERE)' {dir}",
    "security_input": r"rg -n 'shell=True|eval\(|f\"SELECT|os\.path\.join\(.*request' {dir}",
    "type_contract": "uv run mypy {dir}",
    "resource_cleanup": r"rg -n 'open\(|connect\(|acquire\(' {dir}",
    "tests_missing": "git diff --stat origin/main -- {dir} tests/",
    "performance": r"rg -n 'for .* in .*:\s*$' -A3 {dir}",
    "other": "git diff origin/main -- {dir}",
}

_TOKEN_RE = re.compile(r"[a-z][a-z0-9_]{2,}")
_SENTENCE_RE = re.compile(r"(?<=[.!?])\s+")
_STOPWORDS = frozenset(
    [
        "the",
        "and",
        "for",
        "this",
        "that",
        "with",
        "you",
        "are",
        "not",
        "but",
        "can",
        "should",
        "would",
        "could",
        "will",
        "from",
        "have",
        "has",
        "was",
        "were",
        "been",
        "into",
        "when",
        "then",
        "than",
        "here",
        "there",
        "what",
        "which",
        "while",
        "also",
        "only",
        "just",
        "its",
        "it's",
        "use",
        "using",
        "used",
    ]
)


# ---------------------------------------------------------------------------
# Classification
# ---------------------------------------------------------------------------


def slip_type(body: str | None, *, rule_id: str | None = None, cls: str | None = None) -> str:
    """Curated slip type for one comment. Deterministic; first lexicon match wins."""
    text = clean_body(body).lower()
    for name, pattern in _LEXICON:
        if pattern.search(text):
            return name
    for hint in (cls, (rule_id or "").split(".")[0]):
        if hint in _CLASS_HINTS:
            return _CLASS_HINTS[hint]
    return "other"


def path_area(path: str | None) -> str:
    """First two directories + extension: ``src/neura/server/api.py`` → ``src/neura/*.py``."""
    if not path:
        return GENERAL_AREA
    parts = [p for p in path.strip("/").split("/") if p]
    if not parts:
        return GENERAL_AREA
    name = parts[-1]
    ext = name.rsplit(".", 1)[1] if "." in name.lstrip(".") else ""
    dirs = parts[:-1][:2]
    star = f"*.{ext}" if ext else "*"
    return "/".join([*dirs, star])


def path_glob(area: str) -> str:
    """Glob a rule applies to: ``src/neura/*.py`` → ``src/neura/**/*.py``."""
    if area == GENERAL_AREA:
        return "**/*"
    head, _, tail = area.rpartition("/")
    return f"{head}/**/{tail}" if head else f"**/{tail}"


def area_dir(area: str) -> str:
    if area == GENERAL_AREA:
        return "."
    head, _, _ = area.rpartition("/")
    return head or "."


def theme_id(slip: str, area: str) -> str:
    return hashlib.sha1(f"{slip}|{area}".encode()).hexdigest()[:12]


def tokens(text: str) -> frozenset[str]:
    return frozenset(t for t in _TOKEN_RE.findall(text.lower()) if t not in _STOPWORDS)


def jaccard(a: frozenset[str], b: frozenset[str]) -> float:
    if not a and not b:
        return 0.0
    return len(a & b) / len(a | b)


def typicality_order(bodies: Sequence[str]) -> list[int]:
    """Indexes by mean token-set Jaccard to the others, most typical first (ties: index)."""
    toks = [tokens(clean_body(b)) for b in bodies]
    n = len(toks)
    scores = []
    for i in range(n):
        s = sum(jaccard(toks[i], toks[j]) for j in range(n) if j != i)
        scores.append(s / (n - 1) if n > 1 else 0.0)
    return sorted(range(n), key=lambda i: (-scores[i], i))


def preview(body: str | None, limit: int = PREVIEW_CHARS) -> str:
    text = " ".join(clean_body(body).split())
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def first_sentence(body: str | None, limit: int = 200) -> str:
    text = " ".join(clean_body(body).split())
    sentence = _SENTENCE_RE.split(text, maxsplit=1)[0] if text else ""
    return sentence if len(sentence) <= limit else sentence[: limit - 1].rstrip() + "…"


# ---------------------------------------------------------------------------
# Clustering
# ---------------------------------------------------------------------------


@dataclass
class _Cluster:
    slip: str
    area: str
    comments: list[Mapping[str, Any]] = field(default_factory=list)


def _as_utc(value: Any) -> datetime | None:
    if not isinstance(value, datetime):
        return None
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


def _pr_key(c: Mapping[str, Any]) -> tuple[str, int]:
    return (str(c.get("repo_full_name") or ""), int(c.get("pr_number") or 0))


def score(n_comments: int, preventable_share: float, age_days: float, n_prs: int) -> float:
    return (
        n_comments
        * (0.5 + preventable_share)
        * math.exp(-max(age_days, 0.0) / RECENCY_DAYS)
        * (1 + math.log(max(n_prs, 1)))
    )


def build_themes(
    comments: Iterable[Mapping[str, Any]],
    *,
    now: datetime,
    repo: str | None = None,
    limit: int | None = None,
) -> list[dict[str, Any]]:
    """Cluster, filter and rank eligible review comments into themes.

    Each comment mapping needs ``comment_id, body, path, ts, repo_full_name, pr_number,
    pr_url, pr_author, addressed, preventable_p, linked`` (``linked``: it has an
    originating-session evaluation) and optionally ``rule_id`` / ``class``.
    """
    now = _as_utc(now) or datetime.now(UTC)
    clusters: dict[tuple[str, str], _Cluster] = {}
    for c in comments:
        if repo and repo not in (c.get("repo_full_name"), _short(c.get("repo_full_name"))):
            continue
        slip = c.get("slip_type") or slip_type(
            c.get("body"), rule_id=c.get("rule_id"), cls=c.get("class")
        )
        area = path_area(c.get("path"))
        clusters.setdefault((slip, area), _Cluster(slip, area)).comments.append(c)

    ranked: list[tuple[dict[str, Any], list[Mapping[str, Any]]]] = []
    for cl in clusters.values():
        # "other" is the lexicon's catch-all: it has no shared fix, so a rule drafted from it
        # would be generic advice. Those comments stay visible in the causes lens only.
        if cl.slip == UNTHEMED_SLIP:
            continue
        prs = {_pr_key(c) for c in cl.comments}
        if len(cl.comments) < MIN_COMMENTS or len(prs) < MIN_PRS:
            continue
        ranked.append(_theme(cl, prs, now))
    ranked.sort(key=lambda tc: (-tc[0]["score"], tc[0]["id"]))
    if limit is not None:
        ranked = ranked[:limit]
    # Exemplars and drafts only for the themes that are returned.
    return [_decorate(theme, comments) for theme, comments in ranked]


def _short(full: Any) -> str | None:
    return str(full).split("/")[-1] if full else None


def _stable_rank(c: Mapping[str, Any]) -> str:
    return hashlib.sha1(str(c.get("comment_id")).encode()).hexdigest()


def typicality_sample(comments: Sequence[Mapping[str, Any]]) -> list[Mapping[str, Any]]:
    """At most :data:`MAX_TYPICALITY_SAMPLE` comments, picked by stable hash of the id."""
    if len(comments) <= MAX_TYPICALITY_SAMPLE:
        return list(comments)
    picked = sorted(comments, key=_stable_rank)[:MAX_TYPICALITY_SAMPLE]
    return sorted(picked, key=lambda c: str(c.get("comment_id")))


def _theme(
    cl: _Cluster, prs: set[tuple[str, int]], now: datetime
) -> tuple[dict[str, Any], list[Mapping[str, Any]]]:
    """The theme's counts and score (cheap); exemplars and draft come from :func:`_decorate`."""
    comments = sorted(cl.comments, key=lambda c: str(c.get("comment_id")))
    authors = {str(c.get("pr_author") or "").lower() for c in comments if c.get("pr_author")}
    addressed = [c["addressed"] for c in comments if c.get("addressed") is not None]
    linked = [c for c in comments if c.get("linked") and c.get("preventable_p") is not None]
    preventable = sum(1 for c in linked if float(c["preventable_p"]) >= PREVENTABLE_THRESHOLD)
    preventable_share = preventable / len(linked) if linked else 0.0
    stamps = [t for t in (_as_utc(c.get("ts")) for c in comments) if t is not None]
    last_seen = max(stamps) if stamps else None
    age_days = (now - last_seen).total_seconds() / 86400 if last_seen else 90.0
    recent = [t for t in stamps if t >= now - DEFAULT_WINDOW]
    n_90d = len(recent) if stamps else len(comments)

    tid = theme_id(cl.slip, cl.area)
    title = f"{SLIP_LABELS[cl.slip]} in {cl.area}"
    theme: dict[str, Any] = {
        "id": tid,
        "title": title,
        "slip_type": cl.slip,
        "path_area": cl.area,
        "n_comments": len(comments),
        "n_prs": len(prs),
        "n_authors": len(authors),
        "addressed_rate": round(sum(addressed) / len(addressed), 3) if addressed else None,
        "preventable_share": round(preventable_share, 3),
        "score": round(score(n_90d, preventable_share, age_days, len(prs)), 3),
        "last_seen": last_seen,
    }
    return theme, comments


def _decorate(theme: dict[str, Any], comments: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """Add exemplars (most typical of a bounded sample) and the draft to a kept theme."""
    sample = typicality_sample(comments)
    order = typicality_order([str(c.get("body") or "") for c in sample])
    exemplars = [sample[i] for i in order[:MAX_EXEMPLARS]]
    theme["exemplars"] = [
        {
            "comment_id": str(c.get("comment_id")),
            "pr_url": c.get("pr_url") or "",
            "path": c.get("path"),
            "body_preview": preview(c.get("body")),
        }
        for c in exemplars
    ]
    theme["draft"] = draft_for(
        theme, typical=exemplars[0] if exemplars else None, comments=comments
    )
    return theme


# ---------------------------------------------------------------------------
# Draft rule
# ---------------------------------------------------------------------------


def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-") or "general"


_CONTROL_RE = re.compile(r"[\x00-\x1f\x7f]+")
_MD_SPECIAL_RE = re.compile(r"([\\`*_{}\[\]()<>#+!|~])")
_SAFE_URL_RE = re.compile(r"^https://[^\s<>()\[\]`\"']+$")


def _one_line(text: str) -> str:
    """Drop control characters (newlines included) so text cannot open a new block."""
    return " ".join(_CONTROL_RE.sub(" ", text).split())


def md_escape(text: str) -> str:
    """Untrusted text as inert inline markdown: one line, markup characters escaped.

    Backticks (fences, code spans), brackets / parentheses (links, images) and HTML
    angle brackets are all backslash-escaped, so nothing renders as a link or block.
    """
    return _MD_SPECIAL_RE.sub(r"\\\1", _one_line(text))


def _safe_url(url: str) -> str | None:
    return url if _SAFE_URL_RE.match(url) else None


def _fence(body: str) -> str:
    """A backtick fence longer than any backtick run in ``body``."""
    longest = max((len(m) for m in re.findall(r"`+", body)), default=0)
    return "`" * max(3, longest + 1)


def draft_for(
    theme: Mapping[str, Any],
    *,
    typical: Mapping[str, Any] | None,
    comments: Sequence[Mapping[str, Any]],
) -> dict[str, Any]:
    """Template-filled draft (no model). ``prompt_habit`` when mostly preventable by prompt."""
    slip = theme["slip_type"]
    area = theme["path_area"]
    glob = path_glob(area)
    target = (
        "prompt_habit" if theme["preventable_share"] >= PREVENTABLE_THRESHOLD else "claude_rule"
    )
    name = f"{slip.replace('_', '-')}-{_slug(area_dir(area))}"
    where = "any file" if area == GENERAL_AREA else f"files matching {_one_line(glob)}"
    description = f"{SLIP_LABELS[slip]} — review keeps flagging this when editing {where}."
    addressed = theme.get("addressed_rate")
    why = (
        f"{theme['n_comments']} review comments across {theme['n_prs']} PRs "
        f"({theme['n_authors']} author{'s' if theme['n_authors'] != 1 else ''})"
    )
    if addressed is not None:
        why += f"; {addressed * 100:.0f}% were addressed after review"
    why += f"; {theme['preventable_share'] * 100:.0f}% were preventable by the prompt."
    dont = first_sentence(typical.get("body")) if typical else ""
    evidence: list[str] = []
    seen: set[str] = set()
    for c in [*([typical] if typical else []), *comments]:
        url = _safe_url(str(c.get("pr_url") or "")) or ""
        if url and url not in seen:
            seen.add(url)
            evidence.append(url)
        if len(evidence) == 3:
            break
    # The directory comes from untrusted review paths: one shell word, no control chars.
    check = CHECKS[slip].replace("{dir}", shlex.quote(_one_line(area_dir(area))))
    fence = _fence(check)
    frontmatter = yaml.safe_dump(
        {"name": name, "description": description, "paths": [_one_line(glob)]},
        sort_keys=False,
        allow_unicode=True,
        width=1_000_000,
    )

    lines = [
        "---",
        frontmatter.rstrip("\n"),
        "---",
        "",
        f"# {md_escape(str(theme['title']))}",
        "",
        f"**Rule:** {RULE_SENTENCES[slip]}",
        "",
        f"**Why:** {why}",
        "",
        f"**Do:** {DO_SENTENCES[slip]}",
    ]
    if dont:
        lines.append(f"**Don't:** repeat what review flagged — “{md_escape(dont)}”")
    lines += ["", "**Check:**", "", f"{fence}bash", check, fence, "", "**Evidence:**", ""]
    lines += [f"- <{u}>" for u in evidence] or ["- (no PR links)"]
    return {
        "target": target,
        "path_glob": glob,
        "target_path": draft_target_path(target, slip),
        "note": PROMPT_HABIT_NOTE if target == "prompt_habit" else None,
        "markdown": "\n".join(lines) + "\n",
    }


#: Shown instead of a file path when the draft is a prompt habit.
PROMPT_HABIT_NOTE = (
    "No file: use this as a prompt habit and say it in the prompt when you start the task."
)


def draft_target_path(target: str, slip_type: str) -> str | None:
    """Repo-relative file a draft is meant to live in; ``None`` for a prompt habit.

    ``claude_rule`` drafts go to ``.claude/rules/<slip-type>.md``; the ``paths:`` glob in
    the draft's frontmatter scopes where the rule loads.
    """
    if target == "claude_rule":
        return f".claude/rules/{slip_type.replace('_', '-')}.md"
    if target == "agents_md":
        return "AGENTS.md"
    if target == "checklist":
        return ".github/pull_request_template.md"
    return None
