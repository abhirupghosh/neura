---
doc_id: docs.claude
title: "Neura \u2014 Docs Agent Router"
section: docs
type: index
doc_kind: encyclopedia_index
status: draft
sync_mode: manual
owners:
- team: platform
created_at: '2026-05-23'
last_updated: '2026-10-03'
last_reviewed_at: '2026-05-23'
review_due_at: '2026-06-23'
review_cadence: 90d
human_summary: "Agent-facing entry router for the Neura docs tree \u2014 filing rules and navigation table."
machine_summary: "Agent-facing entry router for the Neura docs tree \u2014 filing rules and navigation table."
source_of_truth: markdown_frontmatter
generated_from: null
audiences:
- engineer
- agent
systems:
- docs-governance
related_docs:
  implements: []
  depends_on: []
  governed_by: []
  verified_by: []
  supersedes: []
  superseded_by: []
  related_to: []
disclosure_group: reference
source_paths:
  md: docs/CLAUDE.md
metadata_quality:
  state: needs_human_review
  inferred_from:
  - docs-overhaul Phase 1 scaffold
  - audit findings in project 012 spec
  review_required_fields:
  - owners
  - systems
  - related_docs
  - human_summary
  - machine_summary
changelog:
- date: '2026-05-23'
  author: docs-overhaul-scaffolder
  change_type: created
  summary: Scaffolded empty stub during Phase 1 of docs overhaul (project 012).
  content_changed: false
  reviewers: []
  related_pr: null
---
- date: '2026-10-03'
  author: claude
  change_type: updated
  summary: Dropped the generated agent index (docs/_agent/) from the tree map and workflow gates; it was removed on 2026-10-03.
  content_changed: true
  reviewers: []
  related_pr: null

# Neura — Docs Agent Router

> Read this file before creating, updating, or moving any doc artifact.

## Directory layout

```
docs/
  api/              # API reference (one file per router)
  encyclopedia/     # Domain glossary; encyclopedia/db/ has one file per table
  reference/        # Reference docs for flows, mcp, agents, tools, skills, memory, webhooks
  architecture/     # Explanation — system design, lifecycle, observability
  decisions/        # ADRs (MADR format, sequential 0000-template)
  runbooks/         # How-to procedures (deploy, rollback, secret rotation, …)
  projects/         # Per-initiative specs under NNN-<slug>/
  integrations/     # Drop-in snippets for consumed MCP servers
  pr/               # PR retrospectives
```

## When to read deeper

| Path | Read when… |
|---|---|
| [api/CLAUDE.md](api/CLAUDE.md) | Looking up an HTTP route shape, auth posture, or schema |
| [encyclopedia/CLAUDE.md](encyclopedia/CLAUDE.md) | Looking up any domain term (auth, agents, flows, mcp, …) |
| [reference/CLAUDE.md](reference/CLAUDE.md) | Looking up a flow, MCP server, agent backend, tool, skill, or script |
| [architecture/CLAUDE.md](architecture/CLAUDE.md) | Understanding system design or data flow |
| [decisions/CLAUDE.md](decisions/CLAUDE.md) | Making or reviewing an architectural decision |
| [runbooks/CLAUDE.md](runbooks/CLAUDE.md) | Diagnosing or recovering an operational incident |
| [projects/CLAUDE.md](projects/CLAUDE.md) | Starting work on a project or updating an existing spec |

## Filing rules (Diátaxis decision tree)

1. **Learn by doing?** → Tutorial. Rare; first-contribution doc only.
2. **Accomplish a specific task?** → `runbooks/<slug>.md` (or `runbooks/<area>/<slug>.md`).
3. **Look up a fact?** → `api/`, `encyclopedia/`, `reference/`, or `architecture/schema/`.
4. **Understand the system?** → `architecture/<concern>.md`.
5. **Record a decision?** → `decisions/NNNN-<slug>.md` (MADR).
6. **Plan an initiative?** → `projects/NNN-<slug>/spec.md` via `/plan`.

## Required metadata

Markdown is the only authored docs surface: do not hand-author an `.html`
twin, and there is no pair registry. Every `.md` under `docs/` is discovered
from the file tree and must carry the frontmatter contract defined in
`~/.claude/skills/md-doc-author/SKILL.md` §3, validated by
`src/neura/docs_cli.py::DocMetadata`; `neura docs check` fails on a doc with
missing or invalid frontmatter. The only exceptions are the directories in
`EXCLUDED_DOC_DIRS` in that file (the generated `_agent/`, the
review-adversarial skill's `reviews/` records, and the vendored copies under
`design-system-unification/{assets,from-frontend,from-website}/`), each with its
reason.

## Workflow gates

```bash
uv run neura docs check --format json    # validate frontmatter metadata
```

`neura docs check` must pass before any PR touching this tree lands.

## Project 012

The current tree shape is governed by [project 012 — documentation overhaul](projects/012-documentation-overhaul/spec.md).
Phase 1 (the scaffolding present today) reshaped folders, wrote per-directory
routers, and emitted empty stubs with valid frontmatter. Phase 2 fills
bodies; Phase 3 polishes. (The generated agent index under `docs/_agent/`
was removed on 2026-10-03.)

