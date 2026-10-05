"""Which repositories a coding-session family worked in, as jev reads it (pure).

Deterministic attribution (:mod:`neura.telemetry.repo_derivation`, git
contexts, touched paths) names a session's repository from *where* it ran and
*what files* it touched. A session launched in a multi-repo root (``~/code``,
``~``, ``/tmp``) or one whose events carry no cwd has neither — but its
transcript says what was worked on. This module turns a family's evidence and
redacted L1 text into one jev request and its answer into a decision; the
database side is :mod:`neura.telemetry.repo_attribution_derivation`.

**State** (:func:`build_state`, at most :data:`STATE_BUDGET_CHARS`). An
evidence block ordered by strength — launch directories, matched git
checkouts (remote + branch), pull requests / commits / branches with their
repositories, deterministic attributions other family members already have,
the most-touched file paths (home directories shortened to ``~``, shaped
secrets redacted) — then the family digest's title and goal when one exists
and the family holds no ``jev`` answer yet (the digest prompt is handed the
family's repositories, so it would restate that answer), then the
transcript: the same unit selection the digest uses
(:func:`neura.telemetry.session_digest.select_units`: human prompts,
subagent briefs, compaction summaries and each session's final assistant
message first, ends before middles) under :data:`TEXT_BUDGET_CHARS`. A
*blind* state (``blind=True``) carries the transcript only — no paths, cwd,
remotes, PR / commit repositories or digest — for the ``--evaluate`` run that
measures what the text alone is worth.

**Candidates** (:func:`select_candidates`, at most :data:`MAX_CANDIDATES`)
come only from the canonical catalog (:mod:`neura.telemetry.repo_catalog`):
every repository with an evidence hit (a cwd, a git checkout, a PR / commit /
branch, a touched path, an attribution already on a member, a name mentioned
in the text), strongest first, then the owner's most-used repositories to
fill the list, plus the catch-all ``none``. Evidence is canonicalized first
and evidence naming no catalog repository (``workspace``, ``worksheets``) is
dropped from the list — its raw line stays in the state. A name mention
counts only for a catalog name or alias, on word boundaries, never for a
generic word (:attr:`~neura.telemetry.repo_catalog.RepoRef.generic` names
need ``owner/name``). A blind state's candidates come from text mentions and
the owner's history only.

**Questions** (:func:`question_set`, one :class:`~neura.telemetry.jev.QuestionSet`
``repo_attribution.v<N>``): ``primary_repo`` (``choice`` over the candidates
and ``none``) and ``touched::<label>`` per candidate (``boolean``).

**Decision** (:func:`decide`). The primary is the top choice when its
probability is at least :data:`PRIMARY_MIN_P` and it is not ``none``;
secondaries are the candidates whose ``touched`` probability is at least
:data:`SECONDARY_MIN_P`, the primary excluded. Every probability is kept for
audit, so the thresholds can be re-tuned against stored answers after an
evaluation.

Changing any wording, threshold-independent selection rule or the catalog
(:mod:`neura.telemetry.repo_catalog`) bumps :data:`QUESTION_SET_VERSION`
(a test pins it to :func:`question_fingerprint`); every family is then
re-inferred once.
"""

from __future__ import annotations

import json
import re
from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from neura.telemetry import repo_catalog
from neura.telemetry.jev import MAX_STATE_CHARS, QuestionSet
from neura.telemetry.redaction import redact
from neura.telemetry.repo_catalog import CatalogRepo, canonicalize
from neura.telemetry.repo_derivation import NON_REPO_SEGMENTS
from neura.telemetry.rule_fingerprint import fingerprint
from neura.telemetry.session_digest import SPEAKER_LABELS, DigestUnit, select_units

QUESTION_SET_NAME = "repo_attribution"
#: Bump with any change :func:`question_fingerprint` sees.
QUESTION_SET_VERSION = 3
QUESTION_SET_KEY = f"{QUESTION_SET_NAME}.v{QUESTION_SET_VERSION}"

PRIMARY_QUESTION = "primary_repo"
TOUCHED_PREFIX = "touched::"
NONE_LABEL = "none"
NONE_DESCRIPTION = (
    "No repository work in any listed repository: general Q&A, operations, research, "
    "writing, or work in a repository that is not listed."
)
PRIMARY_INSTRUCTIONS = (
    "The state describes one coding-agent session family (a session a person started plus "
    "the subagents it spawned): evidence from telemetry, then its redacted transcript. Which "
    "repository was the family primarily working in — reading, editing, running, reviewing or "
    "designing its code? Choose none when no listed repository was the subject of the work."
)
TOUCHED_INSTRUCTIONS = (
    "The state describes one coding-agent session family: evidence from telemetry, then its "
    "redacted transcript. Did the family read, edit, run, review or substantively design code "
    "in the repository {label} ({description})? Merely naming it in passing does not count."
)

#: Decision thresholds (tunable after ``--evaluate``; the stored answers keep
#: every probability, so a re-threshold needs no new calls — ``--rescore``
#: sweeps them over a saved evaluation). v2 raises both over v1's 0.6 / 0.75:
#: the families jev fills are the ones with no path or git evidence, which the
#: v1 evaluation's *blind* mode models (74 % precision when decided at 0.6),
#: and a wrong secondary is worse than a missing one. Both set to 0.95 from the
#: v3 prod sweep (2026-10-05, 200 git-attributed families): with evidence,
#: primary precision 98.3 % and multi-repo 97.8 %; text-only (blind) 89.0 % and
#: 73.6 % — the highest precision the sweep measured on either mode.
PRIMARY_MIN_P = 0.95
SECONDARY_MIN_P = 0.95
#: Thresholds ``--evaluate`` / ``--rescore`` report precision and recall at.
SWEEP_THRESHOLDS = (0.6, 0.7, 0.8, 0.9, 0.95)

#: Candidates asked about, ``none`` excluded.
MAX_CANDIDATES = 15
#: The owner's most-used repositories considered to fill the list.
OWNER_TOP_REPOS = 6
#: Characters of transcript in the state, and of the whole state (well under
#: :data:`~neura.telemetry.jev.MAX_STATE_CHARS`: jev reads ~7k tokens a family).
TEXT_BUDGET_CHARS = 20_000
STATE_BUDGET_CHARS = 26_000
#: Evidence lines per kind.
MAX_EVIDENCE_PATHS = 30
MAX_EVIDENCE_REFS = 12
MAX_EVIDENCE_CWDS = 6
#: Evidence weights: how strongly a hit puts a repository on the list (and
#: orders it). Observations of the repo itself outrank what was touched,
#: which outranks a name in the text.
WEIGHT_GIT_CWD = 100
WEIGHT_CWD = 90
WEIGHT_ATTRIBUTED = 80
WEIGHT_PR = 60
WEIGHT_COMMIT = 50
WEIGHT_BRANCH = 30
WEIGHT_PATH_MAX = 40
WEIGHT_MENTION_MAX = 15
WEIGHT_OWNER_HISTORY = 1

_HOME_RE = re.compile(r"^(?:/Users|/home)/[^/]+(?=/|$)")


# ---------------------------------------------------------------- evidence


@dataclass(frozen=True)
class RepoRef:
    """A repository named by a piece of evidence; ``owner`` may be empty."""

    owner: str
    name: str

    @classmethod
    def parse(cls, value: str | None, owner: str | None = None) -> RepoRef | None:
        """``owner/name`` (or a bare ``name`` with an optional owner) as a ref."""
        raw = (value or "").strip().strip("/")
        if not raw:
            return None
        if "/" in raw:
            who, _, name = raw.rpartition("/")
            who = who.rsplit("/", 1)[-1]
        else:
            who, name = (owner or ""), raw
        name = name.removesuffix(".git").strip()
        if not name or name.startswith(".") or (not who and name in NON_REPO_SEGMENTS):
            return None
        return cls(who.strip(), name)

    @property
    def canonical(self) -> repo_catalog.RepoRef | None:
        """The catalog repository this names, or ``None`` (not a repository)."""
        return canonicalize(self.owner, self.name)

    @property
    def key(self) -> str:
        """The catalog key, or the lower-cased name when the ref is not canonical."""
        ref = self.canonical
        return ref.key if ref is not None else self.name.lower()

    @property
    def label(self) -> str:
        return f"{self.owner}/{self.name}" if self.owner else self.name


@dataclass(frozen=True)
class GitRootHit:
    root: str
    repo: RepoRef | None
    branch: str | None
    via_cwd: bool
    touched: int = 0


@dataclass(frozen=True)
class PathHit:
    path: str
    repo: RepoRef | None
    action: str
    count: int


@dataclass
class FamilyEvidence:
    """Everything one family's state is built from (already read; no IO here)."""

    root_id: str
    user_id: str
    tool: str
    session_count: int = 1
    cwds: list[str] = field(default_factory=list)
    cwd_repos: list[RepoRef] = field(default_factory=list)
    git_roots: list[GitRootHit] = field(default_factory=list)
    prs: list[tuple[RepoRef, int]] = field(default_factory=list)
    commits: list[tuple[RepoRef | None, str, str | None]] = field(default_factory=list)
    branches: list[tuple[str, RepoRef | None]] = field(default_factory=list)
    #: Deterministic attributions family members already carry: ``(ref, source)``.
    attributed: list[tuple[RepoRef, str]] = field(default_factory=list)
    paths: list[PathHit] = field(default_factory=list)
    digest_title: str | None = None
    digest_goal: str | None = None
    units: list[DigestUnit] = field(default_factory=list)
    unloaded: int = 0
    source_watermark: datetime | None = None
    source_units: int = 0
    read_at: datetime | None = None


def shorten_path(path: str) -> str:
    """``/home/<user>/x`` → ``~/x``, shaped secrets redacted; for the state only."""
    return redact(_HOME_RE.sub("~", path.strip()), structural=True).text


# ---------------------------------------------------------------- candidates


@dataclass
class Candidate:
    """One repository jev is asked about, and why it is on the list."""

    repo: CatalogRepo
    score: float = 0.0
    reasons: list[str] = field(default_factory=list)

    @property
    def label(self) -> str:
        return self.repo.label

    @property
    def key(self) -> str:
        return self.repo.key

    def as_dict(self) -> dict[str, Any]:
        return {
            "label": self.label,
            "repo_owner": self.repo.owner,
            "repo_name": self.repo.name,
            "score": round(self.score, 2),
            "evidence": self.reasons,
        }


def _mention_pattern(name: str) -> re.Pattern[str]:
    return re.compile(rf"(?<![\w.-]){re.escape(name)}(?![\w-])", re.IGNORECASE)


#: Shortest bare name or alias that counts as a mention (``di`` does not).
MIN_MENTION_CHARS = 3


def _mention_spellings(ref: repo_catalog.RepoRef, *, strict: bool) -> set[str]:
    """What counts as naming ``ref``: ``owner/name`` always; the bare name and the
    aliases unless generic or too short (``strict=False`` counts those too)."""
    spellings = {ref.full_name}
    for spelling in (ref.name, *ref.aliases):
        if strict and (len(spelling) < MIN_MENTION_CHARS or (ref.generic and spelling == ref.key)):
            continue
        spellings.add(spelling)
    return spellings


def text_mentions(text: str, catalog: Mapping[str, CatalogRepo]) -> Counter[str]:
    """``{catalog key: mentions}`` of catalog repositories named in ``text``.

    Only catalog names and aliases count, matched on word boundaries
    (``platform`` inside ``neura`` is not a mention). A generic bare
    name (``UI``, ``platform``) or an alias shorter than
    :data:`MIN_MENTION_CHARS` counts only as ``owner/name``.
    """
    hits: Counter[str] = Counter()
    if not text:
        return hits
    for key in catalog:
        ref = repo_catalog.BY_KEY.get(key)
        if ref is None:
            continue
        n = sum(
            len(_mention_pattern(spelling).findall(text))
            for spelling in _mention_spellings(ref, strict=True)
        )
        if n:
            hits[key] = n
    return hits


def names_a_repo(text: str | None) -> bool:
    """Whether ``text`` names any catalog repository, generic names and aliases included.

    The evaluation drops digest text that does: the digest was written from
    the family's deterministic repositories, so it would hand jev the label.
    """
    if not text:
        return False
    return any(
        _mention_pattern(spelling).search(text)
        for ref in repo_catalog.CATALOG
        for spelling in _mention_spellings(ref, strict=False)
    )


class _Board:
    """Accumulates scored candidates keyed by canonical name."""

    def __init__(self, catalog: Mapping[str, CatalogRepo]) -> None:
        self.catalog = catalog
        self.items: dict[str, Candidate] = {}

    def add(self, ref: RepoRef | None, weight: float, reason: str) -> None:
        canonical = ref.canonical if ref is not None else None
        if canonical is None:
            # Not a catalog repository (``workspace``, a scratch directory):
            # never a candidate. Its evidence line stays in the state.
            return
        key = canonical.key
        cand = self.items.get(key)
        if cand is None:
            repo = self.catalog.get(key) or CatalogRepo.of(canonical)
            cand = self.items[key] = Candidate(repo)
        cand.score += weight
        if reason not in cand.reasons and len(cand.reasons) < 6:
            cand.reasons.append(reason)


def select_candidates(
    evidence: FamilyEvidence,
    catalog: Mapping[str, CatalogRepo],
    owner_top: Sequence[str],
    *,
    text: str = "",
    blind: bool = False,
    limit: int = MAX_CANDIDATES,
) -> list[Candidate]:
    """The candidates to ask about, strongest evidence first (``none`` not included).

    ``owner_top`` is the owner's most-used catalog keys, most used first.
    ``text`` is the transcript text that will be in the state (mentions are
    counted there, so the model sees what put a repository on the list).
    """
    board = _Board(catalog)
    if not blind:
        for ref in evidence.cwd_repos:
            board.add(ref, WEIGHT_CWD, "launch directory")
        for hit in evidence.git_roots:
            if hit.via_cwd:
                board.add(hit.repo, WEIGHT_GIT_CWD, "git checkout of the launch directory")
            elif hit.touched:
                board.add(
                    hit.repo,
                    min(WEIGHT_PATH_MAX, 5 + hit.touched),
                    f"git checkout of {hit.touched} touched file(s)",
                )
        for ref, source in evidence.attributed:
            board.add(ref, WEIGHT_ATTRIBUTED, f"family member attributed ({source})")
        for ref, number in evidence.prs:
            board.add(ref, WEIGHT_PR, f"pull request #{number}")
        for ref, sha, _branch in evidence.commits:
            board.add(ref, WEIGHT_COMMIT, f"commit {sha[:7]}")
        for branch, ref in evidence.branches:
            board.add(ref, WEIGHT_BRANCH, f"branch {branch}")
        per_repo: Counter[str] = Counter()
        refs: dict[str, RepoRef] = {}
        for hit in evidence.paths:
            if hit.repo is not None:
                per_repo[hit.repo.key] += hit.count
                refs.setdefault(hit.repo.key, hit.repo)
        for key, count in per_repo.items():
            board.add(refs[key], min(WEIGHT_PATH_MAX, 2 + count), f"{count} file touch(es)")
    for key, n in text_mentions(text, catalog).most_common():
        repo = catalog[key]
        board.add(
            RepoRef(repo.owner, repo.name),
            min(WEIGHT_MENTION_MAX, 3 + n),
            f"named {n}x in the text",
        )
    ranked = sorted(board.items.values(), key=lambda c: (-c.score, c.key))[:limit]
    taken = {c.key for c in ranked}
    for i, key in enumerate(owner_top):
        if len(ranked) >= limit:
            break
        repo = catalog.get(key)
        if repo is None or key in taken:
            continue
        taken.add(key)
        ranked.append(
            Candidate(repo, WEIGHT_OWNER_HISTORY / (i + 1), ["one of the owner's usual repos"])
        )
    return [c for c in ranked if c.label.lower() != NONE_LABEL]


# ---------------------------------------------------------------- state


def _when(at: datetime | None) -> str:
    return at.strftime("%Y-%m-%d %H:%M") if at is not None else "?"


def _join(items: Iterable[str], limit: int) -> str:
    items = list(items)
    extra = len(items) - limit
    shown = "; ".join(items[:limit])
    return f"{shown}; … {extra} more" if extra > 0 else shown


def evidence_lines(evidence: FamilyEvidence) -> list[str]:
    """The evidence block (strongest first); empty kinds are left out."""
    lines: list[str] = []
    if evidence.cwds:
        shown = []
        for cwd in evidence.cwds:
            path = shorten_path(cwd)
            shown.append(path)
        lines.append(f"- Launch directories: {_join(shown, MAX_EVIDENCE_CWDS)}")
    roots = []
    for hit in evidence.git_roots:
        name = hit.repo.label if hit.repo else "a checkout with no GitHub remote"
        branch = f" (branch {redact(hit.branch, structural=True).text})" if hit.branch else ""
        via = "the launch directory" if hit.via_cwd else f"{hit.touched} touched file(s)"
        roots.append(f"{shorten_path(hit.root)} → {name}{branch}, matched by {via}")
    if roots:
        lines.append(f"- Git checkouts: {_join(roots, MAX_EVIDENCE_REFS)}")
    if evidence.attributed:
        seen = [f"{ref.label} ({source})" for ref, source in evidence.attributed]
        lines.append(f"- Already attributed by telemetry (this family): {_join(seen, 8)}")
    if evidence.prs:
        refs = [f"{ref.label}#{n}" for ref, n in evidence.prs]
        lines.append(f"- Pull requests: {_join(refs, MAX_EVIDENCE_REFS)}")
    if evidence.commits:
        refs = [
            f"{sha[:12]}" + (f" in {ref.label}" if ref else "")
            for ref, sha, _branch in evidence.commits
        ]
        lines.append(f"- Commits: {_join(refs, MAX_EVIDENCE_REFS)}")
    if evidence.branches:
        refs = [
            redact(b, structural=True).text + (f" ({ref.label})" if ref else "")
            for b, ref in evidence.branches
        ]
        lines.append(f"- Branches: {_join(refs, MAX_EVIDENCE_REFS)}")
    if evidence.paths:
        refs = [
            f"{hit.action} {shorten_path(hit.path)}" + (f" ×{hit.count}" if hit.count > 1 else "")
            for hit in evidence.paths
        ]
        lines.append(f"- Files touched (most first): {_join(refs, MAX_EVIDENCE_PATHS)}")
    return lines


@dataclass(frozen=True)
class State:
    text: str
    #: The transcript part, where candidate mentions are counted.
    transcript: str
    units_kept: int
    units_omitted: int


def _transcript(evidence: FamilyEvidence, budget: int) -> tuple[list[str], int, int]:
    selection = select_units(evidence.units, budget)
    body: list[str] = []
    previous = -1
    for n, (i, unit, text) in enumerate(selection.units, start=1):
        if i - previous > 1:
            gap = i - previous - 1
            body.append(f"[… {gap} message{'s' if gap != 1 else ''} omitted …]")
        previous = i
        who = SPEAKER_LABELS.get(unit.speaker, unit.speaker)
        where = "" if unit.is_root else " (subagent)"
        body.append(f"[{n}] {_when(unit.occurred_at)} {who}{where}: {text}")
    tail = len(evidence.units) - previous - 1
    if tail > 0:
        body.append(f"[… {tail} message{'s' if tail != 1 else ''} omitted …]")
    return body, len(selection.units), selection.omitted + evidence.unloaded


def build_state(
    evidence: FamilyEvidence,
    *,
    blind: bool = False,
    text_budget: int = TEXT_BUDGET_CHARS,
    budget: int = STATE_BUDGET_CHARS,
) -> State:
    """The state jev reads for this family; ``blind`` keeps the transcript only."""
    subagents = max(0, evidence.session_count - 1)
    head = [
        f"Coding-agent session family: tool {evidence.tool}, {evidence.session_count} "
        f"session(s) ({subagents} subagent/spawned)."
    ]
    if not blind:
        lines = evidence_lines(evidence)
        head += ["", "Evidence from telemetry (strongest first; ~ is the user's home):"]
        head += lines or ["- (no path, git or pull-request evidence recorded)"]
        if evidence.digest_title or evidence.digest_goal:
            head += ["", "Summary of the family (written earlier from its transcript):"]
            if evidence.digest_title:
                head.append(f"- Title: {evidence.digest_title}")
            if evidence.digest_goal:
                head.append(f"- Goal: {evidence.digest_goal}")
    head_text = "\n".join(head)
    room = max(2_000, min(text_budget, budget - len(head_text) - 200))
    body, kept, omitted = _transcript(evidence, room)
    transcript = "\n".join(body)
    text = "\n".join(
        [
            head_text,
            "",
            "Transcript (redacted natural language only; tool output removed):",
            transcript or "(no text)",
        ]
    )
    if len(text) > MAX_STATE_CHARS:  # defensive: the budgets above keep it far below
        text = text[:MAX_STATE_CHARS]
    return State(text, transcript, kept, omitted)


# ---------------------------------------------------------------- questions


def touched_question(label: str) -> str:
    return f"{TOUCHED_PREFIX}{label}"


def question_set(candidates: Sequence[Candidate]) -> QuestionSet:
    """The one request asked for a family: a ``choice`` plus a ``boolean`` per candidate."""
    criteria = {c.label: c.repo.description for c in candidates}
    criteria[NONE_LABEL] = NONE_DESCRIPTION
    questions: dict[str, dict[str, Any]] = {
        PRIMARY_QUESTION: {
            "type": "choice",
            "instructions": PRIMARY_INSTRUCTIONS,
            "criteria": criteria,
        }
    }
    for c in candidates:
        questions[touched_question(c.label)] = {
            "type": "boolean",
            "instructions": TOUCHED_INSTRUCTIONS.format(
                label=c.label, description=c.repo.description.rstrip(".")
            ),
        }
    return QuestionSet(QUESTION_SET_NAME, QUESTION_SET_VERSION, questions)


def estimate_tokens(state: str, qs: QuestionSet) -> int:
    """A deliberately high input-token estimate (≈3.5 characters per token)."""
    chars = len(state) + len(json.dumps(dict(qs.questions), ensure_ascii=False))
    return int(chars / 3.5) + 1


# ---------------------------------------------------------------- decision


def _prob(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    p = float(value)
    return p if 0.0 <= p <= 1.0 else None


@dataclass
class Decision:
    """The decision for one family, with everything it was made from."""

    #: Top choice (``none`` included) and its probability.
    top_label: str | None
    top_probability: float | None
    primary: CatalogRepo | None
    primary_probability: float | None
    secondaries: list[tuple[CatalogRepo, float]]
    #: ``label -> probability`` of the choice, and of each ``touched`` boolean.
    choice_probabilities: dict[str, float]
    touched_probabilities: dict[str, float]
    #: jev's own ``choice`` (breaks probability ties).
    chosen: str | None = None

    def ranked_labels(self) -> list[str]:
        """Choice labels, most probable first (ties: jev's choice, then the label)."""
        return sorted(
            self.choice_probabilities,
            key=lambda label: (-self.choice_probabilities[label], label != self.chosen, label),
        )

    def repos(self) -> list[CatalogRepo]:
        """Primary first, then secondaries."""
        out = [self.primary] if self.primary is not None else []
        return out + [repo for repo, _ in self.secondaries]

    #: Thresholds the decision was taken at.
    primary_min_p: float = PRIMARY_MIN_P
    secondary_min_p: float = SECONDARY_MIN_P

    def as_record(self) -> dict[str, Any]:
        return {
            "top_label": self.top_label,
            "top_probability": self.top_probability,
            "primary_min_p": self.primary_min_p,
            "secondary_min_p": self.secondary_min_p,
        }


def decide(
    answers: Mapping[str, Any],
    candidates: Sequence[Candidate],
    *,
    primary_min_p: float = PRIMARY_MIN_P,
    secondary_min_p: float = SECONDARY_MIN_P,
) -> Decision:
    """Apply the decision rule to jev's ``answers`` for ``candidates``.

    Labels jev returns that were not asked are ignored, as are probabilities
    that are not numbers in [0, 1]. When probabilities tie, jev's own
    ``choice`` wins, then the label order.
    """
    by_label = {c.label: c for c in candidates}
    primary_answer = answers.get(PRIMARY_QUESTION) or {}
    choice_probs: dict[str, float] = {}
    raw = primary_answer.get("probabilities") if isinstance(primary_answer, Mapping) else None
    if isinstance(raw, Mapping):
        for label, value in raw.items():
            p = _prob(value)
            if p is not None and (label in by_label or label == NONE_LABEL):
                choice_probs[str(label)] = p
    chosen = primary_answer.get("choice") if isinstance(primary_answer, Mapping) else None
    chosen = chosen if isinstance(chosen, str) else None
    top_label: str | None = None
    if choice_probs:
        top_label = min(
            choice_probs,
            key=lambda label: (-choice_probs[label], label != chosen, label),
        )
    elif chosen is not None and (chosen in by_label or chosen == NONE_LABEL):
        top_label = chosen
    top_p = choice_probs.get(top_label) if top_label is not None else None
    primary: CatalogRepo | None = None
    if (
        top_label is not None
        and top_label != NONE_LABEL
        and top_p is not None
        and top_p >= primary_min_p
    ):
        primary = by_label[top_label].repo
    touched: dict[str, float] = {}
    for c in candidates:
        answer = answers.get(touched_question(c.label)) or {}
        p = _prob(answer.get("probability")) if isinstance(answer, Mapping) else None
        if p is not None:
            touched[c.label] = p
    secondaries = [
        (by_label[label].repo, p)
        for label, p in sorted(touched.items(), key=lambda kv: (-kv[1], kv[0]))
        if p >= secondary_min_p and (primary is None or by_label[label].key != primary.key)
    ]
    return Decision(
        top_label=top_label,
        top_probability=top_p,
        primary=primary,
        primary_probability=top_p if primary is not None else None,
        secondaries=secondaries,
        choice_probabilities=choice_probs,
        touched_probabilities=touched,
        chosen=chosen,
        primary_min_p=primary_min_p,
        secondary_min_p=secondary_min_p,
    )


def question_fingerprint() -> str:
    """Hash of everything that decides what jev is asked (pinned to the version by tests)."""
    return fingerprint(
        repo_catalog,
        PRIMARY_INSTRUCTIONS,
        TOUCHED_INSTRUCTIONS,
        NONE_LABEL,
        NONE_DESCRIPTION,
        MAX_CANDIDATES,
        OWNER_TOP_REPOS,
        TEXT_BUDGET_CHARS,
        STATE_BUDGET_CHARS,
        question_set,
        build_state,
        evidence_lines,
        select_candidates,
        text_mentions,
        _mention_spellings,
        MIN_MENTION_CHARS,
        RepoRef,
    )


__all__ = [
    "MAX_CANDIDATES",
    "NONE_LABEL",
    "PRIMARY_MIN_P",
    "PRIMARY_QUESTION",
    "SWEEP_THRESHOLDS",
    "QUESTION_SET_KEY",
    "QUESTION_SET_NAME",
    "QUESTION_SET_VERSION",
    "SECONDARY_MIN_P",
    "Candidate",
    "Decision",
    "FamilyEvidence",
    "GitRootHit",
    "PathHit",
    "RepoRef",
    "State",
    "build_state",
    "decide",
    "estimate_tokens",
    "evidence_lines",
    "names_a_repo",
    "question_fingerprint",
    "question_set",
    "select_candidates",
    "shorten_path",
    "text_mentions",
]
