#!/usr/bin/env python3
"""Phase 1.3 fixup — update source_paths on migrated files + create missing HTML pairs."""

from __future__ import annotations

import re
import sys
from pathlib import Path

import yaml

REPO = Path(__file__).resolve().parents[2]
TODAY = "2026-05-23"

# Migrations that need source_paths update + changelog entry.
# Format: (md_path, html_path, new_doc_id_or_None, prepend_changelog_summary)
MIGRATED = [
    # Architecture moves
    ("docs/architecture/connector-readiness.md", "docs/architecture/connector-readiness.html",
     "architecture.connector-readiness",
     "Migrated to docs/architecture/ during Phase 1 of the documentation overhaul (project 012)."),
    ("docs/architecture/org-brain.md", "docs/architecture/org-brain.html",
     "architecture.org-brain",
     "Migrated to docs/architecture/ during Phase 1 of the documentation overhaul (project 012)."),
    ("docs/architecture/postgres-cutover.md", "docs/architecture/postgres-cutover.html",
     "architecture.postgres-cutover",
     "Migrated to docs/architecture/ during Phase 1 of the documentation overhaul (project 012)."),
    ("docs/architecture/tenant-context-propagation.md", "docs/architecture/tenant-context-propagation.html",
     "architecture.tenant-context-propagation",
     "Migrated to docs/architecture/ during Phase 1 of the documentation overhaul (project 012)."),
    # Runbook moves (with frontmatter present)
    ("docs/runbooks/agent-e2e-testing.md", "docs/runbooks/agent-e2e-testing.html",
     "runbooks.agent-e2e-testing",
     "Migrated to docs/runbooks/ during Phase 1 of the documentation overhaul (project 012)."),
    ("docs/runbooks/agent-workbench-r2-setup.md", "docs/runbooks/agent-workbench-r2-setup.html",
     "runbooks.agent-workbench-r2-setup",
     "Migrated to docs/runbooks/ during Phase 1 of the documentation overhaul (project 012)."),
    ("docs/runbooks/docs-cli-agent-index.md", "docs/runbooks/docs-cli-agent-index.html",
     "runbooks.docs-cli-agent-index",
     "Migrated to docs/runbooks/ during Phase 1 of the documentation overhaul (project 012)."),
    ("docs/runbooks/infisical-railway-sync.md", "docs/runbooks/infisical-railway-sync.html",
     "runbooks.infisical-railway-sync",
     "Migrated to docs/runbooks/ during Phase 1 of the documentation overhaul (project 012)."),
    ("docs/runbooks/railway-postgres-cutover.md", "docs/runbooks/railway-postgres-cutover.html",
     "runbooks.railway-postgres-cutover",
     "Migrated to docs/runbooks/ during Phase 1 of the documentation overhaul (project 012)."),
    # Project changelog
    ("docs/projects/001-postgres-cutover/changelog.md", "docs/projects/001-postgres-cutover/changelog.html",
     "projects.001-postgres-cutover.changelog",
     "Migrated from docs/postgres-cutover-changelog.md during Phase 1 of the documentation overhaul (project 012)."),
]

# Files where the MD has body content but NO frontmatter, and no HTML pair exists.
# We synthesize frontmatter from scratch + write matching HTML wrapper.
NEEDS_FRONTMATTER = [
    {
        "md_path": "docs/projects/003-design-system/spec.md",
        "html_path": "docs/projects/003-design-system/spec.html",
        "doc_id": "projects.003-design-system",
        "title": "003. Design System",
        "section": "projects",
        "type": "spec",
        "doc_kind": "project_spec",
        "disclosure_group": "overview",
        "summary": "Design system project spec — absorbed from /DESIGN.md root planning doc during the docs overhaul (project 012).",
        "systems": ["design-system", "frontend"],
    },
    {
        "md_path": "docs/projects/006-orchestrator/spec.md",
        "html_path": "docs/projects/006-orchestrator/spec.html",
        "doc_id": "projects.006-orchestrator",
        "title": "006. Orchestrator (PRD-to-PR Pipeline)",
        "section": "projects",
        "type": "spec",
        "doc_kind": "project_spec",
        "disclosure_group": "overview",
        "summary": "Orchestrator project spec — absorbed from /ORCHESTRATION_PLAN.md during the docs overhaul (project 012).",
        "systems": ["orchestrator", "agents"],
    },
    {
        "md_path": "docs/projects/007-streaming/spec.md",
        "html_path": "docs/projects/007-streaming/spec.html",
        "doc_id": "projects.007-streaming",
        "title": "007. Claude Code + Codex Streaming",
        "section": "projects",
        "type": "spec",
        "doc_kind": "project_spec",
        "disclosure_group": "overview",
        "summary": "Streaming project spec — absorbed from /claude_code_and_codex_streaming_plan.md during the docs overhaul (project 012).",
        "systems": ["agents", "streaming"],
    },
    {
        "md_path": "docs/projects/008-compliance-audit/spec.md",
        "html_path": "docs/projects/008-compliance-audit/spec.html",
        "doc_id": "projects.008-compliance-audit",
        "title": "008. Compliance Audit",
        "section": "projects",
        "type": "spec",
        "doc_kind": "project_spec",
        "disclosure_group": "overview",
        "summary": "Compliance audit project spec — absorbed from /NEURA_COMPLIANCE_REPORT.md during the docs overhaul (project 012).",
        "systems": ["compliance"],
    },
    {
        "md_path": "docs/runbooks/railway-preview-envs.md",
        "html_path": "docs/runbooks/railway-preview-envs.html",
        "doc_id": "runbooks.railway-preview-envs",
        "title": "Runbook — Railway PR Preview Environments",
        "section": "runbooks",
        "type": "runbook",
        "doc_kind": "runbook",
        "disclosure_group": "procedure",
        "summary": "Runbook for Railway PR preview environments — degraded-mode boot, /health, NEURA_SKIP_DB_LIFESPAN, what works and what does not.",
        "systems": ["ops", "railway"],
        "audiences": ["engineer", "agent", "operator"],
    },
    {
        "md_path": "docs/runbooks/railway-preview-postgres-seeding.md",
        "html_path": "docs/runbooks/railway-preview-postgres-seeding.html",
        "doc_id": "runbooks.railway-preview-postgres-seeding",
        "title": "Runbook — Railway Preview Postgres Seeding",
        "section": "runbooks",
        "type": "runbook",
        "doc_kind": "runbook",
        "disclosure_group": "procedure",
        "summary": "Runbook for seeding a Railway preview-env Postgres from production via scripts/seed-preview-postgres-from-production.sh.",
        "systems": ["ops", "railway", "database"],
        "audiences": ["engineer", "agent", "operator"],
    },
    {
        "md_path": "docs/integrations/neura-mcp-claude-md-snippet.md",
        "html_path": "docs/integrations/neura-mcp-claude-md-snippet.html",
        "doc_id": "integrations.neura-mcp-claude-md-snippet",
        "title": "Neura MCP — Drop-in CLAUDE.md Snippet",
        "section": "integrations",
        "type": "concept",
        "doc_kind": "encyclopedia_concept",
        "disclosure_group": "reference",
        "summary": "Drop-in CLAUDE.md snippet that wires up Neura's hosted MCP servers (design-system, pr-evidence, agent-memory) in any Neura repo.",
        "systems": ["mcp", "integrations"],
    },
]

# Project 012 spec already has full frontmatter — we just need an HTML pair.
# Handled separately.


def parse_frontmatter(text: str) -> tuple[dict | None, str]:
    """Return (meta, body) — meta is None if no frontmatter present."""
    m = re.match(r"\A---\s*\n([\s\S]*?)\n---\s*\n?", text)
    if not m:
        return None, text
    meta = yaml.safe_load(m.group(1)) or {}
    body = text[m.end():]
    return meta, body


def dump_yaml(meta: dict) -> str:
    return yaml.safe_dump(meta, sort_keys=False, allow_unicode=False, width=10_000).rstrip()


def write_md(path: Path, meta: dict, body: str) -> None:
    fm = dump_yaml(meta)
    path.write_text(f"---\n{fm}\n---\n{body if body.startswith(chr(10)) else chr(10) + body}")


def write_html(path: Path, meta_html: dict, html_title: str) -> None:
    """Write a minimal HTML pair with frontmatter inside `<!--- ... --->`."""
    fm = dump_yaml(meta_html)
    title = html_title.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    # Compute rel CSS path: count slashes in path under docs/.
    md_rel = meta_html["source_paths"]["md"]  # e.g. docs/runbooks/foo.md
    depth = md_rel.count("/") - 1
    rel_assets = "../" * depth + "_assets/style.css"
    path.write_text(
        f"<!---\n{fm}\n--->\n"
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
        "<p><em>Companion HTML for the markdown page. Body parity is enforced by"
        ' <code>neura docs check</code>.</em></p>\n'
        "</body>\n"
        "</html>\n"
    )


def fix_migrated() -> None:
    """Fix the 10 migrated files: update source_paths in BOTH .md and .html,
    set doc_id to the new slug, prepend a changelog entry."""
    for md_path, html_path, new_doc_id, change_summary in MIGRATED:
        md_full = REPO / md_path
        html_full = REPO / html_path
        md_text = md_full.read_text()
        html_text = html_full.read_text()

        md_meta, md_body = parse_frontmatter(md_text)
        if md_meta is None:
            print(f"WARN: no frontmatter in {md_path}, skipping", file=sys.stderr)
            continue

        # Parse HTML frontmatter inside <!--- ... --->
        m = re.match(r"\A\s*<!---\s*\n([\s\S]*?)\n--->\s*\n?", html_text)
        if not m:
            print(f"WARN: no HTML frontmatter in {html_path}, skipping", file=sys.stderr)
            continue
        html_meta = yaml.safe_load(m.group(1)) or {}
        html_body = html_text[m.end():]

        # Update source_paths
        md_meta["source_paths"] = {"md": md_path, "html": html_path}
        html_meta["source_paths"] = {"md": md_path, "html": html_path}
        if new_doc_id:
            md_meta["doc_id"] = new_doc_id
            html_meta["doc_id"] = new_doc_id

        # Update last_updated
        md_meta["last_updated"] = TODAY
        html_meta["last_updated"] = TODAY

        # Prepend changelog entry (newest first)
        cl_entry = {
            "date": TODAY,
            "author": "docs-overhaul-scaffolder",
            "change_type": "updated",
            "summary": change_summary,
            "content_changed": False,
            "reviewers": [],
            "related_pr": None,
        }
        md_meta.setdefault("changelog", [])
        html_meta.setdefault("changelog", [])
        # Insert at top
        md_meta["changelog"] = [cl_entry] + md_meta["changelog"]
        html_meta["changelog"] = [cl_entry] + html_meta["changelog"]

        # CRITICAL: keep MD and HTML logical metadata byte-equal except source_paths.
        # Easiest: copy all non-source-path keys from md_meta -> html_meta and vice versa.
        # Use md_meta as canonical, then mirror to html_meta with html-specific source_paths.
        canonical = {k: v for k, v in md_meta.items() if k != "source_paths"}
        html_meta = {**canonical, "source_paths": {"md": md_path, "html": html_path}}
        # Re-canonicalize md_meta in the same order:
        md_meta = {**canonical, "source_paths": {"md": md_path, "html": html_path}}

        # Rewrite
        write_md(md_full, md_meta, md_body)
        html_full.write_text(
            f"<!---\n{dump_yaml(html_meta)}\n--->\n{html_body}"
        )
        print(f"  fixed migrated {md_path}")


def add_frontmatter() -> None:
    """For files with body content but no frontmatter, synthesize both files."""
    for spec in NEEDS_FRONTMATTER:
        md_full = REPO / spec["md_path"]
        html_full = REPO / spec["html_path"]

        md_text = md_full.read_text() if md_full.exists() else ""
        existing_meta, body = parse_frontmatter(md_text)
        if existing_meta:
            print(f"  {spec['md_path']} already has frontmatter, skipping", file=sys.stderr)
            continue

        meta = {
            "doc_id": spec["doc_id"],
            "title": spec["title"],
            "section": spec["section"],
            "type": spec["type"],
            "doc_kind": spec["doc_kind"],
            "status": "draft",
            "sync_mode": "manual",
            "owners": [{"team": "platform"}],
            "created_at": TODAY,
            "last_updated": TODAY,
            "last_reviewed_at": TODAY,
            "review_due_at": "2026-06-23",
            "review_cadence": "90d",
            "human_summary": spec["summary"],
            "machine_summary": spec["summary"],
            "source_of_truth": "markdown_frontmatter",
            "generated_from": None,
            "audiences": spec.get("audiences", ["engineer", "agent"]),
            "systems": spec["systems"],
            "related_docs": {
                "implements": [], "depends_on": [], "governed_by": [],
                "verified_by": [], "supersedes": [], "superseded_by": [],
                "related_to": [],
            },
            "disclosure_group": spec["disclosure_group"],
            "source_paths": {"md": spec["md_path"], "html": spec["html_path"]},
            "metadata_quality": {
                "state": "needs_human_review",
                "inferred_from": [
                    "docs-overhaul Phase 1 scaffold",
                    "audit findings in project 012 spec",
                ],
                "review_required_fields": [
                    "owners", "systems", "related_docs", "human_summary", "machine_summary",
                ],
            },
            "changelog": [{
                "date": TODAY,
                "author": "docs-overhaul-scaffolder",
                "change_type": "metadata_backfill",
                "summary": "Added frontmatter during Phase 1 of the documentation overhaul (project 012). Body content preserved from migration.",
                "content_changed": False,
                "reviewers": [],
                "related_pr": None,
            }],
        }

        write_md(md_full, meta, body)
        write_html(html_full, meta, spec["title"])
        print(f"  added frontmatter to {spec['md_path']} + created HTML pair")


def create_012_html_pair() -> None:
    """Project 012 already has full frontmatter — just create the HTML pair."""
    md_path = "docs/projects/012-documentation-overhaul/spec.md"
    html_path = "docs/projects/012-documentation-overhaul/spec.html"
    md_full = REPO / md_path
    html_full = REPO / html_path
    if html_full.exists():
        return
    md_text = md_full.read_text()
    meta, _ = parse_frontmatter(md_text)
    if not meta:
        print(f"WARN: 012 spec has no frontmatter", file=sys.stderr)
        return
    # Ensure source_paths is current
    meta["source_paths"] = {"md": md_path, "html": html_path}
    write_html(html_full, meta, meta["title"])
    print(f"  created HTML pair for {md_path}")


def main() -> None:
    fix_migrated()
    add_frontmatter()
    create_012_html_pair()


if __name__ == "__main__":
    main()
