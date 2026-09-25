"""Real-time prompt coach (project 033): question set, trivial-prompt filter, nudge builder.

The coach scores each human prompt with jev as it is submitted. Mode ``log_only`` (the default)
only records the scores; ``nudge`` would hand the hook a short ``additional_context`` naming the
spec criteria the prompt is missing. The nudge builder is implemented and tested but stays off
until ``COACH_MODE=nudge``.
"""

from __future__ import annotations

import hashlib
import re
from typing import Any

from neura.telemetry.jev import QuestionSet

#: Spec-completeness criteria. Order is load-bearing: jev returns ``probabilities`` keyed by how
#: many criteria are met, and :data:`CRITERIA_NUDGES` pairs each criterion with its nudge line.
SPEC_CRITERIA: tuple[str, ...] = (
    "Names the specific files, components, functions or areas to change",
    "States what done looks like (the expected result or acceptance criteria)",
    "Says how to verify the result (tests to run, commands, what to check)",
    "States constraints (what must not change, limits, conventions to follow)",
    "Gives the context needed to act (error output, background, links, prior decisions)",
)

CRITERIA_NUDGES: dict[str, str] = {
    SPEC_CRITERIA[0]: "which files or components are in scope",
    SPEC_CRITERIA[1]: "what done looks like",
    SPEC_CRITERIA[2]: "how to verify it",
    SPEC_CRITERIA[3]: "the constraints to respect",
    SPEC_CRITERIA[4]: "the context needed (errors, background, links)",
}

TASK_TYPES: dict[str, str] = {
    "bugfix": "Fix a defect or failing behaviour",
    "feature": "Build new functionality",
    "refactor": "Restructure code without changing behaviour",
    "question": "Ask for an explanation or information, no change requested",
    "review": "Review or critique existing work",
    "ops": "Run, deploy, configure or operate something",
    "docs": "Write or edit documentation",
    "other": "None of the above",
}

COACH_QUESTIONS = QuestionSet(
    name="prompt_coach",
    version=1,
    questions={
        "spec_completeness": {
            "type": "score",
            "instructions": (
                "The state is a prompt a developer sent to an AI coding agent. "
                "How many of these does the prompt do?"
            ),
            "criteria": list(SPEC_CRITERIA),
        },
        "vague": {
            "type": "boolean",
            "instructions": (
                "Is this prompt too vague for a coding agent to act on without guessing "
                "what the developer wants?"
            ),
        },
        "task_type": {
            "type": "choice",
            "instructions": "What kind of task does this prompt ask the coding agent to do?",
            "criteria": dict(TASK_TYPES),
        },
    },
)

_TRIVIAL_MAX_WORDS = 3
_WORD = re.compile(r"\S+")


def prompt_hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8", "surrogatepass")).hexdigest()


def skip_reason(text: str) -> str | None:
    """Why a prompt is not worth evaluating, or ``None`` to evaluate it."""
    stripped = text.strip()
    if not stripped:
        return "empty"
    if stripped.startswith("/"):
        return "slash_command"
    if len(_WORD.findall(stripped)) <= _TRIVIAL_MAX_WORDS:
        return "short"
    return None


def missing_criteria(answer: dict[str, Any] | None, *, threshold: float = 0.5) -> list[str] | None:
    """Criteria the prompt most likely misses, from a jev ``score`` answer.

    Jev returns a distribution over *how many* criteria are met, not which ones. When the answer
    carries per-criterion probabilities (``criteria`` = ``{criterion: p}``) those are used;
    otherwise the expected count ``round(score * n)`` says how many are met and the rest are
    treated as missing in :data:`SPEC_CRITERIA` order (most specific first). ``None`` means the
    answer is unusable.
    """
    if not isinstance(answer, dict):
        return None
    per = answer.get("criteria")
    if isinstance(per, dict) and per:
        return [c for c in SPEC_CRITERIA if float(per.get(c, 1.0)) < threshold]
    score = answer.get("score")
    if not isinstance(score, int | float):
        return None
    met = max(0, min(len(SPEC_CRITERIA), round(float(score) * len(SPEC_CRITERIA))))
    return list(SPEC_CRITERIA[met:]) if met < len(SPEC_CRITERIA) else []


def build_nudge(answers: dict[str, Any], *, vague_threshold: float = 0.7) -> str | None:
    """Short ``additional_context`` for ``nudge`` mode; ``None`` when the prompt looks fine."""
    missing = missing_criteria(answers.get("spec_completeness"))
    vague = (answers.get("vague") or {}).get("probability")
    is_vague = isinstance(vague, int | float) and vague >= vague_threshold
    if not missing and not is_vague:
        return None
    parts: list[str] = []
    if is_vague:
        parts.append("The user's request may be ambiguous.")
    if missing:
        items = ", ".join(CRITERIA_NUDGES[c] for c in missing)
        parts.append(f"It does not state {items}.")
    parts.append("If you would otherwise guess, ask one short clarifying question first.")
    return " ".join(parts)
