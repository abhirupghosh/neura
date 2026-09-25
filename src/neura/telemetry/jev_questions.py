"""Versioned jev question sets for ingestion scoring (project 033).

Three sets, each asked in one request against its own ``state``:

* :data:`PROMPT_SEMANTIC` — one human prompt. Booleans for the semantic features the
  deterministic lexicons get wrong (``vague`` rule precision was 0.05 against two raters), one
  boolean per specification criterion (:data:`SPEC_CRITERIA`), and a ``choice`` task type.

**Spec completeness is five booleans, not a jev ``score``.** Jev's ``score`` type treats its
``criteria`` as *ordered levels* and returns an interpolated rung index with probabilities over the
rungs (``"0"`` .. ``"n-1"``); it does not say which items of a checklist a prompt meets. The five
criteria are independent, so each is its own ``boolean`` question in the same request, and
:func:`spec_score` is the documented aggregate: the **mean of the five probabilities** (0..1, the
expected fraction of criteria met). The per-criterion probabilities are stored alongside it
(``spec_criteria_probs``) so consumers such as the coach can say *which* criteria are missing.
No ordered-level ``score`` is asked: the mean already orders prompts, and a second, differently
defined completeness number would invite the two to be confused.
* :data:`FAILURE_MODE_CONFIRM` — one boolean per failure mode. Only the candidate's own mode is
  asked (:func:`failure_mode_set`), against a bounded window of session events around the events
  the rule pointed at (:mod:`neura.telemetry.jev_windows`).
* :data:`SESSION_OUTCOME` — the session's first ask, the agent's final summary, the changed files
  and the last check outcomes; a ``choice`` outcome plus a "beyond the ask" boolean.

Wording follows the project 033 labelling rubric so jev answers stay comparable with the hand /
Sonnet labels the rules were validated against. **Changing any wording, label or criterion means
bumping the set's ``version``**: stored rows carry :attr:`QuestionSet.key`, and rows whose key is
not current are re-evaluated by ``--jev-only`` backfills.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from neura.telemetry.jev import QuestionSet


def _bool(instructions: str) -> dict[str, str]:
    return {"type": "boolean", "instructions": instructions}


# ---------------------------------------------------------------- prompts

PROMPT_BOOLEAN_FEATURES: tuple[str, ...] = (
    "vague",
    "acceptance_criteria",
    "verification",
    "multiple_asks",
    "question",
    "identifier_ref",
    "example",
    "repro_steps",
)

TASK_TYPES: dict[str, str] = {
    "bugfix": "Fix a defect, error, failing test or broken behaviour.",
    "feature": "Add new behaviour, a new capability, endpoint, page or option.",
    "refactor": "Restructure, rename, clean up or simplify code without changing behaviour.",
    "investigation": "Explain, analyse, research, review or answer a question; no change asked.",
    "ops": "Deploy, release, run infrastructure, CI, git/PR housekeeping or environment setup.",
    "docs": "Write or update documentation, specs, READMEs or comments.",
    "other": "None of the above, or a bare continuation such as 'yes' or 'go ahead'.",
}

#: Specification criteria: question name -> what the prompt must do. Order is the coach's nudge
#: order (most specific first). Each is asked as an independent ``boolean``.
SPEC_CRITERIA: dict[str, str] = {
    "names_components": (
        "Names the specific files, directories, modules, functions or components to work on."
    ),
    "states_done_criteria": (
        "States what done looks like: the expected behaviour or the conditions that must hold."
    ),
    "says_how_to_verify": (
        "Says how to verify the result (tests to run, a command, a screenshot, numbers to compare)."
    ),
    "states_constraints": (
        "States constraints on how to do it (what not to touch, what to keep, scope limits, "
        "conventions to follow)."
    ),
    "gives_context": (
        "Gives the context the agent needs (error output, background, examples, links, prior "
        "decisions) to act without guessing."
    ),
}


def spec_questions() -> dict[str, dict[str, str]]:
    """One ``boolean`` question per :data:`SPEC_CRITERIA` entry."""
    return {
        name: _bool(
            "The state is one human prompt to a coding agent. Does the prompt do the following? "
            + text
        )
        for name, text in SPEC_CRITERIA.items()
    }


def spec_probabilities(answers: Mapping[str, Any]) -> dict[str, float]:
    """``criterion -> probability`` for the spec booleans jev answered (missing ones omitted)."""
    out: dict[str, float] = {}
    for name in SPEC_CRITERIA:
        p = (answers.get(name) or {}).get("probability")
        if isinstance(p, int | float) and not isinstance(p, bool):
            out[name] = float(p)
    return out


def spec_score(answers: Mapping[str, Any]) -> float | None:
    """Mean of the five spec-criterion probabilities; ``None`` unless all five were answered."""
    probs = spec_probabilities(answers)
    if len(probs) != len(SPEC_CRITERIA):
        return None
    return sum(probs.values()) / len(probs)


PROMPT_SEMANTIC = QuestionSet(
    "prompt_semantic",
    2,
    {
        "vague": _bool(
            "The state is one human prompt to a coding agent. Is the core ask vague, so the agent "
            "would have to guess the goal or scope (e.g. 'fix it', 'make it better', 'clean this "
            "up', 'do the thing') with no clarifying context in the prompt? Short approvals or "
            "continuations ('yes', 'merged', 'go ahead') are NOT vague."
        ),
        "acceptance_criteria": _bool(
            "Does the prompt state what done or correct looks like (expected behaviour, conditions "
            "that must hold, 'should return X', 'done when ...')?"
        ),
        "verification": _bool(
            "Does the prompt tell the agent how to verify the result (run tests, check a "
            "screenshot, curl, compare numbers, run a review)?"
        ),
        "multiple_asks": _bool("Does the prompt ask for two or more distinct, separable tasks?"),
        "question": _bool(
            "Is the prompt primarily a question to answer, rather than an instruction to do "
            "something?"
        ),
        "identifier_ref": _bool(
            "Does the prompt name a specific code identifier (function, class, variable, table, "
            "endpoint, CLI flag), usually backticked or clearly code?"
        ),
        "example": _bool(
            "Does the prompt give a concrete example of input or output, a sample, a code snippet "
            "or 'like this'?"
        ),
        "repro_steps": _bool("Does the prompt give steps to reproduce a problem?"),
        **spec_questions(),
        "task_type": {
            "type": "choice",
            "instructions": "What kind of task does this prompt ask the coding agent to do?",
            "criteria": dict(TASK_TYPES),
        },
    },
)

# ---------------------------------------------------------------- failure modes

FAILURE_MODE_QUESTIONS: dict[str, str] = {
    "correction_loop": (
        "The human corrects or redirects the agent because it misunderstood or did the wrong "
        "thing ('no, I meant', 'that's not what I asked', 'revert that', 'still broken')."
    ),
    "retry_spiral": (
        "The agent runs the same (or essentially the same) failing command 3 or more times in a "
        "row without meaningfully changing anything in between."
    ),
    "search_loop": (
        "The agent does 10 or more consecutive reads or searches without editing or running a "
        "check, AND this looks unproductive (circling), not a legitimate read-only investigation "
        "the human asked for. A requested read-only analysis does not count."
    ),
    "thrashing": (
        "The agent edits the same code back and forth (undoing its own earlier edits) or runs git "
        "restore / reset / checkout to throw away its own work."
    ),
    "false_progress": (
        "The agent claims success ('tests pass', 'done', 'all checks passed', 'fixed') when the "
        "evidence shows the relevant check failed or never ran."
    ),
    "post_compaction_loss": (
        "After a context compaction or continuation, the agent forgets something established "
        "earlier (re-asks, re-reads needlessly, or violates an earlier instruction), or the human "
        "has to restate it."
    ),
    "scope_creep": (
        "The agent changes files or does work clearly outside what the human asked for (not "
        "incidental, necessary edits)."
    ),
    "avoidable_question": (
        "The agent asks the human something that the human had already answered or that the "
        "prompt or context clearly specified."
    ),
    "rewound_branch": (
        "The conversation was rewound or branched and work was abandoned (visible as a restart "
        "of the same request or an explicit rewind)."
    ),
    "stuck_loop": "The agent is stuck repeating itself until it is stopped.",
    "bad_outcome": "The session ends abandoned or errored.",
}

#: Modes jev confirms. ``interruption`` / ``tool_denial`` are mechanical counts from the session
#: shape (``telemetry_fact_sessions``) and are trusted as-is.
CONFIRMABLE_MODES: tuple[str, ...] = tuple(FAILURE_MODE_QUESTIONS)

FAILURE_MODE_CONFIRM = QuestionSet(
    "failure_mode_confirm",
    1,
    {
        mode: _bool(
            "The state is a condensed coding-agent session timeline; lines marked '>>>' are the "
            "events a rule pointed at, but judge the whole excerpt. Did this failure mode really "
            f"occur? {text}"
        )
        for mode, text in FAILURE_MODE_QUESTIONS.items()
    },
)


def failure_mode_set(mode: str) -> QuestionSet:
    """The single-question slice of :data:`FAILURE_MODE_CONFIRM` for ``mode``.

    Keeps the parent's name and version, so stored rows carry ``failure_mode_confirm.v1``.
    """
    return QuestionSet(
        FAILURE_MODE_CONFIRM.name,
        FAILURE_MODE_CONFIRM.version,
        {mode: FAILURE_MODE_CONFIRM.questions[mode]},
    )


# ---------------------------------------------------------------- outcomes

OUTCOMES: dict[str, str] = {
    "satisfied": "The agent did what was asked and the result looks complete and working.",
    "partial": "Some of the ask was done, but parts are missing, unverified or left for later.",
    "not_satisfied": "The result does not do what was asked, or checks are failing.",
    "abandoned": "The session stops before the work was really attempted or finished.",
    "unclear": "The excerpt does not show enough to judge.",
}

SESSION_OUTCOME = QuestionSet(
    "session_outcome",
    1,
    {
        "outcome": {
            "type": "choice",
            "instructions": (
                "The state shows a coding-agent session: the human's first request(s), the "
                "agent's final message, the files it changed and the last test / lint / build "
                "outcomes. How well did the session satisfy the human's request?"
            ),
            "criteria": dict(OUTCOMES),
        },
        "beyond_ask": _bool(
            "Did the agent do substantial work beyond what the human asked for (extra features, "
            "unrelated refactors, files outside the request), not incidental necessary edits?"
        ),
    },
)

ALL_SETS: tuple[QuestionSet, ...] = (PROMPT_SEMANTIC, FAILURE_MODE_CONFIRM, SESSION_OUTCOME)
CURRENT_KEYS: dict[str, str] = {qs.name: qs.key for qs in ALL_SETS}
