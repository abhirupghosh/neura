"""Could the prompt have prevented this review comment? (project 033, spec §6).

For one actionable review comment, jev (:mod:`neura.telemetry.jev`) reads the
human prompts of the session(s) that produced the PR, the PR headline and the
comment, and answers four questions:

``issue_unspecified``          boolean — the comment's concern is about something
                               the prompts did not specify
``preventable_by_prompt``      boolean — one extra sentence in the prompt would
                               likely have avoided the comment
``missing``                    choice — what that sentence would have supplied:
                               ``requirement`` / ``constraint`` / ``verification`` /
                               ``context`` / ``none``
``agent_error_despite_spec``   boolean — the prompts did specify it and the agent
                               still got it wrong

Pure module: eligibility, state assembly and answer mapping. The I/O lives in
:mod:`neura.github.comment_objective_derivation`; the session resolver in
:mod:`neura.telemetry.originating_sessions`.

Bump :data:`QUESTION_SET` ``version`` whenever wording or the state layout
changes: stored rows carry ``question_set`` and are re-evaluated on mismatch.

**v2** (:data:`QUESTION_SET_V2`, the current set). Validation against Sonnet labels
showed the ``missing`` choice agreed ~30% of the time while booleans agreed 76-97%, so
v2 drops the choice for booleans (:data:`V2_BOOLEANS`) and derives ``missing`` from
them (:func:`derive_missing`) so the stored column and the review panels keep their
meaning. v2 also widens the state (:func:`build_state_v2`): the diff hunk the inline
comment is anchored on, the originating session's plan / final summary, the
deterministic aftermath (:func:`compute_aftermath`) and up to three earlier comments
of the same review theme in the same repo + path area. Each part is clipped to its own
budget (:data:`V2_BUDGETS`) and the whole stays under
:data:`~neura.telemetry.jev.MAX_STATE_CHARS`.

v1 rows stay in ``github_pr_comment_objective`` (keyed ``(comment_id,
question_set)`` since migration 079); readers take the latest version per comment
(:data:`LATEST_OBJECTIVE_SQL`).
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from neura.telemetry.jev import MAX_STATE_CHARS, JevResult, QuestionSet

#: Only comments that could plausibly trace back to the ask. Nits, acks,
#: questions, docs and "other" are skipped; ``excluded`` never qualifies.
ELIGIBLE_CLASSES: frozenset[str] = frozenset({"spec_mismatch", "defect", "missing_tests", "design"})
#: CI bots post status, not review; ``unknown`` authors stay in (mostly humans).
INELIGIBLE_REVIEWER_KINDS: frozenset[str] = frozenset({"ci_bot"})

MISSING_CHOICES: tuple[str, ...] = ("requirement", "constraint", "verification", "context", "none")

QUESTION_SET_V1 = QuestionSet(
    name="comment_objective",
    version=1,
    questions={
        "issue_unspecified": {
            "type": "boolean",
            "instructions": (
                "Is the review comment's concern about something the human prompts did NOT "
                "specify (a requirement, constraint, edge case or expectation the prompts are "
                "silent on)? Answer false when the prompts address the concern explicitly."
            ),
        },
        "preventable_by_prompt": {
            "type": "boolean",
            "instructions": (
                "Would adding ONE extra sentence to the human prompts most likely have led the "
                "coding agent to avoid the problem the review comment raises?"
            ),
        },
        "missing": {
            "type": "choice",
            "instructions": (
                "What kind of information, missing from the prompts, would have prevented the "
                "review comment?"
            ),
            "criteria": {
                "requirement": "a functional requirement or expected behaviour was not stated",
                "constraint": "a constraint was not stated (what not to do, scope, compatibility, "
                "performance, security, conventions)",
                "verification": "the prompts did not ask the agent to verify or test the result "
                "(run tests, add tests, check a case)",
                "context": "background the agent could not know (existing code, prior decisions, "
                "where things live, domain facts)",
                "none": "nothing was missing from the prompts; the comment is not about the ask",
            },
        },
        "agent_error_despite_spec": {
            "type": "boolean",
            "instructions": (
                "Did the prompts clearly specify what the review comment asks for, and the "
                "agent still got it wrong?"
            ),
        },
    },
)

_ISSUE_UNSPECIFIED = QUESTION_SET_V1.questions["issue_unspecified"]
_PREVENTABLE = QUESTION_SET_V1.questions["preventable_by_prompt"]
_AGENT_ERROR = QUESTION_SET_V1.questions["agent_error_despite_spec"]


def _bool(text: str) -> dict[str, str]:
    return {"type": "boolean", "instructions": text}


#: v2 boolean → ``github_pr_comment_objective`` column (migration 079).
V2_BOOLEANS: dict[str, str] = {
    "requirement_stated_in_prompt": "requirement_stated_p",
    "constraint_stated_in_prompt": "constraint_stated_p",
    "convention_documented_in_repo": "convention_documented_p",
    "knowable_before_coding": "knowable_before_coding_p",
    "agent_ignored_instruction": "agent_ignored_instruction_p",
    "verification_would_catch": "verification_would_catch_p",
    "comment_valid": "comment_valid_p",
}

QUESTION_SET_V2 = QuestionSet(
    name="comment_objective",
    version=2,
    questions={
        # Carried over from v1 unchanged (reliable in validation).
        "issue_unspecified": _ISSUE_UNSPECIFIED,
        "preventable_by_prompt": _PREVENTABLE,
        "agent_error_despite_spec": _AGENT_ERROR,
        "requirement_stated_in_prompt": _bool(
            "Do the human prompts or the session plan state the functional requirement or "
            "expected behaviour that the review comment is about?"
        ),
        "constraint_stated_in_prompt": _bool(
            "Do the human prompts state the constraint the review comment is about (what not "
            "to do, scope, compatibility, performance, security, a code convention)?"
        ),
        "convention_documented_in_repo": _bool(
            "Is the review comment about a convention this repository already enforces: the "
            "same concern was raised by earlier review comments in the same area (listed under "
            "'Earlier comments of the same theme'), or the comment cites a documented rule?"
        ),
        "knowable_before_coding": _bool(
            "Could the developer have known about the review comment's concern before the "
            "coding started (a requirement, constraint or fact knowable up front), rather than "
            "something only visible in the written code?"
        ),
        "agent_ignored_instruction": _bool(
            "Did the coding agent ignore or contradict an explicit instruction from the human "
            "prompts or its own plan, and is that what the review comment points at?"
        ),
        "verification_would_catch": _bool(
            "Would an instruction to verify the work (run or add tests, check a specific case) "
            "most likely have caught the problem before review?"
        ),
        "comment_valid": _bool(
            "Is the reviewer right: does the diff hunk and context show a real problem that "
            "should be changed, rather than a false positive, a misreading or a matter of taste?"
        ),
    },
)

#: The question set new evaluations use.
QUESTION_SET = QUESTION_SET_V2
QUESTION_SETS: dict[str, QuestionSet] = {qs.key: qs for qs in (QUESTION_SET_V1, QUESTION_SET_V2)}

#: SQL fragment: the latest question-set version of each comment's evaluation
#: (``github_pr_comment_objective`` holds one row per ``(comment_id, question_set)``).
#: Use as ``LEFT JOIN LATERAL (<this>) o ON true`` with ``f.comment_id`` in scope.
LATEST_OBJECTIVE_SQL = (
    "SELECT * FROM github_pr_comment_objective lo WHERE lo.comment_id = f.comment_id "
    "ORDER BY coalesce(substring(lo.question_set FROM '\\.v([0-9]+)$')::int, 0) DESC, "
    "lo.evaluated_at DESC LIMIT 1"
)


def question_set_version(key: str | None) -> int:
    """``'comment_objective.v2'`` → 2; unknown / missing → 0."""
    m = re.search(r"\.v(\d+)$", key or "")
    return int(m.group(1)) if m else 0


MAX_PROMPTS = 12
MAX_PROMPT_CHARS = 4_000
MAX_PROMPTS_TOTAL_CHARS = 24_000
MAX_PR_BODY_CHARS = 1_500
MAX_COMMENT_CHARS = 4_000

_HTML_COMMENT_RE = re.compile(r"<!--.*?-->", re.S)


@dataclass(frozen=True)
class Prompt:
    """One human prompt of an originating session."""

    session_id: str
    occurred_at: datetime
    text: str


@dataclass(frozen=True)
class CommentInput:
    comment_id: str
    pr_id: str
    body: str | None
    path: str | None
    klass: str
    reviewer_kind: str
    created_at: datetime | None = None


@dataclass(frozen=True)
class PrInput:
    pr_id: str
    repo_full_name: str
    pr_number: int
    title: str = ""
    body: str | None = None
    head_branch: str | None = None


@dataclass
class ObjectiveRow:
    comment_id: str
    pr_id: str
    question_set: str
    originating_session_ids: list[str]
    link_confidence: str
    issue_unspecified_p: float | None
    preventable_p: float | None
    missing: str | None
    missing_probs: dict[str, float] = field(default_factory=dict)
    agent_error_p: float | None = None
    input_tokens: int = 0
    link_rule: str = ""
    prompt_count: int = 0
    #: Fingerprint of the evaluation input (question-set key + state); see
    #: :func:`neura.github.comment_objective_derivation.process_batch`.
    input_hash: str | None = None
    #: v2 booleans, keyed by column (:data:`V2_BOOLEANS` values); empty for v1.
    v2_probs: dict[str, float | None] = field(default_factory=dict)
    #: Deterministic aftermath at evaluation time (:func:`compute_aftermath`); v2 only.
    comment_addressed: bool | None = None
    aftermath: dict[str, Any] = field(default_factory=dict)


def is_eligible(klass: str | None, reviewer_kind: str | None) -> bool:
    return klass in ELIGIBLE_CLASSES and (reviewer_kind or "unknown") not in (
        INELIGIBLE_REVIEWER_KINDS
    )


def _clip(text: str | None, limit: int) -> str:
    text = (text or "").strip()
    if len(text) <= limit:
        return text
    return text[: limit - 1].rstrip() + "…"


def select_prompts(
    prompts: Sequence[Prompt],
    *,
    before: datetime | None = None,
    max_prompts: int = MAX_PROMPTS,
    max_total_chars: int = MAX_PROMPTS_TOTAL_CHARS,
) -> list[Prompt]:
    """Bound the prompts: the original ask first, then the most recent ones.

    Prompts sent after the comment (``before``) cannot have prevented it and
    are dropped. Duplicate texts (Codex, forks) collapse to the first.
    """
    seen: set[str] = set()
    ordered: list[Prompt] = []
    for p in sorted(prompts, key=lambda p: p.occurred_at):
        if before is not None and p.occurred_at > before:
            continue
        key = p.text.strip()
        if not key or key in seen:
            continue
        seen.add(key)
        ordered.append(p)
    if not ordered:
        return []
    picked = [ordered[0], *reversed(ordered[1:])]
    out: list[Prompt] = []
    total = 0
    for p in picked:
        size = min(len(p.text), MAX_PROMPT_CHARS)
        if out and (len(out) >= max_prompts or total + size > max_total_chars):
            break
        out.append(p)
        total += size
    return out


def build_state(prompts: Sequence[Prompt], pr: PrInput, comment: CommentInput) -> str:
    """The shared jev state: prompts (ask first, then newest), PR headline, comment."""
    lines = [
        "A developer steered a coding agent with the prompts below; the agent opened a pull "
        "request, and a reviewer then left the review comment at the end.",
        "",
        "## Human prompts (the original ask first, then the most recent first)",
    ]
    for i, p in enumerate(prompts):
        label = "original ask" if i == 0 else f"prompt at {p.occurred_at:%Y-%m-%d %H:%M}"
        lines += [f"### {label}", _clip(p.text, MAX_PROMPT_CHARS), ""]
    lines += [
        "## Pull request",
        f"{pr.repo_full_name}#{pr.pr_number}: {_clip(pr.title, 300)}",
    ]
    body = _clip(_HTML_COMMENT_RE.sub(" ", pr.body or ""), MAX_PR_BODY_CHARS)
    if body:
        lines += [body]
    lines += [
        "",
        f"## Review comment ({comment.reviewer_kind} reviewer, class: {comment.klass})",
    ]
    if comment.path:
        lines.append(f"File: {comment.path}")
    lines.append(_clip(_HTML_COMMENT_RE.sub(" ", comment.body or ""), MAX_COMMENT_CHARS))
    return "\n".join(lines)


def _prob(value: Any) -> float | None:
    try:
        return None if value is None else float(value)
    except (TypeError, ValueError):
        return None


def to_row(
    comment: CommentInput,
    session_ids: Sequence[str],
    link_confidence: str,
    result: JevResult,
    qs: QuestionSet = QUESTION_SET,
) -> ObjectiveRow:
    """Map jev answers to a row. v2 derives ``missing`` from its booleans."""
    if qs.version >= 2:
        return _to_row_v2(comment, session_ids, link_confidence, result, qs)
    missing_answer: Mapping[str, Any] = result.answers.get("missing") or {}
    probs = missing_answer.get("probabilities") or {}
    choice = missing_answer.get("choice")
    return ObjectiveRow(
        comment_id=comment.comment_id,
        pr_id=comment.pr_id,
        question_set=qs.key,
        originating_session_ids=list(session_ids),
        link_confidence=link_confidence,
        issue_unspecified_p=_prob(result.probability("issue_unspecified")),
        preventable_p=_prob(result.probability("preventable_by_prompt")),
        missing=choice if choice in MISSING_CHOICES else None,
        missing_probs={k: p for k, v in probs.items() if (p := _prob(v)) is not None},
        agent_error_p=_prob(result.probability("agent_error_despite_spec")),
        input_tokens=result.input_tokens,
    )


# ---------------------------------------------------------------------------
# v2: richer state, boolean answers, deterministic aftermath
# ---------------------------------------------------------------------------

#: Per-part character budgets of the v2 state, in state order. Their sum (plus
#: headings) stays well under :data:`~neura.telemetry.jev.MAX_STATE_CHARS`.
V2_BUDGETS: dict[str, int] = {
    "comment": 4_000,
    "diff_hunk": 6_000,
    "prompts": 24_000,
    "plan": 8_000,
    "pr": 1_800,
    "aftermath": 600,
    "prior": 1_500,
}
MAX_PRIOR_COMMENTS = 3
MAX_PRIOR_LINE_CHARS = 200
MAX_PLAN_MESSAGES = 3
#: Room kept for headings and the framing line when checking the total.
_STATE_OVERHEAD = 2_000
assert sum(V2_BUDGETS.values()) + _STATE_OVERHEAD <= MAX_STATE_CHARS


@dataclass(frozen=True)
class Aftermath:
    """What happened to the comment after it was posted, from stored PR data only.

    ``lines_changed``: GitHub marked the thread outdated (the anchored lines changed in
    a later push), or REST reports no current ``line`` for an anchored comment.
    ``addressed``: True on any of resolved / lines changed / a later commit touching
    the lines / an affirming reply (``github_pr_comment_facts.addressed_evidence``);
    False when the thread state or the line anchor is known and none happened; None
    when there is nothing to go on.
    """

    resolved: bool | None
    lines_changed: bool | None
    later_commits: int
    reply_addressed: bool
    addressed: bool | None
    evidence: tuple[str, ...] = ()

    def as_dict(self) -> dict[str, Any]:
        return {
            "resolved": self.resolved,
            "lines_changed": self.lines_changed,
            "later_commits": self.later_commits,
            "reply_addressed": self.reply_addressed,
            "addressed": self.addressed,
            "evidence": list(self.evidence),
        }


def compute_aftermath(
    *,
    is_resolved: bool | None,
    is_outdated: bool | None,
    line: int | None,
    original_line: int | None,
    later_commits: int = 0,
    facts_evidence: Sequence[str] | None = None,
) -> Aftermath:
    """Deterministic aftermath of one review comment (see :class:`Aftermath`)."""
    evidence = set(facts_evidence or ())
    lines_changed: bool | None
    if is_outdated is not None:
        lines_changed = bool(is_outdated)
    elif original_line:
        lines_changed = not line
    else:
        lines_changed = None
    if "outdated" in evidence or "commit_touch" in evidence:
        lines_changed = True
    resolved = True if "resolved" in evidence else is_resolved
    reply = "reply" in evidence
    signals = []
    if resolved:
        signals.append("resolved")
    if lines_changed:
        signals.append("lines_changed")
    if "commit_touch" in evidence:
        signals.append("commit_touch")
    if reply:
        signals.append("reply")
    addressed: bool | None
    if signals:
        addressed = True
    elif resolved is not None or lines_changed is not None:
        addressed = False
    else:
        addressed = None
    return Aftermath(
        resolved, lines_changed, int(later_commits or 0), reply, addressed, tuple(signals)
    )


def aftermath_from_row(row: Mapping[str, Any]) -> Aftermath:
    """:func:`compute_aftermath` over a candidate / review-comment row."""
    ev = row.get("addressed_evidence")
    return compute_aftermath(
        is_resolved=row.get("is_resolved"),
        is_outdated=row.get("is_outdated"),
        line=row.get("line"),
        original_line=row.get("original_line"),
        later_commits=row.get("later_commits") or 0,
        facts_evidence=list(ev) if isinstance(ev, (list, tuple)) else None,
    )


@dataclass(frozen=True)
class PriorComment:
    """An earlier review comment of the same theme: first line only, no other text."""

    first_line: str
    pr_number: int | None = None
    path: str | None = None


@dataclass(frozen=True)
class SessionPlan:
    """Plan / final assistant summary of an originating session (assistant text only)."""

    texts: tuple[str, ...] = ()


def _section(title: str, body: str, budget: int) -> list[str]:
    body = _clip(body, budget)
    return [f"## {title}", body, ""] if body else []


def _prompts_text(prompts: Sequence[Prompt], budget: int) -> str:
    parts: list[str] = []
    for i, p in enumerate(prompts):
        label = "original ask" if i == 0 else f"prompt at {p.occurred_at:%Y-%m-%d %H:%M}"
        parts.append(f"### {label}\n{_clip(p.text, MAX_PROMPT_CHARS)}")
    text = "\n\n".join(parts)
    if len(text) <= budget:
        return text
    # Keep whole prompts from the front (the ask first, then newest) within budget.
    out, total = [], 0
    for part in parts:
        if out and total + len(part) + 2 > budget:
            break
        out.append(part)
        total += len(part) + 2
    return _clip("\n\n".join(out), budget)


def _aftermath_text(a: Aftermath | None) -> str:
    if a is None:
        return ""

    def yn(v: bool | None) -> str:
        return "unknown" if v is None else ("yes" if v else "no")

    return "\n".join(
        [
            f"- thread resolved: {yn(a.resolved)}",
            f"- commented lines changed by a later push: {yn(a.lines_changed)}",
            f"- later commits on the PR: {a.later_commits}",
            f"- a reply says it was fixed: {yn(a.reply_addressed)}",
        ]
    )


def build_state_v2(
    prompts: Sequence[Prompt],
    pr: PrInput,
    comment: CommentInput,
    *,
    diff_hunk: str | None = None,
    plan: SessionPlan | None = None,
    aftermath: Aftermath | None = None,
    prior: Sequence[PriorComment] = (),
    budgets: Mapping[str, int] = V2_BUDGETS,
) -> str:
    """The v2 jev state: comment → diff hunk → prompts → plan, then PR, aftermath, theme.

    Every part is clipped to its own budget; the result never exceeds
    :data:`~neura.telemetry.jev.MAX_STATE_CHARS`.
    """
    lines = [
        "A developer steered a coding agent with the prompts below; the agent opened a pull "
        "request, and a reviewer left the review comment below on it.",
        "",
        f"## Review comment ({comment.reviewer_kind} reviewer, class: {comment.klass})",
    ]
    if comment.path:
        lines.append(f"File: {_clip(comment.path, 300)}")
    lines += [_clip(_HTML_COMMENT_RE.sub(" ", comment.body or ""), budgets["comment"]), ""]
    if diff_hunk and diff_hunk.strip():
        # The anchor is the hunk's last line: keep the tail when clipping.
        hunk = diff_hunk.strip()
        if len(hunk) > budgets["diff_hunk"]:
            hunk = "…" + hunk[-(budgets["diff_hunk"] - 1) :]
        lines += ["## Diff hunk the comment is anchored on (last line = commented line)", hunk, ""]
    lines += [
        "## Human prompts (the original ask first, then the most recent first)",
        _prompts_text(prompts, budgets["prompts"]),
        "",
    ]
    if plan and plan.texts:
        # A plan (if any) plus the last final messages: all kept, sharing the budget, so a
        # requirement stated only in the plan is never dropped.
        texts = [t for t in plan.texts if t.startswith("Plan:")][-1:]
        texts += [t for t in plan.texts if not t.startswith("Plan:")][-MAX_PLAN_MESSAGES:]
        share = max(200, budgets["plan"] // max(1, len(texts)) - 2)
        body = "\n\n".join(_clip(t, share) for t in texts)
        lines += _section(
            "Agent plan / final summary before the PR (assistant messages)", body, budgets["plan"]
        )
    pr_text = f"{pr.repo_full_name}#{pr.pr_number}: {_clip(pr.title, 300)}"
    body = _clip(_HTML_COMMENT_RE.sub(" ", pr.body or ""), MAX_PR_BODY_CHARS)
    if body:
        pr_text += "\n" + body
    lines += _section("Pull request", pr_text, budgets["pr"])
    lines += _section(
        "Aftermath (what happened after the comment)",
        _aftermath_text(aftermath),
        budgets["aftermath"],
    )
    if prior:
        prior_text = "\n".join(
            f"- {_clip(p.first_line, MAX_PRIOR_LINE_CHARS)}"
            + (f" (PR #{p.pr_number})" if p.pr_number else "")
            for p in prior[:MAX_PRIOR_COMMENTS]
        )
        lines += _section(
            "Earlier comments of the same theme in this repo area (first lines)",
            prior_text,
            budgets["prior"],
        )
    state = "\n".join(lines).rstrip()
    return state if len(state) <= MAX_STATE_CHARS else state[: MAX_STATE_CHARS - 1] + "…"


def derive_missing(preventable_p: float | None, probs: Mapping[str, float | None]) -> str | None:
    """v1-compatible ``missing`` from the v2 booleans (keeps the review panels working).

    Not preventable → ``none``. Otherwise the first gap that applies: requirement or
    constraint not stated (the one less likely stated) → that; verification would have
    caught it → ``verification``; not knowable before coding, or a repo convention the
    prompt did not carry → ``context``. None when nothing applies (the panel then
    counts it as a spec gap, as v1 did for a NULL choice).
    """
    if preventable_p is None:
        return None
    if preventable_p < 0.5:
        return "none"
    req = probs.get("requirement_stated_p")
    con = probs.get("constraint_stated_p")
    gaps = [
        (p, k) for k, p in (("requirement", req), ("constraint", con)) if p is not None and p < 0.5
    ]
    if gaps:
        return min(gaps)[1]
    ver = probs.get("verification_would_catch_p")
    if ver is not None and ver >= 0.5:
        return "verification"
    know = probs.get("knowable_before_coding_p")
    conv = probs.get("convention_documented_p")
    if (know is not None and know < 0.5) or (conv is not None and conv >= 0.5):
        return "context"
    return None


def _to_row_v2(
    comment: CommentInput,
    session_ids: Sequence[str],
    link_confidence: str,
    result: JevResult,
    qs: QuestionSet,
) -> ObjectiveRow:
    probs = {col: _prob(result.probability(q)) for q, col in V2_BOOLEANS.items()}
    preventable = _prob(result.probability("preventable_by_prompt"))
    return ObjectiveRow(
        comment_id=comment.comment_id,
        pr_id=comment.pr_id,
        question_set=qs.key,
        originating_session_ids=list(session_ids),
        link_confidence=link_confidence,
        issue_unspecified_p=_prob(result.probability("issue_unspecified")),
        preventable_p=preventable,
        missing=derive_missing(preventable, probs),
        missing_probs={},
        agent_error_p=_prob(result.probability("agent_error_despite_spec")),
        input_tokens=result.input_tokens,
        v2_probs=probs,
    )
