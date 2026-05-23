---
doc_id: runbooks.template
title: Runbook Template
section: runbooks
type: runbook
doc_kind: runbook
status: draft
sync_mode: manual
owners:
- team: platform
created_at: '2026-05-23'
last_updated: '2026-05-23'
last_reviewed_at: '2026-05-23'
review_due_at: '2026-06-23'
review_cadence: 90d
human_summary: Runbook template enforcing the scope / signal / severity / cause / recovery / verification / escalation structure used across docs/runbooks/.
machine_summary: 'Runbook template with sections: scope, alert signal, severity, cause-per-flavor, recovery steps, verification, escalation, changelog.'
source_of_truth: markdown_frontmatter
generated_from: null
audiences:
- engineer
- agent
- operator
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
  md: docs/runbooks/_template.md
  html: docs/runbooks/_template.html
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

# Runbook — {{Title}}

> **Companion HTML:** [_template.html](_template.html)
>
> Copy this to `docs/runbooks/<slug>.md` (or `docs/runbooks/<area>/<slug>.md`)
> and replace every placeholder. Steps must be numbered and individually
> verifiable. Every step states the expected observation.

## Scope

Which surface this runbook covers and when an operator should reach for it.

## Alert / signal

The signal that triggers running this runbook — alert name, on-call page,
log query, dashboard URL.

## Severity

`P0 | P1 | P2 | P3` and what each level means in this context.

## Cause (per flavor)

If the same symptom has multiple distinct root causes, classify them up front
and route to the relevant recovery branch. Otherwise this is one prose
paragraph.

## Recovery

Numbered steps. Each step states (a) the command, (b) what to expect, (c)
what to do if the observation differs.

1. **Step name.** `uv run …` — expect `…`. If `…`, jump to step N.
2. …

## Verification

How to confirm the system is back to nominal after recovery.

## Escalation

Who to page, when to escalate, what context they need.

## Changelog

Append entries here whenever the runbook is touched. Pure prose, separate
from the frontmatter `changelog` array.

- YYYY-MM-DD — author — change

