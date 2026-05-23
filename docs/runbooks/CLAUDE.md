---
doc_id: runbooks.router
title: "Runbooks \u2014 How-To Procedures"
section: runbooks
type: index
doc_kind: encyclopedia_index
status: draft
sync_mode: manual
owners:
- team: platform
created_at: '2026-05-23'
last_updated: '2026-05-23'
last_reviewed_at: '2026-05-23'
review_due_at: '2026-06-23'
review_cadence: 90d
human_summary: Agent router for docs/runbooks/. Indexes operational procedures.
machine_summary: Agent router for docs/runbooks/. Indexes operational procedures.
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
  md: docs/runbooks/CLAUDE.md
  html: docs/runbooks/CLAUDE.html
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

# Runbooks — How-To Procedures

> **Read when:** an agent or engineer needs to navigate or file work under `docs/runbooks/`.

## Files in this directory

| Doc | Read when… | Status |
|---|---|---|
| [greptile-review-loop.md](greptile-review-loop.md) | Runbook for the /check-pr-loop workflow — polling Greptile reviews, fixing comme | draft |
| [langfuse-debugging.md](langfuse-debugging.md) | Runbook for debugging agent runs via Langfuse traces — searching, slicing, score | draft |
| [migration-rollback.md](migration-rollback.md) | Runbook for rolling back an Alembic migration — when safe, when not, escalation  | draft |
| [mobile-e2e-execution.md](mobile-e2e-execution.md) | Runbook for executing the Playwright mobile suite locally and against HTTPS prod | draft |
| [production-deploy.md](production-deploy.md) | Runbook for releasing neura-api/neura-frontend/neura-worker to Railway productio | draft |
| [production-rollback.md](production-rollback.md) | Runbook for rolling back a failed production deploy — Railway revert, db sanity, | draft |
| [rls-verification.md](rls-verification.md) | Runbook for verifying row-level security policies are active across all tenant-s | draft |
| [secret-rotation.md](secret-rotation.md) | Runbook for rotating Infisical secrets and propagating to Railway + reseeding ag | draft |
| [seed-preview-postgres.md](seed-preview-postgres.md) | Runbook for seeding a preview-env Postgres from production via scripts/seed-prev | draft |
| [smoke-mcp-tools.md](smoke-mcp-tools.md) | Runbook for the scripts/smoke-mcp-tools.py harness — confirming hosted MCP tools | draft |

## Filing rules

- Numbered steps that are individually verifiable. Each step states the expected observation.
- Section order: Scope, Alert/Signal, Severity, Cause (per flavor), Recovery, Verification, Escalation, Changelog.
- Group by area if the same surface has multiple runbooks (e.g., `runbooks/salesforce/`).

## Related

- [Architecture root](../architecture/CLAUDE.md)
- [Reference root](../reference/CLAUDE.md)
- [Project 012 spec](../projects/012-documentation-overhaul/spec.md)

