"""Build the bounded jev ``state`` strings for project 033 ingestion scoring.

Pure functions over the provider-neutral :class:`~neura.telemetry.session_failure_modes.Step`
timeline (the same normalisation the deterministic rules run on), so a window shows jev exactly
the calls, results, agent text and prompts the rule saw:

* :func:`prompt_state` — one human prompt, head+tail clipped.
* :func:`failure_window` — a timeline excerpt around a candidate detection's evidence events
  (marked ``>>>``), grown outward from every anchor until :data:`WINDOW_MAX_CHARS`.
* :func:`outcome_state` — first ask(s), the agent's final message, changed files and the last
  test / lint / build outcomes.

:func:`input_hash` fingerprints ``(question set key, state)``; a stored answer is reused while the
hash matches, so hourly re-derivation of a session never re-asks an unchanged question.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterable, Sequence
from typing import Any

from neura.telemetry.jev import clip_state
from neura.telemetry.session_failure_modes import Detection, Step

WINDOW_MAX_CHARS = 20_000
PROMPT_MAX_CHARS = 12_000
OUTCOME_MAX_CHARS = 20_000

_PROMPT_LINE_CHARS = 1_200
_AGENT_LINE_CHARS = 600
_CALL_LINE_CHARS = 300
_DETAILS_CHARS = 1_500
_HEADER_PROMPT_CHARS = 1_500
_OUTCOME_PROMPT_CHARS = 4_000
_OUTCOME_FINAL_CHARS = 6_000
_OUTCOME_MAX_FILES = 100
_OUTCOME_PROMPTS = 2
_GAP = "  …"


def input_hash(key: str, state: str) -> str:
    return hashlib.sha256(f"{key}\n{state}".encode()).hexdigest()[:32]


def _one_line(text: str | None, limit: int) -> str:
    s = " ".join((text or "").split())
    return s if len(s) <= limit else s[: limit - 1] + "…"


def prompt_state(text: str) -> str:
    return "Human prompt to a coding agent:\n\n" + clip_state(text or "", PROMPT_MAX_CHARS)


def render_step(s: Step) -> str | None:
    """One timeline line, or ``None`` for steps that carry no signal on their own."""
    if s.kind == "prompt":
        tag = "HUMAN /slash" if s.tool_name == "slash" else "HUMAN"
        return f"[{tag} #{s.prompt_index}] {_one_line(s.text, _PROMPT_LINE_CHARS)}"
    if s.kind == "agent_text":
        return f"[AGENT] {_one_line(s.text, _AGENT_LINE_CHARS)}"
    if s.kind == "compaction":
        return "[CONTEXT COMPACTION]"
    if s.kind == "call":
        target = s.command or ", ".join(list(s.changes) or list(s.paths))
        outcome = "" if s.failed is None else (" -> FAILED" if s.failed else " -> ok")
        tool = s.tool_name or "tool"
        return f"[CALL {tool} {s.category}] {_one_line(target, _CALL_LINE_CHARS)}{outcome}"
    if s.kind == "result" and s.check:
        return f"[RESULT {s.check}] {'FAILED' if s.failed else 'passed'}"
    return None


def _anchors(steps: Sequence[Step], d: Detection) -> list[int]:
    evidence = set(d.evidence)
    prompt_idx = set((d.details or {}).get("prompt_indexes") or ())
    out = [
        i
        for i, s in enumerate(steps)
        if (s.event_id and s.event_id in evidence)
        or (s.kind == "prompt" and s.prompt_index in prompt_idx)
    ]
    if out:
        return out
    if d.first_ts is not None and steps:
        return [min(range(len(steps)), key=lambda i: abs(steps[i].ts - d.first_ts))]
    return [len(steps) - 1] if steps else []


def _priority(anchors: Sequence[int], n: int) -> Iterable[int]:
    """Anchors first, then rings of growing radius around every anchor."""
    yield from anchors
    for radius in range(1, n):
        for a in anchors:
            for i in (a - radius, a + radius):
                if 0 <= i < n:
                    yield i


def failure_window(steps: Sequence[Step], d: Detection, *, limit: int = WINDOW_MAX_CHARS) -> str:
    """Timeline excerpt for confirming candidate ``d``; never longer than ``limit`` chars."""
    lines = [render_step(s) for s in steps]
    first_prompt = next((s for s in steps if s.kind == "prompt"), None)
    details = json.dumps(d.details or {}, default=str, sort_keys=True)
    header = [
        f"Candidate failure mode: {d.mode} (rule count {d.count})",
        f"Rule details: {_one_line(details, _DETAILS_CHARS)}",
    ]
    if first_prompt is not None:
        header.append(f"First human prompt: {_one_line(first_prompt.text, _HEADER_PROMPT_CHARS)}")
    header.append("Timeline excerpt ('>>>' = events the rule pointed at):")
    head = "\n".join(header) + "\n"

    anchors = _anchors(steps, d)
    anchor_set = set(anchors)
    budget = limit - len(head)
    chosen: set[int] = set()
    for i in _priority(anchors, len(lines)):
        line = lines[i]
        if line is None or i in chosen:
            continue
        cost = len(line) + 5 + len(_GAP) + 1  # marker, newline and a possible gap line
        if cost > budget:
            break
        chosen.add(i)
        budget -= cost

    out: list[str] = []
    prev = -1
    for i in sorted(chosen):
        if any(lines[j] for j in range(prev + 1, i)):
            out.append(_GAP)  # something renderable was skipped
        out.append((">>> " if i in anchor_set else "    ") + (lines[i] or ""))
        prev = i
    if any(lines[j] for j in range(prev + 1, len(lines))):
        out.append(_GAP)
    text = head + "\n".join(out)
    return text if len(text) <= limit else text[: limit - 1] + "…"


def outcome_state(
    steps: Sequence[Step], changed_paths: Iterable[str], *, limit: int = OUTCOME_MAX_CHARS
) -> str | None:
    """State for :data:`~neura.telemetry.jev_questions.SESSION_OUTCOME`; ``None`` with no ask."""
    prompts = [s for s in steps if s.kind == "prompt" and s.tool_name != "slash"]
    if not prompts:
        prompts = [s for s in steps if s.kind == "prompt"]
    if not prompts:
        return None
    final = next((s for s in reversed(steps) if s.kind == "agent_text" and s.text.strip()), None)
    last: dict[str, bool] = {}
    for s in steps:
        if s.kind == "result" and s.check in ("tests", "lint", "build"):
            last[s.check] = not s.failed
    files = sorted(set(changed_paths))
    parts = ["Human request(s):"]
    for p in prompts[:_OUTCOME_PROMPTS]:
        parts.append(clip_state(p.text or "", _OUTCOME_PROMPT_CHARS))
    if len(prompts) > _OUTCOME_PROMPTS:
        parts.append(f"(+{len(prompts) - _OUTCOME_PROMPTS} later human prompts not shown)")
    parts.append("\nAgent's final message:")
    parts.append(clip_state(final.text, _OUTCOME_FINAL_CHARS) if final else "(none)")
    parts.append(f"\nFiles changed ({len(files)}):")
    parts.append("\n".join(files[:_OUTCOME_MAX_FILES]) or "(none)")
    if len(files) > _OUTCOME_MAX_FILES:
        parts.append(f"(+{len(files) - _OUTCOME_MAX_FILES} more)")
    parts.append("\nLast check outcomes:")
    parts.append(
        "\n".join(
            f"{c}: {'passed' if last[c] else 'FAILED'}" if c in last else f"{c}: did not run"
            for c in ("tests", "lint", "build")
        )
    )
    return clip_state("\n".join(parts), limit)


def answer_summary(answers: dict[str, Any]) -> dict[str, Any]:
    """Drop anything but the typed answer fields jev returns (keeps stored JSONB small)."""
    keep = ("type", "probability", "choice", "probabilities", "confidence", "score")
    return {k: {f: v[f] for f in keep if f in v} for k, v in answers.items() if isinstance(v, dict)}
