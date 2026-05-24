---
doc_id: decisions.0000-template
title: 0000. ADR Template (MADR)
section: decisions
type: adr
doc_kind: adr_madr
status: draft
sync_mode: manual
owners:
- team: platform
created_at: '2026-05-23'
last_updated: '2026-05-23'
last_reviewed_at: '2026-05-23'
review_due_at: '2026-06-23'
review_cadence: 90d
human_summary: MADR template for architectural decisions in neura. Copy to NNNN-<slug>.md and replace placeholders.
machine_summary: 'MADR-format ADR template defining the required structure: context, decision, consequences, alternatives, implementation outline, open questions.'
source_of_truth: markdown_frontmatter
generated_from: null
audiences:
- engineer
- agent
- reviewer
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
  md: docs/decisions/0000-template.md
  html: docs/decisions/0000-template.html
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

# {{ADR-Number}}. {{Title}}

> **Companion HTML:** [0000-template.html](0000-template.html)
>
> Copy this file to `docs/decisions/NNNN-<slug>.md` (where NNNN is the next
> sequential four-digit number) and replace every placeholder. ADR bodies are
> immutable once `status: accepted` — fix typos only, supersede via a new ADR.

## Context

What forced the decision? Cite the commit / Linear ticket / PR that triggered
it. Name the constraint that ruled out the obvious answer.

## Decision

The decision in one sentence at the top, followed by the structural detail.

- §Decision 1 — first sub-rule
- §Decision 2 — second sub-rule

## Consequences

What changes because of this decision — for the codebase, for ops, for future
ADRs.

- Positive: …
- Negative: …
- Neutral: …

## Alternatives considered

At least two, with why they lost:

1. **Option A** — rejected because …
2. **Option B** — rejected because …

## Implementation outline

- Source paths that change: [`path/to/file.py`][1]
- Migration order if any
- Rollback procedure (or "none — forward fix only")

## Open questions

Unresolved items the ADR explicitly defers to a follow-up.

[1]: ../../path/to/file.py

