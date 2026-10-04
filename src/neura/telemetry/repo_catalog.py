"""The repositories jev may attribute a session to, and one line about each.

The jev repository attribution (:mod:`neura.telemetry.repo_attribution`) asks
the model to choose among *candidates*. A candidate is a repository the
telemetry has already seen with deterministic evidence — the catalog is read
from ``telemetry_session_repos`` at run time, never invented here — plus the
description below when the repository is one of Neura's own. A model told
only ``platform`` and ``neura`` cannot tell them apart; told what each
holds, it can match the transcript's subject to the right one.

Descriptions are taken from each repository's GitHub description or the first
lines of its README (``gh repo list abhirupghosh``, 2026-10-04) and kept to one
line. **Editing a description or an alias changes what jev is asked**, so it
bumps the attribution question-set version
(:data:`neura.telemetry.repo_attribution.QUESTION_SET_VERSION`; a test pins the
version to a fingerprint of this module) and every family is re-inferred under
the new wording.

Aliases fold a repository's former names into its current one: GitHub
redirects ``abhirupghosh/pepper`` to ``abhirupghosh/platform`` and older clones
still carry the old name, so both names in the candidate list would ask the
model to split one repository's sessions between two labels.

Pure: no IO.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass

#: GitHub owner of the descriptions below.
NEURA_OWNER = "abhirupghosh"

#: Lower-cased repository name -> one-line description (abhirupghosh repos).
DESCRIPTIONS: Mapping[str, str] = {
    "platform": (
        "The Neura product backend (Python uv workspace): FastAPI API, workers, CLIs, "
        "integrations runtime, Astro docs website and the Initech marketplace app."
    ),
    "neura-frontend": (
        "Neura v2 product web app (Next.js 16, React); talks to the platform backend."
    ),
    "neura": (
        "Neura: internal agent platform — FastAPI backend, Next.js dashboard, Slack/GitHub/"
        "Linear agents, code-session telemetry (transcripts, digests, jev), agent-workbench MCP."
    ),
    "neura-harness": (
        "Portable Temporal-first execution harness for Neura Neurons (the axon agent SDK)."
    ),
    "document-intelligence": (
        "docAI order automation for Acme Labels: LLM field extraction from order emails/"
        "PDFs/spreadsheets, Oracle CPQ mapping and submission, Next.js operator review UI."
    ),
    "neura-website": "Neura website: a zero-build library of JavaScript / p5.js artifacts.",
    "ui": (
        "Shared design foundations (type, faces, colour, radius, motion) vendored into the "
        "platform and website."
    ),
    "repobox": "Agent-native persistent development environments from the terminal.",
    "agent-skills": (
        "Registry of Claude Code / Codex skills, hooks and org-wide agent instructions, with "
        "the sync scripts that install them."
    ),
    "agent-learnings": "Append-only store of engineering learnings from agent sessions.",
    "agent-orchestrator": (
        "Multi-model agent orchestrator: a Claude lead driving sandboxed Codex workers."
    ),
    "code-telemetry": (
        "Per-laptop daemon that tails Claude Code / Codex transcripts and ships them to Neura."
    ),
    "design-system-schema": (
        "Design-system schema and build: canonical tokens/components published as a package."
    ),
    "tenant-config": (
        "Per-tenant configuration specs (type system, intake bindings, decision procedures)."
    ),
    "neura-globex": (
        "Globex Shipping South Africa CX agent accuracy programme: failure-mode analysis, SOP "
        "knowledge base, replay gym and SME review packs."
    ),
    "neura-gmail-addon": "Gmail Workspace add-on (Neura SR Preview), Apps Script.",
    "neura-glyphs": "Compound-grid SVG compiler and Neura glyph collections.",
    "neura-extension-prototype": "Prototype of the Neura browser extension (Feed + Chat).",
    "neura-screen": "Live GitHub activity board for the office TV.",
    "initech-backend": "Initech integration backend.",
    "oca-gmail-adapter": "Gmail adapter for Acme Labels order automation.",
    "oca_validation_tool_backend": (
        "Validates extracted order values against source emails and xlsx attachments."
    ),
    "grab": "Local-only browser design-review overlay that hands element feedback to agents.",
    "t3code": "Fork of T3 Code, a desktop GUI for coding agents.",
}

#: Former name -> current name (both lower-cased).
ALIASES: Mapping[str, str] = {
    "pepper": "platform",
}

#: Repository names that are too generic to count as "mentioned" when they
#: appear as a bare word in a transcript (``ui``, ``grab``); an ``owner/name``
#: mention still counts.
GENERIC_NAMES = frozenset({"ui", "grab", "log", "api", "app", "web", "docs", "code", "test"})


def canonical_name(name: str) -> str:
    """``name`` with a former name replaced by the current one (case kept otherwise)."""
    target = ALIASES.get(name.strip().lower())
    return target if target is not None else name.strip()


def describe(owner: str | None, name: str) -> str | None:
    """The checked-in description of ``owner/name``, or ``None`` for a repo we do not own."""
    if owner and owner.lower() != NEURA_OWNER.lower():
        return None
    return DESCRIPTIONS.get(canonical_name(name).lower())


@dataclass(frozen=True)
class CatalogRepo:
    """One repository identity the telemetry knows, as jev will be asked about it."""

    #: ``''`` when no owner was ever observed for the name.
    owner: str
    name: str
    #: Attributed sessions across the team (deterministic sources only).
    sessions: int = 0

    @property
    def label(self) -> str:
        """The candidate label jev sees and answers with: ``owner/name`` or ``name``."""
        return f"{self.owner}/{self.name}" if self.owner else self.name

    @property
    def key(self) -> str:
        """Identity for de-duplication: the lower-cased canonical name."""
        return self.name.lower()

    @property
    def description(self) -> str:
        return describe(self.owner or None, self.name) or "A repository seen in team telemetry."


def build_catalog(rows: Iterable[tuple[str | None, str | None, int]]) -> dict[str, CatalogRepo]:
    """``{key: CatalogRepo}`` from ``(owner, name, sessions)`` telemetry rows.

    Names fold through :data:`ALIASES` and case; per name the owner is the
    one non-empty owner observed with the most sessions (Neura's own repos
    default to ``abhirupghosh`` when telemetry only ever saw the bare name).
    The name's casing is the most-used one. Dot-prefixed and blank names
    (tool directories older ingest stored) are skipped.
    """
    owners: dict[str, dict[str, int]] = {}
    spellings: dict[str, dict[str, int]] = {}
    totals: dict[str, int] = {}
    for owner, name, sessions in rows:
        raw = (name or "").strip()
        if not raw or raw.startswith("."):
            continue
        canon = canonical_name(raw)
        key = canon.lower()
        n = max(int(sessions or 0), 0)
        totals[key] = totals.get(key, 0) + n
        spelled = canon if raw.lower() != canon.lower() else raw
        spellings.setdefault(key, {})
        spellings[key][spelled] = spellings[key].get(spelled, 0) + n
        who = (owner or "").strip()
        if who:
            owners.setdefault(key, {})
            owners[key][who] = owners[key].get(who, 0) + n
    out: dict[str, CatalogRepo] = {}
    for key, total in totals.items():
        name = max(spellings[key].items(), key=lambda kv: (kv[1], kv[0]))[0]
        seen = owners.get(key) or {}
        if seen:
            owner = max(seen.items(), key=lambda kv: (kv[1], kv[0]))[0]
        elif key in DESCRIPTIONS:
            owner = NEURA_OWNER
        else:
            owner = ""
        out[key] = CatalogRepo(owner=owner, name=name, sessions=total)
    return out


__all__ = [
    "ALIASES",
    "DESCRIPTIONS",
    "GENERIC_NAMES",
    "NEURA_OWNER",
    "CatalogRepo",
    "build_catalog",
    "canonical_name",
    "describe",
]
