"""Insight panels for ``/api/productivity/insights`` (project 033, ``insights-ui.md``).

Pure functions only: the route loads rows (telemetry DB for prompts and sessions,
main DB for review comments), and everything that turns those rows into a panel —
rates, lift, the top / bottom third split, the n < 5 suppression, the team median and
the deterministic takeaway sentence — lives here so it can be unit-tested without a
database.

Vocabulary:

* A **task prompt** is a human prompt that starts or redirects a task (see
  :func:`is_task_prompt`): the first human prompt of its session, or a later one with
  ``>= TASK_MIN_WORDS`` words that is not a pure approval / continuation ("continue",
  "ok", "lgtm", "ship it", ...). Clarity only counts task prompts.
* A **scored prompt** is a task prompt jev has scored (``spec_score`` not NULL).
  Criterion *present* means its probability is ``>= CRITERION_THRESHOLD``.
* A **session** is an interactive session with human prompts in the window. Its
  *clarity* is the mean ``spec_score x 100`` of its scored prompts (``None`` if none).
* **Satisfied rate** is ``satisfied / sessions with an outcome other than 'unclear'``.
* **Impact lift** for a criterion: satisfied rate of sessions where at least half the
  scored prompts meet it, divided by the rate where fewer than half do.
"""

from __future__ import annotations

import math
import re
import statistics
from collections import Counter, defaultdict
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from typing import Any

from neura.github.comment_objective import aftermath_from_row
from neura.telemetry.jev_questions import SPEC_CRITERIA, TASK_TYPES

MIN_N = 5
CRITERION_THRESHOLD = 0.5
PREVENTABLE_THRESHOLD = 0.5
#: v2 ``comment_valid`` probability below which the reviewer is taken to be wrong.
COMMENT_VALID_THRESHOLD = 0.5

CRITERIA: tuple[str, ...] = tuple(SPEC_CRITERIA)
CRITERION_LABELS: dict[str, str] = {
    "names_components": "Names components",
    "states_done_criteria": "States done criteria",
    "says_how_to_verify": "Says how to verify",
    "states_constraints": "States constraints",
    "gives_context": "Gives context",
}
#: Verb phrase for "Your prompts <phrase> 18% of the time".
CRITERION_PHRASES: dict[str, str] = {
    "names_components": "name the files or components to change",
    "states_done_criteria": "state what done looks like",
    "says_how_to_verify": "say how to verify",
    "states_constraints": "state constraints",
    "gives_context": "give the context the agent needs",
}
TASK_TYPE_KEYS: tuple[str, ...] = tuple(TASK_TYPES)

OUTCOMES: tuple[str, ...] = ("satisfied", "partial", "not_satisfied", "abandoned", "unclear")
OUTCOME_LABELS: dict[str, str] = {
    "satisfied": "Satisfied",
    "partial": "Partially satisfied",
    "not_satisfied": "Not satisfied",
    "abandoned": "Abandoned",
    "unclear": "Unclear",
}

CAUSES: tuple[str, ...] = (
    "implementation_slip",
    "spec_gap",
    "verification_gap",
    "context_gap",
    "noise",
    "not_linked",
)
CAUSE_LABELS: dict[str, str] = {
    "implementation_slip": "Implementation slip",
    "spec_gap": "Spec gap",
    "verification_gap": "Verification gap",
    "context_gap": "Context gap",
    "noise": "Invalid or not acted on (excluded)",
    "not_linked": "Not linked to a session",
}
MISSING_KEYS: tuple[str, ...] = ("requirement", "constraint", "verification", "context")
MISSING_LABELS: dict[str, str] = {
    "requirement": "Missing requirement",
    "constraint": "Missing constraint",
    "verification": "Missing verification step",
    "context": "Missing context",
}

#: Why a review comment has no originating session (``unattributed_reason`` on the
#: objective queue, :mod:`neura.telemetry.commit_attribution`). ``pending``: not yet
#: evaluated, or queued before reasons were recorded.
UNATTRIBUTED_KEYS: tuple[str, ...] = (
    "written_by_hand",
    "author_no_telemetry",
    "tool_not_captured",
    "bot",
    "no_match",
    "pending",
)
UNATTRIBUTED_LABELS: dict[str, str] = {
    "written_by_hand": "Written by hand",
    "author_no_telemetry": "Author has no telemetry",
    "tool_not_captured": "Agent not captured",
    "bot": "Bot-authored PR",
    "no_match": "No matching session",
    "pending": "Not checked yet",
}

PANELS: dict[str, tuple[str, ...]] = {
    "clarity": ("coverage", "impact", "task_type"),
    "sessions": ("outcomes", "failure_modes", "by_clarity"),
    "review": ("causes", "preventable", "themes", "unattributed"),
}
COMPARES: tuple[str, ...] = ("none", "team", "thirds")


# ---------------------------------------------------------------------------
# Task prompts
# ---------------------------------------------------------------------------

#: A non-first prompt needs at least this many words to count as a task prompt.
TASK_MIN_WORDS = 12
#: Phrases that, when they make up the whole prompt, are a pure approval / continuation.
APPROVAL_PHRASES: tuple[str, ...] = (
    "continue",
    "go ahead",
    "yes",
    "ok",
    "lgtm",
    "merged",
    "ship it",
    "proceed",
    "do it",
    "looks good",
    "thanks",
)
_SEP = r"""[\s.,!?;:'"()-]*"""
#: Case-insensitive; valid as both a Python ``re`` and a Postgres ``~*`` pattern.
APPROVAL_PATTERN = rf"^{_SEP}(({'|'.join(APPROVAL_PHRASES)}){_SEP})+$"
_APPROVAL_RE = re.compile(APPROVAL_PATTERN, re.IGNORECASE)


def is_approval(text: str | None) -> bool:
    """True when ``text`` consists only of :data:`APPROVAL_PHRASES` and punctuation."""
    return bool(text) and _APPROVAL_RE.match(text or "") is not None


def is_task_prompt(*, first: bool, words: int | None, text: str | None) -> bool:
    """A prompt that starts (``first``) or redirects a task.

    Later prompts count when they have ``>= TASK_MIN_WORDS`` words and are not a pure
    approval / continuation. The SQL twin is :func:`task_prompt_sql`.
    """
    if first:
        return True
    return (words or 0) >= TASK_MIN_WORDS and not is_approval(text)


def task_prompt_sql(alias: str) -> str:
    """SQL predicate for :func:`is_task_prompt` over a prompt row aliased ``alias``.

    ``alias`` must expose ``session_id`` / ``prompt_index``; words and text come from
    ``telemetry_fact_prompts``. Takes one ``%s`` argument: :data:`APPROVAL_PATTERN`.
    """
    return (
        "(NOT EXISTS (SELECT 1 FROM telemetry_fact_prompts p0 "
        f"WHERE p0.session_id = {alias}.session_id AND p0.kind = 'human' "
        f"AND p0.prompt_index < {alias}.prompt_index) "
        "OR EXISTS (SELECT 1 FROM telemetry_fact_prompts tp "
        f"WHERE tp.session_id = {alias}.session_id AND tp.prompt_index = {alias}.prompt_index "
        f"AND tp.words >= {TASK_MIN_WORDS} AND coalesce(tp.preview, '') !~* %s))"
    )


# ---------------------------------------------------------------------------
# Records
# ---------------------------------------------------------------------------


@dataclass
class Session:
    """One session's prompt-quality and outcome facts."""

    session_id: str
    user_id: str
    #: Scored human prompts in the window.
    n: int = 0
    spec_sum: float = 0.0
    #: criterion -> scored prompts meeting it.
    crit: dict[str, int] = field(default_factory=dict)
    #: task_type -> (prompts, spec_sum).
    by_task: dict[str, tuple[int, float]] = field(default_factory=dict)
    outcome: str | None = None
    modes: tuple[str, ...] = ()
    interactive: bool = False

    @property
    def clarity(self) -> float | None:
        return 100.0 * self.spec_sum / self.n if self.n else None

    @property
    def rated(self) -> bool:
        return self.outcome is not None and self.outcome != "unclear"


def build_sessions(
    prompt_rows: Iterable[Mapping[str, Any]], session_rows: Iterable[Mapping[str, Any]]
) -> dict[str, Session]:
    """Merge per-``(session, task_type)`` prompt aggregates with per-session outcome rows.

    ``prompt_rows``: ``user_id, session_id, task_type, n, spec_sum, c_<criterion>``.
    ``session_rows``: ``user_id, session_id, outcome, modes`` (interactive sessions).
    """
    out: dict[str, Session] = {}
    for r in prompt_rows:
        sid = str(r["session_id"])
        s = out.setdefault(sid, Session(session_id=sid, user_id=r["user_id"]))
        n = int(r["n"] or 0)
        spec = float(r["spec_sum"] or 0.0)
        s.n += n
        s.spec_sum += spec
        for c in CRITERIA:
            s.crit[c] = s.crit.get(c, 0) + int(r.get(f"c_{c}") or 0)
        task = r.get("task_type") or "other"
        pn, ps = s.by_task.get(task, (0, 0.0))
        s.by_task[task] = (pn + n, ps + spec)
    for r in session_rows:
        sid = str(r["session_id"])
        s = out.setdefault(sid, Session(session_id=sid, user_id=r["user_id"]))
        s.outcome = r.get("outcome")
        s.modes = tuple(r.get("modes") or ())
        s.interactive = True
    return out


def is_noise(
    comment_valid_p: float | None, comment_addressed: bool | None, pr_final: bool = False
) -> bool:
    """A linked comment kept out of "preventable" rates: jev (v2) judged the reviewer
    wrong (``comment_valid_p < 0.5``), or its PR is merged / closed and the deterministic
    aftermath shows it was never acted on. On an open PR an unaddressed comment may still
    be fixed, so it stays in. Unknown aftermath (``None``) and v1 rows are kept."""
    if comment_valid_p is not None and comment_valid_p < COMMENT_VALID_THRESHOLD:
        return True
    return pr_final and comment_addressed is False


def map_cause(
    preventable_p: float | None,
    missing: str | None,
    cls: str | None,
    linked: bool,
    *,
    noise: bool = False,
) -> str:
    """Review-comment cause (``insights-ui.md`` "review causes").

    * No objective evaluation / no originating session → ``not_linked``.
    * Linked but invalid or not acted on (:func:`is_noise`) → ``noise``, excluded from
      every "preventable" rate.
    * ``preventable_p < 0.5`` → ``implementation_slip`` (the prompt could not have
      prevented it: ``missing='none'``, a defect, or anything else not preventable).
    * ``preventable_p >= 0.5`` → by ``missing``: requirement / constraint → ``spec_gap``,
      verification → ``verification_gap``, context → ``context_gap``; ``none`` or NULL
      (preventable but no single missing element named) → ``spec_gap``.
    """
    del cls  # a defect with preventable_p < 0.5 is a slip either way
    if not linked or preventable_p is None:
        return "not_linked"
    if noise:
        return "noise"
    if preventable_p < PREVENTABLE_THRESHOLD:
        return "implementation_slip"
    if missing == "verification":
        return "verification_gap"
    if missing == "context":
        return "context_gap"
    return "spec_gap"


def annotate_comment(comment: dict[str, Any]) -> dict[str, Any]:
    """Stamp ``linked``, ``comment_addressed``, ``noise``, ``cause`` and ``unattributed`` on
    one review-comment row (in place). ``comment_addressed`` is recomputed from the live
    PR data (:func:`~neura.github.comment_objective.aftermath_from_row`).

    ``unattributed`` is ``None`` for a linked comment, else its
    :data:`UNATTRIBUTED_KEYS` bucket.
    """
    linked = bool(comment.get("evaluated")) and bool(comment.get("originating_session_ids"))
    comment["linked"] = linked
    addressed = aftermath_from_row(comment).addressed
    comment["comment_addressed"] = addressed
    valid = comment.get("comment_valid_p")
    comment["noise"] = linked and is_noise(
        float(valid) if isinstance(valid, (int, float)) else None,
        addressed,
        bool(comment.get("pr_final")),
    )
    comment["cause"] = map_cause(
        comment.get("preventable_p"),
        comment.get("missing"),
        comment.get("class"),
        linked,
        noise=comment["noise"],
    )
    reason = comment.get("unattributed_reason")
    comment["unattributed"] = (
        None if linked else (reason if reason in UNATTRIBUTED_KEYS else "pending")
    )
    return comment


# ---------------------------------------------------------------------------
# Panel math
# ---------------------------------------------------------------------------


@dataclass
class Row:
    key: str
    label: str
    value: float | None
    n: int
    #: Count the n < MIN_N rule is applied to (the row's denominator).
    basis: int
    lift: float | None = None
    compare_value: float | None = None
    team_median: float | None = None


@dataclass
class Core:
    """A panel before scoping decorations: headline + rows over one population."""

    headline: float | None
    n: int
    rows: list[Row]
    #: Denominator of the headline when it differs from ``n`` (review share: linked
    #: comments, while ``n`` counts every comment). ``None`` → ``n``.
    headline_n: int | None = None

    @property
    def headline_basis(self) -> int:
        return self.n if self.headline_n is None else self.headline_n


def pct(num: float, den: float) -> float | None:
    return round(100.0 * num / den, 1) if den else None


def ratio(num: float | None, den: float | None) -> float | None:
    if num is None or not den:
        return None
    return round(num / den, 2)


def satisfied_rate(sessions: Iterable[Session]) -> tuple[float | None, int]:
    rated = [s for s in sessions if s.rated]
    sat = sum(1 for s in rated if s.outcome == "satisfied")
    return pct(sat, len(rated)), len(rated)


def criterion_split(
    sessions: Iterable[Session], criterion: str
) -> tuple[list[Session], list[Session]]:
    """Scored sessions where >= half the prompts meet ``criterion``, and the rest."""
    with_, without = [], []
    for s in sessions:
        if not s.n:
            continue
        (with_ if 2 * s.crit.get(criterion, 0) >= s.n else without).append(s)
    return with_, without


def lift_for(
    sessions: Sequence[Session], criterion: str
) -> tuple[float | None, int, int, float | None]:
    """``(lift, n_with, n_without, rate_with)`` over sessions with a rated outcome.

    Lift is ``None`` unless both sides have ``>= MIN_N`` rated sessions and the
    without-rate is non-zero.
    """
    with_, without = criterion_split([s for s in sessions if s.rated], criterion)
    rate_w, n_w = satisfied_rate(with_)
    rate_wo, n_wo = satisfied_rate(without)
    if n_w < MIN_N or n_wo < MIN_N or not rate_wo or rate_w is None:
        return None, n_w, n_wo, rate_w
    return round(rate_w / rate_wo, 2), n_w, n_wo, rate_w


def thirds(sessions: Iterable[Session]) -> tuple[list[Session], list[Session]]:
    """``(top, bottom)`` third of scored sessions by clarity; ties break on session id."""
    scored = sorted(
        (s for s in sessions if s.clarity is not None),
        key=lambda s: (-(s.clarity or 0.0), s.session_id),
    )
    k = len(scored) // 3
    if k == 0:
        return [], []
    return scored[:k], scored[-k:]


def clarity_core(sessions: Sequence[Session], lens: str) -> Core:
    n = sum(s.n for s in sessions)
    spec = sum(s.spec_sum for s in sessions)
    headline = round(100.0 * spec / n, 1) if n else None
    rows: list[Row] = []
    if lens == "coverage":
        for c in CRITERIA:
            met = sum(s.crit.get(c, 0) for s in sessions)
            lift, *_ = lift_for(sessions, c)
            rows.append(Row(c, CRITERION_LABELS[c], pct(met, n), n, n, lift=lift))
    elif lens == "impact":
        for c in CRITERIA:
            lift, n_w, _n_wo, rate_w = lift_for(sessions, c)
            rows.append(Row(c, CRITERION_LABELS[c], rate_w, n_w, n_w, lift=lift))
    elif lens == "task_type":
        agg: dict[str, list[float]] = defaultdict(lambda: [0, 0.0])
        for s in sessions:
            for task, (tn, ts) in s.by_task.items():
                agg[task][0] += tn
                agg[task][1] += ts
        for task in (*TASK_TYPE_KEYS, *sorted(set(agg) - set(TASK_TYPE_KEYS))):
            tn, ts = agg.get(task, (0, 0.0))
            if not tn:
                continue
            rows.append(Row(task, task.capitalize(), round(100.0 * ts / tn, 1), int(tn), int(tn)))
    else:  # pragma: no cover - validated by the route
        raise ValueError(lens)
    return Core(headline, n, rows)


def sessions_core(sessions: Sequence[Session], lens: str) -> Core:
    live = [s for s in sessions if s.interactive]
    rate, n_rated = satisfied_rate(live)
    rows: list[Row] = []
    if lens == "outcomes":
        with_outcome = [s for s in live if s.outcome is not None]
        counts = Counter(s.outcome for s in with_outcome)
        den = len(with_outcome)
        for o in OUTCOMES:
            rows.append(
                Row(o, OUTCOME_LABELS[o], pct(counts.get(o, 0), den), counts.get(o, 0), den)
            )
        return Core(rate, n_rated, rows)
    if lens == "failure_modes":
        counts = Counter(m for s in live for m in set(s.modes))
        den = len(live)
        for mode, k in sorted(counts.items(), key=lambda kv: (-kv[1], kv[0])):
            rows.append(Row(mode, mode.replace("_", " ").capitalize(), float(k), k, den))
        return Core(float(sum(counts.values())), den, rows)
    if lens == "by_clarity":
        top, bottom = thirds([s for s in live if s.outcome is not None])
        basis = min(len(top), len(bottom))
        for o in OUTCOMES:
            t = sum(1 for s in top if s.outcome == o)
            b = sum(1 for s in bottom if s.outcome == o)
            rows.append(
                Row(
                    o,
                    OUTCOME_LABELS[o],
                    pct(t, len(top)),
                    t,
                    basis,
                    compare_value=pct(b, len(bottom)),
                )
            )
        return Core(rate, n_rated, rows)
    raise ValueError(lens)  # pragma: no cover


def review_core(
    comments: Sequence[Mapping[str, Any]], lens: str, themes: Sequence[Mapping[str, Any]] = ()
) -> Core:
    """``comments`` carry ``cause``, ``preventable_p`` and ``missing`` (see :func:`map_cause`).

    "Preventable" rates count only linked comments that are valid and were acted on:
    ``noise`` comments are shown as their own cause row but never in a denominator.
    """
    linked = [c for c in comments if c["cause"] not in ("not_linked", "noise")]
    prevented = [c for c in linked if (c.get("preventable_p") or 0.0) >= PREVENTABLE_THRESHOLD]
    share = pct(len(prevented), len(linked))
    rows: list[Row] = []
    if lens == "causes":
        counts = Counter(c["cause"] for c in comments)
        den = len(comments)
        for cause in CAUSES:
            k = counts.get(cause, 0)
            rows.append(Row(cause, CAUSE_LABELS[cause], pct(k, den), k, den))
        return Core(share, den, rows, headline_n=len(linked))
    if lens == "preventable":
        counts = Counter(
            c.get("missing") if c.get("missing") in MISSING_KEYS else "requirement"
            for c in prevented
        )
        den = len(linked)
        for m in MISSING_KEYS:
            k = counts.get(m, 0)
            rows.append(Row(m, MISSING_LABELS[m], pct(k, den), k, den))
        return Core(share, den, rows, headline_n=len(linked))
    if lens == "unattributed":
        # Headline: share of comments linked to a session. Rows: why the rest are not.
        den = len(comments)
        # ``linked`` (see :func:`annotate_comment`) — a session was found — not ``cause``:
        # an evaluated comment with a session but no answer is linked, not unattributed.
        counts = Counter(
            c.get("unattributed") or "pending"
            for c in comments
            if not c.get("linked", c["cause"] != "not_linked")
        )
        for key in UNATTRIBUTED_KEYS:
            k = counts.get(key, 0)
            rows.append(Row(key, UNATTRIBUTED_LABELS[key], pct(k, den), k, den))
        return Core(pct(den - sum(counts.values()), den), den, rows)
    if lens == "themes":
        den = len(comments)
        for t in themes:
            rows.append(Row(t["id"], t["title"], float(t["n_comments"]), t["n_comments"], den))
        return Core(float(len(themes)), den, rows)
    raise ValueError(lens)  # pragma: no cover


# ---------------------------------------------------------------------------
# Suppression, comparison, team median
# ---------------------------------------------------------------------------


def suppress(core: Core) -> Core:
    """Null every aggregate whose n is below :data:`MIN_N`.

    The headline is judged on its own denominator (:attr:`Core.headline_basis`).
    """
    headline = core.headline if core.headline_basis >= MIN_N else None
    if core.n < MIN_N:
        rows = [replace(r, value=None, lift=None, compare_value=None) for r in core.rows]
        return replace(core, headline=None, rows=rows)
    rows = []
    for r in core.rows:
        if r.basis < MIN_N:
            r = replace(r, value=None, lift=None, compare_value=None)
        rows.append(r)
    return replace(core, headline=headline, rows=rows)


def median(values: Iterable[float | None]) -> float | None:
    vals = [v for v in values if v is not None and math.isfinite(v)]
    return round(statistics.median(vals), 2) if vals else None


def team_median(per_user: Mapping[str, Core]) -> tuple[float | None, dict[str, float | None]]:
    """Median of the per-user headline and per-row values, each over users with n >= 5.

    Only numbers leave this function — never which users contributed.
    """
    kept = [suppress(c) for c in per_user.values()]
    headline = median(c.headline for c in kept)
    by_key: dict[str, list[float | None]] = defaultdict(list)
    for c in kept:
        for r in c.rows:
            by_key[r.key].append(r.value)
    return headline, {k: median(v) for k, v in by_key.items()}


def with_compare(core: Core, compare_core: Core | None) -> Core:
    """Copy each row's value from ``compare_core`` (same keys) into ``compare_value``."""
    if compare_core is None:
        return core
    other = {r.key: r for r in suppress(compare_core).rows}
    rows = []
    for r in core.rows:
        o = other.get(r.key)
        rows.append(replace(r, compare_value=o.value if o else None))
    return replace(core, rows=rows)


# ---------------------------------------------------------------------------
# Takeaways (deterministic templates)
# ---------------------------------------------------------------------------


def _fmt_pct(v: float) -> str:
    return f"{v:.0f}%"


def _fmt_lift(v: float) -> str:
    return f"{v:.1f}×"


def _valued(rows: Iterable[Row]) -> list[Row]:
    return [r for r in rows if r.value is not None]


def takeaway(panel: str, lens: str, core: Core) -> str | None:
    """One sentence from the (already suppressed) panel, or ``None`` when data is thin."""
    if core.headline is None and lens != "failure_modes":
        return None
    rows = _valued(core.rows)
    fn = _TAKEAWAYS.get((panel, lens))
    return fn(core, rows) if fn else None


def _t_coverage(core: Core, rows: list[Row]) -> str | None:
    if not rows:
        return None
    weakest = min(rows, key=lambda r: (r.value, r.key))
    text = f"Your prompts {CRITERION_PHRASES[weakest.key]} {_fmt_pct(weakest.value)} of the time"
    if weakest.lift is not None:
        text += f"; sessions that do end satisfied {_fmt_lift(weakest.lift)} as often"
    return text + "."


def _t_impact(core: Core, rows: list[Row]) -> str | None:
    lifted = [r for r in core.rows if r.lift is not None]
    if not lifted:
        return None
    best = max(lifted, key=lambda r: (r.lift, r.key))
    return (
        f"Sessions where your prompts {CRITERION_PHRASES[best.key]} end satisfied "
        f"{_fmt_lift(best.lift)} as often as those where they don't."
    )


def _t_task_type(core: Core, rows: list[Row]) -> str | None:
    if len(rows) < 2:
        return None
    worst = min(rows, key=lambda r: (r.value, r.key))
    return (
        f"Your {worst.label.lower()} prompts are the least specific: clarity "
        f"{worst.value:.0f}/100 vs {core.headline:.0f} overall."
    )


def _t_outcomes(core: Core, rows: list[Row]) -> str | None:
    others = [r for r in rows if r.key not in ("satisfied", "unclear") and r.value]
    text = f"{_fmt_pct(core.headline)} of your sessions with a clear outcome end satisfied"
    if others:
        top = max(others, key=lambda r: (r.value, r.key))
        text += f"; the most common other outcome is {top.label.lower()} ({_fmt_pct(top.value)})"
    return text + "."


def _t_failure_modes(core: Core, rows: list[Row]) -> str | None:
    if core.n < MIN_N:
        return None
    if not rows:
        return "No confirmed failure modes in your sessions in this window."
    top = max(rows, key=lambda r: (r.value, r.key))
    n = int(top.value)
    return (
        f"Your most frequent confirmed failure mode is {top.label.lower()} "
        f"({n} session{'s' if n != 1 else ''})."
    )


def _t_by_clarity(core: Core, rows: list[Row]) -> str | None:
    sat = next((r for r in rows if r.key == "satisfied"), None)
    if sat is None or sat.compare_value is None:
        return None
    return (
        f"Sessions with your clearest prompts end satisfied {_fmt_pct(sat.value)} of the time "
        f"vs {_fmt_pct(sat.compare_value)} for the least clear."
    )


def _t_causes(core: Core, rows: list[Row]) -> str | None:
    linked = [r for r in rows if r.key not in ("not_linked", "noise") and r.value]
    if not linked:
        return None
    top = max(linked, key=lambda r: (r.value, r.key))
    return f"Most review comments on your PRs are {top.label.lower()}s ({_fmt_pct(top.value)})."


def _t_preventable(core: Core, rows: list[Row]) -> str | None:
    text = (
        f"{_fmt_pct(core.headline)} of linked, valid review comments could have been prevented "
        "by one more sentence in the prompt"
    )
    nonzero = [r for r in rows if r.value]
    if nonzero:
        top = max(nonzero, key=lambda r: (r.value, r.key))
        text += f"; most often: {top.label.lower()}"
    return text + "."


def _t_unattributed(core: Core, rows: list[Row]) -> str | None:
    text = f"{_fmt_pct(core.headline)} of review comments on your PRs link to a session"
    nonzero = [r for r in rows if r.value]
    if nonzero:
        top = max(nonzero, key=lambda r: (r.value, r.key))
        text += f"; the most common gap: {top.label.lower()} ({_fmt_pct(top.value)})"
    return text + "."


def _t_themes(core: Core, rows: list[Row]) -> str | None:
    if not rows:
        return "No recurring review themes (3+ comments across 2+ PRs) in this window."
    top = rows[0]
    return f"Your top recurring review theme is {top.label} ({int(top.value)} comments)."


_TAKEAWAYS: dict[tuple[str, str], Callable[[Core, list[Row]], str | None]] = {
    ("clarity", "coverage"): _t_coverage,
    ("clarity", "impact"): _t_impact,
    ("clarity", "task_type"): _t_task_type,
    ("sessions", "outcomes"): _t_outcomes,
    ("sessions", "failure_modes"): _t_failure_modes,
    ("sessions", "by_clarity"): _t_by_clarity,
    ("review", "causes"): _t_causes,
    ("review", "preventable"): _t_preventable,
    ("review", "themes"): _t_themes,
    ("review", "unattributed"): _t_unattributed,
}


# ---------------------------------------------------------------------------
# Headline metadata
# ---------------------------------------------------------------------------

#: (panel, lens) -> (unit, label, estimated)
HEADLINES: dict[tuple[str, str], tuple[str, str, bool]] = {
    ("clarity", "coverage"): ("score", "Clarity score", True),
    ("clarity", "impact"): ("score", "Clarity score", True),
    ("clarity", "task_type"): ("score", "Clarity score", True),
    ("sessions", "outcomes"): ("pct", "Satisfied rate", True),
    ("sessions", "failure_modes"): ("count", "Confirmed failure modes", False),
    ("sessions", "by_clarity"): ("pct", "Satisfied rate", True),
    ("review", "causes"): ("pct", "Preventable by prompt (valid comments)", True),
    ("review", "preventable"): ("pct", "Preventable by prompt (valid comments)", True),
    ("review", "themes"): ("count", "Recurring themes", False),
    ("review", "unattributed"): ("pct", "Linked to a session", False),
}


# ---------------------------------------------------------------------------
# Timeseries quantities
# ---------------------------------------------------------------------------

#: Catalogue metrics computed at query time from the 033 fact tables.
INSIGHT_METRICS: tuple[str, ...] = (
    "clarity_score",
    "verification_rate",
    "satisfied_rate",
    "confirmed_failure_modes",
    "preventable_comment_share",
    "review_comments_per_pr",
)
#: Private per-bucket sums the insight metrics are derived from.
INSIGHT_BASES: tuple[str, ...] = (
    "_jev_prompts",
    "_spec_sum",
    "_verify_prompts",
    "_rated_sessions",
    "_satisfied_sessions",
    "_confirmed_modes",
    "_linked_comments",
    "_preventable_comments",
    "_eligible_comments_on_opened",
    "_prs_opened",
)


#: Deterministic prompt feature (``PromptFeatures.matches`` key) → spec criterion it
#: evidences. Features with no criterion (``vague``, ``asks``) are not highlighted.
FEATURE_CRITERIA: dict[str, str] = {
    "path_refs": "names_components",
    "identifier_refs": "names_components",
    "acceptance_criteria": "states_done_criteria",
    "verification": "says_how_to_verify",
    "constraints": "states_constraints",
    "error_trace": "gives_context",
    "examples": "gives_context",
    "repro_steps": "gives_context",
    "link_refs": "gives_context",
}
MAX_HIGHLIGHTS = 50


def highlight_spans(text: str | None, matches: Any) -> list[dict[str, Any]]:
    """``[{start, end, criterion}]`` offsets into ``text`` for the matched feature snippets.

    Each snippet is located in ``text`` (exact, then case-insensitive; every occurrence).
    Spans are sorted, non-overlapping (earlier start wins, then the longer span) and
    capped at :data:`MAX_HIGHLIGHTS`. Snippets not found in ``text`` are dropped.
    """
    if not text or not isinstance(matches, Mapping):
        return []
    lower = text.lower()
    found: list[tuple[int, int, str]] = []
    for feature, snippets in matches.items():
        criterion = FEATURE_CRITERIA.get(feature)
        if criterion is None or not isinstance(snippets, list):
            continue
        for snip in snippets:
            if not isinstance(snip, str) or not snip.strip():
                continue
            hay, needle = (text, snip) if snip in text else (lower, snip.lower())
            at = hay.find(needle)
            while at != -1:
                found.append((at, at + len(needle), criterion))
                at = hay.find(needle, at + len(needle))
    found.sort(key=lambda t: (t[0], -(t[1] - t[0]), t[2]))
    out: list[dict[str, Any]] = []
    end = 0
    for start, stop, criterion in found:
        if start < end:
            continue
        out.append({"start": start, "end": stop, "criterion": criterion})
        end = stop
        if len(out) == MAX_HIGHLIGHTS:
            break
    return out


def summary_headlines(
    sessions: Sequence[Session], comments: Sequence[Mapping[str, Any]]
) -> dict[str, float | None]:
    """Per-person Overview keys: the three ``/insights`` headlines, n < 5 suppressed.

    ``sessions`` / ``comments`` are one person's, built exactly as for ``/insights``
    (:func:`build_sessions`, comments annotated with :func:`map_cause`).
    """
    return {
        "clarity_score": suppress(clarity_core(sessions, "coverage")).headline,
        "satisfied_rate": suppress(sessions_core(sessions, "outcomes")).headline,
        "preventable_comment_share": suppress(review_core(comments, "preventable")).headline,
    }


def insight_derived(b: Mapping[str, float]) -> dict[str, float | None]:
    """The six insight metrics from one bucket's base sums.

    ``None`` on a zero denominator; the four estimated metrics are also ``None`` when
    their own denominator in the bucket is below :data:`MIN_N` (same rule as the panels).
    """
    jev = b.get("_jev_prompts", 0.0)
    rated = b.get("_rated_sessions", 0.0)
    linked = b.get("_linked_comments", 0.0)
    opened = b.get("_prs_opened", 0.0)
    if jev < MIN_N:
        jev = 0.0
    if rated < MIN_N:
        rated = 0.0
    if linked < MIN_N:
        linked = 0.0
    return {
        "clarity_score": round(100.0 * b.get("_spec_sum", 0.0) / jev, 1) if jev else None,
        "verification_rate": pct(b.get("_verify_prompts", 0.0), jev),
        "satisfied_rate": pct(b.get("_satisfied_sessions", 0.0), rated),
        "confirmed_failure_modes": round(float(b.get("_confirmed_modes", 0.0)), 2),
        "preventable_comment_share": pct(b.get("_preventable_comments", 0.0), linked),
        "review_comments_per_pr": ratio(b.get("_eligible_comments_on_opened", 0.0), opened),
    }
