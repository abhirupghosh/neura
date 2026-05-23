#!/usr/bin/env python3
"""Phase-1 docs scaffolder — emits paired MD/HTML stubs with valid frontmatter.

This is a one-shot generator used during the documentation overhaul (project 012).
It is committed temporarily; the orchestrator deletes it at the end of Phase 1.

Output guarantees:
- MD frontmatter and HTML frontmatter are byte-equal except for source_paths.
- Both files exist on disk in repo-relative locations.
- Frontmatter validates against neura.docs_cli.DocMetadata.
- .docs-pairs.yaml entries are added (idempotent — re-running is safe).
"""

from __future__ import annotations

import sys
from dataclasses import dataclass, field
from pathlib import Path

import yaml

REPO = Path(__file__).resolve().parents[2]
MANIFEST = REPO / ".docs-pairs.yaml"
TODAY = "2026-05-23"
REVIEW_DUE = "2026-06-23"


@dataclass
class Stub:
    """Single doc stub spec — produces one MD/HTML pair."""

    md_path: str  # e.g. "docs/api/chats.md"
    section: str
    doc_id: str
    title: str
    type: str  # system | module | concept | term | runbook | adr | spec | api-route | schema-table | index
    doc_kind: str  # architecture_overview | encyclopedia_concept | runbook | adr_madr | project_spec | api_reference | ...
    disclosure_group: str
    human_summary: str
    machine_summary: str
    systems: list[str]
    audiences: list[str] = field(default_factory=lambda: ["engineer", "agent"])
    order: int = 999
    expected_sections: list[str] = field(default_factory=list)
    # Override status/owners/etc.
    status: str = "draft"
    owners: list[dict] = field(default_factory=lambda: [{"team": "platform"}])
    related_to: list[str] = field(default_factory=list)
    # Body override — if set, replaces the default TODO body.
    body_override: str | None = None

    @property
    def html_path(self) -> str:
        return self.md_path[:-3] + ".html"


def build_metadata(stub: Stub, *, body_path: str) -> dict:
    """Build the frontmatter dict that goes into BOTH .md and .html."""
    return {
        "doc_id": stub.doc_id,
        "title": stub.title,
        "section": stub.section,
        "type": stub.type,
        "doc_kind": stub.doc_kind,
        "status": stub.status,
        "sync_mode": "manual",
        "owners": stub.owners,
        "created_at": TODAY,
        "last_updated": TODAY,
        "last_reviewed_at": TODAY,
        "review_due_at": REVIEW_DUE,
        "review_cadence": "90d",
        "human_summary": stub.human_summary,
        "machine_summary": stub.machine_summary,
        "source_of_truth": "markdown_frontmatter",
        "generated_from": None,
        "audiences": stub.audiences,
        "systems": stub.systems,
        "related_docs": {
            "implements": [],
            "depends_on": [],
            "governed_by": [],
            "verified_by": [],
            "supersedes": [],
            "superseded_by": [],
            "related_to": stub.related_to,
        },
        "disclosure_group": stub.disclosure_group,
        "source_paths": {
            "md": body_path,
            "html": body_path[:-3] + ".html",
        },
        "metadata_quality": {
            "state": "needs_human_review",
            "inferred_from": [
                "docs-overhaul Phase 1 scaffold",
                "audit findings in project 012 spec",
            ],
            "review_required_fields": [
                "owners",
                "systems",
                "related_docs",
                "human_summary",
                "machine_summary",
            ],
        },
        "changelog": [
            {
                "date": TODAY,
                "author": "docs-overhaul-scaffolder",
                "change_type": "created",
                "summary": "Scaffolded empty stub during Phase 1 of docs overhaul (project 012).",
                "content_changed": False,
                "reviewers": [],
                "related_pr": None,
            }
        ],
    }


def yaml_dump(meta: dict) -> str:
    """Produce the YAML representation used in both md and html. Must be byte-stable."""
    return yaml.safe_dump(meta, sort_keys=False, allow_unicode=False, width=10_000)


def render_md(stub: Stub, meta_md: dict) -> str:
    """Render the .md file content."""
    frontmatter = yaml_dump(meta_md).rstrip()
    if stub.body_override is not None:
        body = stub.body_override
    else:
        body = render_default_body(stub)
    return f"---\n{frontmatter}\n---\n\n{body}\n"


def render_html(stub: Stub, meta_html: dict) -> str:
    """Render the .html file content. The frontmatter sits inside `<!--- ... --->`."""
    frontmatter = yaml_dump(meta_html).rstrip()
    title = stub.title.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    # Compute relative path from html file to docs/_assets/style.css.
    depth = stub.md_path.count("/") - 1  # docs/foo/bar.md -> 1 dir below docs
    rel_assets = "../" * depth + "_assets/style.css"
    return (
        f"<!---\n{frontmatter}\n--->\n"
        '<!DOCTYPE html>\n'
        '<html lang="en">\n'
        "<head>\n"
        '<meta charset="UTF-8">\n'
        '<meta name="viewport" content="width=device-width, initial-scale=1.0">\n'
        f"<title>{title}</title>\n"
        f'<link rel="stylesheet" href="{rel_assets}">\n'
        "</head>\n"
        "<body>\n"
        f"<h1>{title}</h1>\n"
        "<p><em>This page is scaffolded. Body content lands in Phase 2 of the documentation overhaul (project 012).</em></p>\n"
        "</body>\n"
        "</html>\n"
    )


def render_default_body(stub: Stub) -> str:
    """The plain `## TODO` body used when no override is given."""
    # Compute relative HTML link from this .md file back to its pair.
    # Always same dir, same basename, .html extension.
    html_basename = Path(stub.md_path).with_suffix(".html").name
    sections_md = ""
    if stub.expected_sections:
        bullets = "\n".join(f"- {s}" for s in stub.expected_sections)
        sections_md = (
            "\n**Expected sections** (per quadrant template — see references):\n\n"
            f"{bullets}\n"
        )

    # Relative path from this md file to project 012 spec.
    # All stubs live under docs/<section>/.../file.md, project spec at docs/projects/012-documentation-overhaul/spec.md.
    depth = stub.md_path.count("/") - 1  # number of dirs below docs/
    up = "../" * depth
    project_link = f"{up}projects/012-documentation-overhaul/spec.md"

    return (
        f"# {stub.title}\n\n"
        f"> **Companion HTML:** [{html_basename}]({html_basename})\n\n"
        "## TODO\n\n"
        "This doc is scaffolded with valid frontmatter but body content has not been filled. "
        f"It will be authored in Phase 2 of the documentation overhaul (see [project 012]({project_link}))."
        f"{sections_md}"
    )


def write_pair(stub: Stub) -> None:
    """Write both .md and .html for a stub."""
    meta = build_metadata(stub, body_path=stub.md_path)
    md_full = REPO / stub.md_path
    html_full = REPO / stub.html_path

    md_full.parent.mkdir(parents=True, exist_ok=True)
    md_full.write_text(render_md(stub, meta))
    html_full.write_text(render_html(stub, meta))


def upsert_manifest(stubs: list[Stub], extra_pairs: list[dict] | None = None) -> None:
    """Rewrite .docs-pairs.yaml with the canonical section list + every pair."""
    sections = [
        {
            "id": "docs",
            "title": "Documentation Hubs",
            "order": 5,
            "md_root": "docs",
            "html_root": "docs",
            "summary": "Top-level documentation router and Diátaxis landing page.",
        },
        {
            "id": "projects",
            "title": "Projects",
            "order": 10,
            "md_root": "docs/projects",
            "html_root": "docs/projects",
            "summary": "Per-initiative specs and delivery plans.",
        },
        {
            "id": "decisions",
            "title": "Decisions",
            "order": 20,
            "md_root": "docs/decisions",
            "html_root": "docs/decisions",
            "summary": "Architecture decision records (MADR format).",
        },
        {
            "id": "architecture",
            "title": "Architecture",
            "order": 30,
            "md_root": "docs/architecture",
            "html_root": "docs/architecture",
            "summary": "System architecture and explanation docs.",
        },
        {
            "id": "encyclopedia",
            "title": "Encyclopedia",
            "order": 40,
            "md_root": "docs/encyclopedia",
            "html_root": "docs/encyclopedia",
            "summary": "Domain glossary and per-area reference (db, agents, mcp, etc.).",
        },
        {
            "id": "reference",
            "title": "Reference",
            "order": 45,
            "md_root": "docs/reference",
            "html_root": "docs/reference",
            "summary": "Reference docs for flows, MCP, tools, skills, memory, agents, webhooks.",
        },
        {
            "id": "api",
            "title": "API",
            "order": 48,
            "md_root": "docs/api",
            "html_root": "docs/api",
            "summary": "FastAPI router reference.",
        },
        {
            "id": "runbooks",
            "title": "Runbooks",
            "order": 50,
            "md_root": "docs/runbooks",
            "html_root": "docs/runbooks",
            "summary": "Operational procedures (deploy, rollback, secret rotation, etc.).",
        },
        {
            "id": "reviews",
            "title": "Reviews",
            "order": 60,
            "md_root": "docs/pr",
            "html_root": "docs/pr",
            "summary": "Pull request retrospectives and review artifacts.",
        },
        {
            "id": "integrations",
            "title": "Integrations",
            "order": 70,
            "md_root": "docs/integrations",
            "html_root": "docs/integrations",
            "summary": "Drop-in snippets for consumed MCP servers and external integrations.",
        },
        {
            "id": "schema",
            "title": "Schema",
            "order": 80,
            "md_root": "docs/api",
            "html_root": "docs/api",
            "summary": "Generated or source-controlled schema and OpenAPI documents.",
        },
    ]

    pairs = []
    for stub in stubs:
        pairs.append(
            {
                "md_path": stub.md_path,
                "html_path": stub.html_path,
                "section": stub.section,
                "title": stub.title,
                "order": stub.order,
                "summary": stub.human_summary,
            }
        )
    if extra_pairs:
        pairs.extend(extra_pairs)

    # Stable order: by section order, then by md_path.
    section_order = {s["id"]: s["order"] for s in sections}
    pairs.sort(key=lambda p: (section_order.get(p["section"], 999), p["md_path"]))

    data = {"version": 1, "sections": sections, "pairs": pairs}
    MANIFEST.write_text(yaml.safe_dump(data, sort_keys=False, allow_unicode=False, width=10_000))


def main(stubs: list[Stub], extra_pairs: list[dict] | None = None) -> None:
    for stub in stubs:
        write_pair(stub)
        print(f"  wrote {stub.md_path}")
    upsert_manifest(stubs, extra_pairs=extra_pairs)
    print(f"wrote {MANIFEST} with {len(stubs)} pairs"
          + (f" + {len(extra_pairs)} extra" if extra_pairs else ""))


if __name__ == "__main__":
    print("This is a library. Import Stub and main() from a driver script.", file=sys.stderr)
    sys.exit(2)
