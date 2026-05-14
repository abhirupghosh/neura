"""Registry of the long-form docs the MCP server bundles for clients.

The ``fetch_docs`` tool exposes this surface. Clients call ``fetch_docs()``
once (no args) to get the index, then ``fetch_docs(slug)`` per doc to
fetch the body. Field docs are JSON, every other doc is markdown — the
tool returns a ``content_type`` field per response so clients can branch.

Adding a new doc:

1. Drop the markdown / JSON into ``src/neura/design_system/docs/``.
2. Add the file to ``[tool.hatch.build.targets.wheel.force-include]``
   in ``pyproject.toml`` so it ships inside the wheel.
3. Add an entry to :data:`DOC_REGISTRY` below.
4. Add a test in ``tests/design_system/test_mcp_writes.py`` (or wherever
   the ``fetch_docs`` coverage lives).

Why a registry instead of glob-the-directory: it keeps the public slug
namespace stable. ``schema_overview`` is not the same as ``schema_v2``
(the filename) — clients should not depend on filesystem layout.
"""

from __future__ import annotations

from pathlib import Path
from typing import Literal, NamedTuple

# Where the committed docs live inside the wheel. This must match the
# path used by ``mcp_server._DOCS_DIR`` exactly; centralising it here
# keeps the two import sites consistent.
DOCS_DIR = Path(__file__).resolve().parent / "docs"


ContentType = Literal["text/markdown", "application/json"]
"""MIME type of a doc's body. Drives client-side branching."""


class DocEntry(NamedTuple):
    """One row of the doc registry.

    Attributes:
        slug: Stable public identifier; never changes after a doc ships.
        title: Human-readable title shown in the index.
        summary: One-line description used by the index — should answer
            "why would I fetch this?".
        source_path: Path to the file on disk (inside the wheel).
        content_type: MIME type of the body.
    """

    slug: str
    title: str
    summary: str
    source_path: Path
    content_type: ContentType


# Public registry — order is the order ``fetch_docs()`` returns the index.
# Six entries today: 4 markdown reference docs + 1 JSON field docs + 1
# markdown handoff/setup doc.
DOC_REGISTRY: tuple[DocEntry, ...] = (
    DocEntry(
        slug="schema_overview",
        title="Schema v2 reference",
        summary=(
            "Full column-level schema for every table in the design-system "
            "Postgres."
        ),
        source_path=DOCS_DIR / "schema_v2.md",
        content_type="text/markdown",
    ),
    DocEntry(
        slug="agent_db_guide",
        title="Agent navigation guide",
        summary=(
            "Query patterns, materialized views, status workflow, "
            "satellite-table shape."
        ),
        source_path=DOCS_DIR / "agent_guide.md",
        content_type="text/markdown",
    ),
    DocEntry(
        slug="field_docs",
        title="Per-field docs (JSON)",
        summary=(
            "Generated per-table per-field descriptions used by the Docs "
            "lens."
        ),
        source_path=DOCS_DIR / "schema_docs.json",
        content_type="application/json",
    ),
    DocEntry(
        slug="mcp_client_setup",
        title="MCP client setup",
        summary=(
            "How to wire Neura's MCP server into Claude Code / Codex / "
            "Cursor."
        ),
        source_path=DOCS_DIR / "MCP_CLIENT_SETUP.md",
        content_type="text/markdown",
    ),
    DocEntry(
        slug="sequence_proposal",
        title="Action sequences proposal",
        summary=(
            "What sequences are, why we added the schema, what's in scope."
        ),
        source_path=DOCS_DIR / "action_sequences_explainer.md",
        content_type="text/markdown",
    ),
    DocEntry(
        slug="seed_first_sequence",
        title="Seed the first sequence",
        summary=(
            "Verbatim handoff brief for an LLM to draft the first canonical "
            "sequence row."
        ),
        source_path=DOCS_DIR / "seed_first_sequence.md",
        content_type="text/markdown",
    ),
)


# Map slug → entry for O(1) lookup inside ``fetch_docs(slug)``. Built
# once at import time; ``DOC_REGISTRY`` is the source of truth, this
# index is a derived cache.
DOC_BY_SLUG: dict[str, DocEntry] = {entry.slug: entry for entry in DOC_REGISTRY}


__all__ = [
    "DOC_BY_SLUG",
    "DOC_REGISTRY",
    "DOCS_DIR",
    "ContentType",
    "DocEntry",
]
