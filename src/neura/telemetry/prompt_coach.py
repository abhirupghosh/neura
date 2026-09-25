"""Real-time prompt coach (project 033): question set, trivial-prompt filter, nudge builder.

The coach scores each human prompt with jev as it is submitted: five independent spec-criterion
booleans (shared with ingestion, :data:`~neura.telemetry.jev_questions.SPEC_CRITERIA`),
``vague`` and ``task_type``. ``spec_score`` is the mean of the five probabilities
(:func:`~neura.telemetry.jev_questions.spec_score`). Mode ``log_only`` (the default)
only records the scores; ``nudge`` would hand the hook a short ``additional_context`` naming the
spec criteria the prompt is missing. The nudge builder is implemented and tested but stays off
until ``COACH_MODE=nudge``.
"""

from __future__ import annotations

import hashlib
import re
from typing import Any

from neura.telemetry.jev import QuestionSet
from neura.telemetry.jev_questions import (
    SPEC_CRITERIA,
    spec_probabilities,
    spec_questions,
)

#: Nudge phrase per spec criterion (:data:`~neura.telemetry.jev_questions.SPEC_CRITERIA`, the
#: same five booleans ingestion asks). Order is the nudge order.
CRITERIA_NUDGES: dict[str, str] = {
    "names_components": "which files or components are in scope",
    "states_done_criteria": "what done looks like",
    "says_how_to_verify": "how to verify it",
    "states_constraints": "the constraints to respect",
    "gives_context": "the context needed (errors, background, links)",
}
assert tuple(CRITERIA_NUDGES) == tuple(SPEC_CRITERIA)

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
    version=2,
    questions={
        **spec_questions(),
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


def missing_criteria(answers: dict[str, Any] | None, *, threshold: float = 0.5) -> list[str] | None:
    """Spec criteria the prompt most likely misses (probability < ``threshold``), in nudge order.

    Reads the five per-criterion ``boolean`` answers. ``None`` means the answer is unusable (not
    every criterion was answered).
    """
    if not isinstance(answers, dict):
        return None
    probs = spec_probabilities(answers)
    if len(probs) != len(SPEC_CRITERIA):
        return None
    return [c for c in SPEC_CRITERIA if probs[c] < threshold]


def build_nudge(answers: dict[str, Any], *, vague_threshold: float = 0.7) -> str | None:
    """Short ``additional_context`` for ``nudge`` mode; ``None`` when the prompt looks fine."""
    missing = missing_criteria(answers)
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
