"""The canonical repository catalog: what counts as a repository, and one line about each.

Telemetry names repositories from many sources — git remotes, git contexts
the daemon resolved, launch directories, touched paths — and the weaker ones
mint names that are not repositories at all: generic words (``can``,
``help``), plain directories (``worksheets``, ``harness-research``) and
worktree containers (``platform-worktrees``, ``di-worktrees``). A production
evaluation (2026-10-05) found 15.5k of 27.8k ``telemetry_session_repos`` rows
named something no git evidence ever confirmed, and those names, offered to
jev as candidates and used as evaluation labels, collapsed multi-repository
precision to 11–15 %.

So this checked-in catalog is the authority. :data:`CATALOG` lists the real
repositories — the ``abhirupghosh`` organisation's (``gh repo list
abhirupghosh --limit 200``, 2026-10-05; the ~120 migrated ``bayestree-*``
GitLab mirrors, archived repositories and throwaways are omitted) and the
personal / third-party ones team sessions work in with git evidence — each
with its GitHub owner, a one-line description (from the GitHub description
or README) and the *aliases* that fold telemetry's other spellings onto it.
An alias is listed only where it provably names that repository: a former
name GitHub redirects (``pepper``), a worktree container whose checkouts all
carry that remote (``neura-worktrees``), or a staging clone directory.

:func:`canonicalize` maps an ``(owner, name)`` from telemetry to its
:class:`RepoRef`, or ``None`` — not a repository. Besides the exact name and
the aliases it folds the worktree-container conventions
(:data:`WORKTREE_SUFFIX_PATTERN`: ``<repo>-worktrees``, ``<repo>-wt`` and
``<repo>-wt-<topic>``) onto ``<repo>`` when that is in the catalog. The SQL
twins (:func:`canonical_name_sql`, :func:`is_canonical_sql`,
:func:`matches_repo_sql`) evaluate the same mapping in a statement, for the
readers and the attribution job; they are rendered from the catalog as
literals (every spelling is checked against :data:`_SAFE_NAME` at import), so
they take no bind parameters and fit either driver's placeholder style.

Resolution is by name: owners are not consulted (a session's ``repo_owner``
is usually empty, and a fork names the same code). Names and aliases are
therefore unique case-insensitively across the catalog.

**Editing an entry changes what jev is asked**, so it bumps the attribution
question-set version (:data:`neura.telemetry.repo_attribution.QUESTION_SET_VERSION`;
a test pins the version to a fingerprint of this module), and every family is
re-inferred under the new catalog. A repository missing here reads as
"unattributed" in the transcripts UI until it is added.

Pure: no IO.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass

#: GitHub organisation of Neura's own repositories.
NEURA_OWNER = "abhirupghosh"


@dataclass(frozen=True)
class RepoRef:
    """A canonical repository: one entry of :data:`CATALOG`."""

    owner: str
    name: str
    description: str
    #: Other spellings telemetry uses for this repository (lower-cased).
    aliases: tuple[str, ...] = ()
    #: The bare name is an everyday word in this company's transcripts
    #: (``platform``, ``UI``): only an ``owner/name`` mention counts for it.
    generic: bool = False

    @property
    def key(self) -> str:
        """Identity: the lower-cased name (names are unique in the catalog)."""
        return self.name.lower()

    @property
    def full_name(self) -> str:
        return f"{self.owner}/{self.name}"

    def spellings(self) -> tuple[str, ...]:
        """Every lower-cased name telemetry may use for this repository."""
        return (self.key, *self.aliases)


def _s(name: str, description: str, *aliases: str, generic: bool = False) -> RepoRef:
    return RepoRef(NEURA_OWNER, name, description, tuple(aliases), generic)


#: The canonical repositories.
CATALOG: tuple[RepoRef, ...] = (
    # ---- abhirupghosh: the product and the platform around it
    _s(
        "platform",
        "The Neura product backend (Python uv workspace): FastAPI API, workers, CLIs, "
        "integrations runtime, Astro docs website and the Initech marketplace app.",
        # GitHub redirects the former name; old clones and their worktrees keep it.
        "pepper",
        "pepper-worktrees",
        generic=True,
    ),
    _s(
        "neura-frontend",
        "Neura v2 product web app (Next.js 16, React); talks to the platform backend.",
    ),
    _s(
        "neura",
        "Neura: internal agent platform — FastAPI backend, Next.js dashboard, Slack/GitHub/"
        "Linear agents, code-session telemetry (transcripts, digests, jev), agent-workbench MCP.",
        "neura-worktrees",
    ),
    _s(
        "neura-harness",
        "Portable Temporal-first execution harness for Neura Neurons (the axon agent SDK).",
    ),
    _s(
        "document-intelligence",
        "docAI order automation for Acme Labels: LLM field extraction from order emails/"
        "PDFs/spreadsheets, Oracle CPQ mapping and submission, Next.js operator review UI.",
        "di",
        "document-intelligence-staging",
    ),
    _s(
        "neura-website",
        "Neura website: a zero-build library of JavaScript / p5.js artifacts.",
    ),
    _s(
        "UI",
        "Shared design foundations (type, faces, colour, radius, motion) vendored into the "
        "platform and website.",
        generic=True,
    ),
    _s("repobox", "Agent-native persistent development environments from the terminal."),
    _s(
        "agent-skills",
        "Registry of Claude Code / Codex skills, hooks and org-wide agent instructions, with "
        "the sync scripts that install them.",
    ),
    _s("agent-learnings", "Append-only store of engineering learnings from agent sessions."),
    _s(
        "agent-orchestrator",
        "Multi-model agent orchestrator: a Claude lead driving sandboxed Codex workers.",
    ),
    _s(
        "code-telemetry",
        "Per-laptop daemon that tails Claude Code / Codex transcripts and ships them to Neura.",
    ),
    _s(
        "design-system-schema",
        "Design-system schema and build: canonical tokens/components published as a package.",
    ),
    _s(
        "tenant-config",
        "Per-tenant configuration specs (type system, intake bindings, decision procedures).",
    ),
    _s(
        "neura-globex",
        "Globex Shipping South Africa CX agent accuracy programme: failure-mode analysis, SOP "
        "knowledge base, replay gym and SME review packs.",
    ),
    _s("neura-gmail-addon", "Gmail Workspace add-on (Neura SR Preview), Apps Script."),
    _s("neura-glyphs", "Compound-grid SVG compiler and Neura glyph collections."),
    _s(
        "neura-extension-prototype",
        "Prototype of the Neura browser extension (Feed + Chat).",
    ),
    _s("neura-screen", "Live GitHub activity board for the office TV."),
    _s(
        "neura-legacy",
        "Neura's legacy data loader for indexing and database generation.",
        # GitHub redirects the former name; telemetry recorded it before the rename.
        "data-loader",
    ),
    _s("neura-browser-use", "Neura fork of browser-use."),
    _s("neura-freshdesk", "The Neura application as deployed on Freshdesk."),
    _s(
        "neura-salesforce-widget",
        "Salesforce LWC widget for Neura AI-powered case activity.",
    ),
    _s("neura-e2e-sandbox", "Sandbox repository for Neura end-to-end tests."),
    _s("glia", "Breakaway document-intelligence codebase."),
    _s("initech-backend", "Initech integration backend."),
    _s("initech", "Initech frontend app.", generic=True),
    _s("initech_serverless_app", "Initech serverless app for Freshdesk event triggers."),
    _s("initech-tickets", "Initech ticket data tooling."),
    _s("oca-backend", "Order automation backend."),
    _s("oca-frontend", "Order automation frontend."),
    _s("oca-gmail-adapter", "Gmail adapter for Acme Labels order automation."),
    _s(
        "oca_validation_tool_backend",
        "Validates extracted order values against source emails and xlsx attachments.",
    ),
    _s(
        "oca_validation_tool_frontend",
        "Web app comparing order form data with Neura / CPQ data (matches vs mismatches).",
    ),
    _s("cpq-data-tables", "CPQ data tables."),
    _s("kb-consolidation", "Knowledge-base consolidation tooling."),
    _s("qa-metrics-dashboard", "QA metrics dashboard."),
    _s(
        "agent-context-auditor",
        "Browser extension that checks what other agents can see on a webpage.",
    ),
    _s("homebrew-tap", "Homebrew formulas for Neura projects."),
    _s(
        "grab",
        "Local-only browser design-review overlay that hands element feedback to agents.",
        generic=True,
    ),
    _s("t3code", "Fork of T3 Code, a desktop GUI for coding agents."),
    # ---- personal and third-party repositories team sessions work in (git evidence).
    # Repositories named after the agent substrates Neura must not name in its
    # runtime copy (tests/test_neura_interface_copy_guard.py) are left out;
    # their git-verified sessions keep their attribution (jev never replaces
    # git evidence) and read as unattributed in the facets.
    RepoRef(
        "abhirupghosh",
        "leo",
        "Leo: a private Jarvis-like personal agent.",
        generic=True,
    ),
    RepoRef("abhirupghosh", "leo-brain", "Backup of the personal agent's knowledge store."),
    RepoRef("abhirupghosh", "gho-stack", "Personal agent / workflow stack."),
    RepoRef(
        "abhirupghosh",
        "quota",
        "Mac menu bar + CLI for Claude/Codex/Grok usage and account switching.",
        generic=True,
    ),
    RepoRef(
        "abhirupghosh",
        "investment-research-skills",
        "Personal stock and mutual-fund research skills with Python analytics.",
    ),
    RepoRef(
        "abhirupghosh",
        "tweet-factory",
        "Self-updating system that drafts algorithm-optimised tweets from X activity.",
    ),
    RepoRef("abhirupghosh", "abhirupghosh-website", "Personal website."),
    RepoRef(
        "abhirupghosh",
        "leopoldgarcia",
        "A public notebook on attention, agency, and useful work.",
    ),
    RepoRef("xai-org", "grok-build", "xAI's coding-agent harness and TUI."),
    RepoRef("xai-org", "x-algorithm", "The algorithm behind X's For You feed."),
    RepoRef(
        "samleeney",
        "tmux-agent-status",
        "Shows which tmux sessions have Claude/Codex working vs idle.",
    ),
    RepoRef(
        "realiti4",
        "claude-swap",
        "Switches between Claude Code accounts with rate-limit rotation.",
    ),
)

#: ``<repo>-worktrees`` / ``<repo>-worktree`` / ``<repo>-wt`` / ``<repo>-wt-<topic>``:
#: the sibling-directory worktree conventions; the prefix is the repository.
#: Applied to the lower-cased name; the SQL twin uses the same POSIX pattern.
WORKTREE_SUFFIX_PATTERN = r"-(worktrees?|wt)(-.*)?$"
_WORKTREE_SUFFIX_RE = re.compile(r"-(?:worktrees?|wt)(?:-.*)?$")
_SAFE_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")


def _index(catalog: Iterable[RepoRef]) -> dict[str, RepoRef]:
    out: dict[str, RepoRef] = {}
    for ref in catalog:
        for part in (ref.owner, ref.name, *ref.aliases):
            if not _SAFE_NAME.match(part):
                raise ValueError(f"unsafe catalog spelling: {part!r}")
        for spelling in ref.spellings():
            if spelling != spelling.lower():
                raise ValueError(f"alias must be lower-case: {spelling!r}")
            if spelling in out:
                raise ValueError(f"duplicate catalog spelling: {spelling!r}")
            out[spelling] = ref
    return out


#: Lower-cased spelling -> repository.
BY_SPELLING: Mapping[str, RepoRef] = _index(CATALOG)
#: Lower-cased canonical name -> repository.
BY_KEY: Mapping[str, RepoRef] = {ref.key: ref for ref in CATALOG}


def strip_worktree_suffix(name: str) -> str:
    """``name`` (lower-cased) without a worktree-container suffix."""
    return _WORKTREE_SUFFIX_RE.sub("", name.lower(), count=1)


def _split(owner: str | None, name: str | None) -> tuple[str, str]:
    raw = (name or "").strip().strip("/")
    who = (owner or "").strip()
    if "/" in raw:
        prefix, _, raw = raw.rpartition("/")
        who = who or prefix.rsplit("/", 1)[-1]
    return who, raw.removesuffix(".git").strip()


def canonicalize(owner: str | None, name: str | None) -> RepoRef | None:
    """The catalog repository ``owner/name`` names, or ``None`` (not a repository).

    ``name`` may carry the owner (``abhirupghosh/platform``) or be a GitHub
    URL path; the owner is not consulted (see the module docstring).
    """
    _owner, raw = _split(owner, name)
    if not raw:
        return None
    key = raw.lower()
    ref = BY_SPELLING.get(key)
    if ref is None:
        ref = BY_SPELLING.get(strip_worktree_suffix(key))
    return ref


def canonical_name(name: str) -> str:
    """``name`` as its catalog repository's name, or unchanged when it is none."""
    ref = canonicalize(None, name)
    return ref.name if ref is not None else name.strip()


def describe(owner: str | None, name: str) -> str | None:
    """The catalog description of ``owner/name``, or ``None`` when it is not a catalog repo."""
    ref = canonicalize(owner, name)
    return ref.description if ref is not None else None


# ---------------------------------------------------------------- SQL twins


def _literal(value: str) -> str:
    # Every spelling matched _SAFE_NAME at import; quoting is belt and braces.
    return "'" + value.replace("'", "''") + "'"


def _array(values: Iterable[str]) -> str:
    return "ARRAY[" + ",".join(_literal(v) for v in values) + "]::text[]"


_ALL_SPELLINGS = _array(BY_SPELLING)
_STRIPPED = "regexp_replace(lower({col}), '" + WORKTREE_SUFFIX_PATTERN + "', '')"
_WHENS = " ".join(f"WHEN {_literal(s)} THEN {_literal(ref.name)}" for s, ref in BY_SPELLING.items())


def canonical_name_sql(column: str) -> str:
    """SQL twin of :func:`canonicalize` for a name column: the catalog name, or NULL.

    ``column`` is a trusted column reference (never caller input). The exact
    spelling wins; otherwise the suffix-stripped one is looked up (a name and
    its stripped form never resolve to two repositories: a test pins it).
    An inline ``CASE`` rather than a lookup subquery, so a reader can map
    every row without a subplan per row.
    """
    spelling = (
        f"CASE WHEN lower({column}) = ANY({_ALL_SPELLINGS}) THEN lower({column}) "
        f"ELSE {_STRIPPED.format(col=column)} END"
    )
    return f"(CASE {spelling} {_WHENS} END)"


def matches_repo_sql(column: str, ref: RepoRef | None = None) -> str:
    """SQL: ``column`` names ``ref`` (any catalog repository when ``ref`` is ``None``).

    NULL ``column`` → NULL (falsy). Membership tests against constant arrays,
    which Postgres hashes.
    """
    arr = _ALL_SPELLINGS if ref is None else _array(ref.spellings())
    return f"(lower({column}) = ANY({arr}) OR {_STRIPPED.format(col=column)} = ANY({arr}))"


def is_canonical_sql(column: str) -> str:
    """SQL: ``column`` names a catalog repository (``FALSE`` for NULL)."""
    return f"coalesce({matches_repo_sql(column)}, FALSE)"


# ---------------------------------------------------------------- jev candidates


@dataclass(frozen=True)
class CatalogRepo:
    """One catalog repository as jev is asked about it, with its team usage."""

    owner: str
    name: str
    #: Attributed sessions across the team (deterministic sources only).
    sessions: int = 0

    @property
    def label(self) -> str:
        """The candidate label jev sees and answers with: ``owner/name``."""
        return f"{self.owner}/{self.name}" if self.owner else self.name

    @property
    def key(self) -> str:
        return self.name.lower()

    @property
    def description(self) -> str:
        return describe(self.owner or None, self.name) or "A repository seen in team telemetry."

    @classmethod
    def of(cls, ref: RepoRef, sessions: int = 0) -> CatalogRepo:
        return cls(owner=ref.owner, name=ref.name, sessions=sessions)


def build_catalog(rows: Iterable[tuple[str | None, str | None, int]]) -> dict[str, CatalogRepo]:
    """``{key: CatalogRepo}``: every catalog repository, with team usage from ``rows``.

    ``rows`` are ``(owner, name, sessions)`` from telemetry; names that do not
    canonicalize are ignored, aliases count for their repository.
    """
    totals: dict[str, int] = {}
    for owner, name, sessions in rows:
        ref = canonicalize(owner, name)
        if ref is not None:
            totals[ref.key] = totals.get(ref.key, 0) + max(int(sessions or 0), 0)
    return {ref.key: CatalogRepo.of(ref, totals.get(ref.key, 0)) for ref in CATALOG}


__all__ = [
    "BY_KEY",
    "BY_SPELLING",
    "CATALOG",
    "NEURA_OWNER",
    "WORKTREE_SUFFIX_PATTERN",
    "CatalogRepo",
    "RepoRef",
    "build_catalog",
    "canonical_name",
    "canonical_name_sql",
    "canonicalize",
    "describe",
    "is_canonical_sql",
    "matches_repo_sql",
    "strip_worktree_suffix",
]
