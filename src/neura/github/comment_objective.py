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
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from neura.telemetry.jev import JevResult, QuestionSet

#: Only comments that could plausibly trace back to the ask. Nits, acks,
#: questions, docs and "other" are skipped; ``excluded`` never qualifies.
ELIGIBLE_CLASSES: frozenset[str] = frozenset({"spec_mismatch", "defect", "missing_tests", "design"})
#: CI bots post status, not review; ``unknown`` authors stay in (mostly humans).
INELIGIBLE_REVIEWER_KINDS: frozenset[str] = frozenset({"ci_bot"})

MISSING_CHOICES: tuple[str, ...] = ("requirement", "constraint", "verification", "context", "none")

QUESTION_SET = QuestionSet(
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
