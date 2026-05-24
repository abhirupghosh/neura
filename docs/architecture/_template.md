---
doc_id: architecture.template
title: Architecture Doc Template
section: architecture
type: system
doc_kind: architecture_overview
status: draft
sync_mode: manual
owners:
- team: platform
created_at: '2026-05-23'
last_updated: '2026-05-23'
last_reviewed_at: '2026-05-23'
review_due_at: '2026-06-23'
review_cadence: 90d
human_summary: "Architecture-doc template \u2014 TL;DR, components table, data-flow diagram, lifecycle, failure modes, configuration, governing decisions."
machine_summary: 'Architecture template defining sections for system-design docs: components table with source links, data flow, lifecycle, failure modes, governing ADRs.'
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
disclosure_group: overview
source_paths:
  md: docs/architecture/_template.md
  html: docs/architecture/_template.html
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

# Architecture — {{Title}}

> **Companion HTML:** [_template.html](_template.html)
>
> Copy this to `docs/architecture/<slug>.md` and fill each section. Architecture
> docs cite implementing source paths in reference-link form and name the
> governing ADR(s).

## TL;DR

One paragraph. The decision in plain prose, the entry source path, the failure
modes that drove the design.

## Components

| Component | Source | Purpose |
|---|---|---|
| `Name` | [`path/to/file.py`][1] | … |
| `Name` | [`path/to/file.py`][2] | … |

## Data flow

```
client -> [component A] -> [component B] -> db
```

Replace with a Mermaid diagram or ASCII flow that mirrors the actual code path.

## Lifecycle

How the system starts, scales, and shuts down. Cite the FastAPI lifespan / DI
container / connection-pool init paths.

## Failure modes

- **Failure 1.** When … happens, the system … . Detected via … . Mitigated by …
- **Failure 2.** …

## Configuration

| Setting | Source | Default | Purpose |
|---|---|---|---|
| `NEURA_…` | `Settings` | … | … |

## Governing decisions

- [ADR-NNNN — Title](../decisions/NNNN-…)

## References

- Source: [`src/neura/…`][3]
- Runbook: [`runbooks/…`](../runbooks/…)

[1]: ../../src/neura/…
[2]: ../../src/neura/…
[3]: ../../src/neura/…

