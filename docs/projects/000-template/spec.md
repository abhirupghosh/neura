---
doc_id: projects.000-template
title: "000 \u2014 Project Spec Template"
section: projects
type: spec
doc_kind: project_spec
status: draft
sync_mode: manual
owners:
- team: platform
created_at: '2026-05-23'
last_updated: '2026-05-23'
last_reviewed_at: '2026-05-23'
review_due_at: '2026-06-23'
review_cadence: 90d
human_summary: "Project spec template \u2014 required structure for neura project specifications under docs/projects/NNN-<slug>/."
machine_summary: 'Template defining project-spec sections: problem, goal, non-goals, scope, constitution checklist, tests, exit criteria, open questions.'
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
  md: docs/projects/000-template/spec.md
  html: docs/projects/000-template/spec.html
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

# 000 — Project Spec Template

> **Companion HTML:** [spec.html](spec.html)
>
> Copy this directory to `docs/projects/NNN-<slug>/` (where NNN is the next
> sequential three-digit number) and replace every placeholder. Numbers do not
> get renumbered once assigned.

## Problem

What hurts today, who feels the pain, what the cost of inaction is.

## Goal

One sentence describing the state of the world after this project ships.

## Non-goals

What is explicitly out of scope.

## Scope

| Layer | What lands | Source paths |
|---|---|---|
| API | … | … |
| Backend | … | … |
| Frontend | … | … |
| Data | … | … |
| Ops | … | … |

## CONSTITUTION-equivalent checklist

| Principle | How this project honors it |
|---|---|
| Async-first | … |
| Tenant isolation | … |
| Observability | … |
| Reversibility | … |

## Tests / verification

| Gate | How |
|---|---|
| Unit | `uv run pytest tests/…` |
| Integration | … |
| E2E | … |

## Exit criteria

A bulleted list of conditions that mean "shipped".

- [ ] …
- [ ] …

## Open questions

Things this spec defers to in-flight decision-making.

## References

- ADRs: [decisions/NNNN](../../decisions/NNNN-…)
- Architecture: [architecture/…](../../architecture/…)

