---
doc_id: reference.flows.pr-comment-reviewer
title: PR Comment Reviewer Flow
section: reference
type: module
doc_kind: api_reference
status: draft
sync_mode: manual
owners:
- team: platform
created_at: '2026-05-23'
last_updated: '2026-05-23'
last_reviewed_at: '2026-05-23'
review_due_at: '2026-06-23'
review_cadence: 90d
human_summary: "Reference for the pr-comment-reviewer flow \u2014 handles inbound PR comments (Greptile, Devin, human) and dispatches reviews/fixes."
machine_summary: "Reference for the pr-comment-reviewer flow \u2014 handles inbound PR comments (Greptile, Devin, human) and dispatches reviews/fixes."
source_of_truth: markdown_frontmatter
generated_from: null
audiences:
- engineer
- agent
systems:
- flows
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
  md: docs/reference/flows/pr-comment-reviewer.md
  html: docs/reference/flows/pr-comment-reviewer.html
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

# PR Comment Reviewer Flow

> **Companion HTML:** [pr-comment-reviewer.html](pr-comment-reviewer.html)

## TODO

This doc is scaffolded with valid frontmatter but body content has not been filled. It will be authored in Phase 2 of the documentation overhaul (see [project 012](../../projects/012-documentation-overhaul/spec.md)).
**Expected sections** (per quadrant template — see references):

- Trigger (webhook event / API route / Slack event)
- Entry point (source path)
- State machine (steps, transitions, idempotency keys)
- Side effects (DB writes, external API calls, notifications)
- Failure modes and retries
- Governing ADR(s)

