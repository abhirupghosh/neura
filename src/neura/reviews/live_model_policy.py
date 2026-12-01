"""Live review model policy, separate from the frozen accuracy model map.

Unknown, Codex and uncertain authors receive Opus at medium effort. Opus-led
PRs receive Sol at medium effort. Only final commit authorship trailers count;
PR descriptions, branch names and generic Claude session links do not prove Opus.
At least half the non-merge commits must be attributable, and Opus must account
for at least three quarters of their weight. Truncated histories default to Opus.
Markers are provenance hints, not authenticated claims or authorization signals.

Size rule (owner decision 2026-12-01): a PR with more than ``HUGE_PR_FILES`` in-scope files is
reviewed by Sol whoever wrote it. On huge PRs an Opus shard read about 6 to 20% of its scheduled
files in its time; Sol read about 85%. The count is the review pack's ``scope: review`` files (the
packer leaves lockfiles and generated or vendored code out; a rescope narrows it further). An
explicit reviewer override still wins.
"""

from __future__ import annotations

import re
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import asdict, dataclass
from fractions import Fraction

_TRAILER = re.compile(r"^([A-Za-z][A-Za-z0-9-]*):[ \t]*(\S.*)$")
_IDENTITY = re.compile(r"^([^<>]+)<([^<>\s]+)>$")
_MODELS = {"claude": "claude-opus-5-5", "codex": "gpt-6.1-sol"}
# Preserve the existing attribution coverage/dominance bars; do not tune on evals.
_MIN_COVERAGE = Fraction(1, 2)
_DOMINANT_SHARE = Fraction(3, 4)
HUGE_PR_FILES = 300
"""Above this many in-scope files a review goes to Sol regardless of author."""


@dataclass(frozen=True)
class LiveReviewChoice:
    reviewer: str
    model: str
    effort: str
    author_model: str
    reason: str
    commits_seen: int
    attributed_commits: int
    evidence: tuple[tuple[str, str], ...]
    in_scope_files: int | None = None
    policy: str = "live-opus-medium/v2"

    def record(self) -> dict:
        return asdict(self)


def _named_model(value: str) -> str | None:
    value = value.strip().lower()
    if re.match(r"^claude[-_/ ]opus(?:[-_. /]|$)", value):
        return "opus"
    if re.match(r"^(?:claude-code|claude)/opus(?:[-_. /]|$)", value):
        return "opus"
    if re.match(r"^(?:gpt-|codex(?:[-_/ :]|$))", value):
        return "codex"
    if re.match(r"^claude[-_/ ](?:sonnet|haiku|fable)(?:[-_. /]|$)", value):
        return "other"
    return None


def _commit_models(message: str) -> set[str]:
    # A subject or an earlier paragraph is not an authorship trailer block.
    lines = message.rstrip().splitlines()
    separators = [i for i, line in enumerate(lines) if not line.strip()]
    if not separators or separators[-1] == 0:
        return set()
    fence: str | None = None
    fence_length = 0
    for line in lines[: separators[-1] + 1]:
        marker = re.match(r"^ {0,3}(`{3,}|~{3,})(.*)$", line)
        if marker is None:
            continue
        run, suffix = marker.groups()
        if fence is None:
            fence, fence_length = run[0], len(run)
        elif run[0] == fence and len(run) >= fence_length and not suffix.strip():
            fence = None
    if fence is not None:
        return set()
    trailers = [_TRAILER.fullmatch(line) for line in lines[separators[-1] + 1 :]]
    if not trailers or any(t is None for t in trailers):
        return set()
    found: set[str] = set()
    for trailer in trailers:
        assert trailer is not None
        key, value = trailer.groups()
        key = key.lower()
        if key in {"agent", "agent-model"}:
            if model := _named_model(value):
                found.add(model)
        elif key == "agent-session" and value.lower().startswith("codex:"):
            found.add("codex")
        elif key == "co-authored-by" and (identity := _IDENTITY.fullmatch(value)):
            name, email = identity.groups()
            domain = email.lower().rsplit("@", 1)[-1]
            if domain == "anthropic.com" and re.search(r"\bclaude\b", name, re.I):
                if re.search(r"\bopus\b", name, re.I):
                    found.add("opus")
                elif re.search(r"\b(?:sonnet|haiku|fable)\b", name, re.I):
                    found.add("other")
            elif domain == "openai.com" and re.search(r"\bcodex\b", name, re.I):
                found.add("codex")
    return found


def choose_live_review(
    commits: Sequence[tuple[str, str]],
    *,
    truncated: bool = False,
    reviewer_override: str | None = None,
    in_scope_files: int | None = None,
) -> LiveReviewChoice:
    """Opus-medium unless Opus led (complete, supported evidence) or the PR is huge: then Sol."""
    if reviewer_override is not None and reviewer_override not in _MODELS:
        raise ValueError("live reviewer override must be claude or codex")
    weights: dict[str, Fraction] = defaultdict(Fraction)
    evidence: list[tuple[str, str]] = []
    attributed = 0
    for sha, message in commits:
        models = _commit_models(message)
        if models:
            attributed += 1
            for model in sorted(models):
                weights[model] += Fraction(1, len(models))
                evidence.append((sha, model))
    author = "unknown"
    reason = "insufficient_author_model_evidence"
    if truncated:
        reason = "truncated_history"
    elif commits and attributed and Fraction(attributed, len(commits)) >= _MIN_COVERAGE:
        top = max(weights, key=lambda model: (weights[model], model))
        author = top if weights[top] / attributed >= _DOMINANT_SHARE else "mixed"
        reason = "opus_led" if author == "opus" else "default_opus"
    reviewer = "codex" if author == "opus" else "claude"
    if in_scope_files is not None and in_scope_files > HUGE_PR_FILES:
        reviewer, reason = "codex", "huge_pr"
    if reviewer_override is not None:
        reviewer, reason = reviewer_override, "explicit_reviewer_override"
    return LiveReviewChoice(
        reviewer=reviewer,
        model=_MODELS[reviewer],
        effort="medium",
        author_model=author,
        reason=reason,
        commits_seen=len(commits),
        attributed_commits=attributed,
        evidence=tuple(evidence),
        in_scope_files=in_scope_files,
    )
