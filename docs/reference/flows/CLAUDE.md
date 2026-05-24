---
doc_id: reference.flows.router
title: Reference — Flows
section: reference
type: index
doc_kind: encyclopedia_index
status: current
sync_mode: manual
owners:
- team: platform
created_at: '2026-05-23'
last_updated: '2026-05-23'
last_reviewed_at: '2026-05-23'
review_due_at: '2026-06-23'
review_cadence: 90d
human_summary: Agent router for docs/reference/flows/. Indexes per-flow reference
  docs.
machine_summary: Agent router for docs/reference/flows/. Indexes per-flow reference
  docs.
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
  md: docs/reference/flows/CLAUDE.md
  html: docs/reference/flows/CLAUDE.html
metadata_quality:
  state: human_reviewed
  inferred_from: []
  review_required_fields: []
changelog:
- date: '2026-05-23'
  author: docs-overhaul-reference-author
  change_type: metadata_backfill
  summary: Flipped CLAUDE.md router to human_reviewed during Phase 2 of docs overhaul.
  content_changed: false
  reviewers: []
  related_pr: null
- date: '2026-05-23'
  author: docs-overhaul-scaffolder
  change_type: created
  summary: Scaffolded empty stub during Phase 1 of docs overhaul (project 012).
  content_changed: false
  reviewers: []
  related_pr: null
---
# Reference — Flows

> **Read when:** an agent or engineer needs to navigate or file work under `docs/reference/`.

## Files in this directory

| Doc | Read when… | Status |
|---|---|---|
| [cli-coding-task.md](cli-coding-task.md) | Reference for the CLI coding-task flow — terminal-initiated agent coding session | draft |
| [coding-task.md](coding-task.md) | Reference for the coding-task flow — agent-led code changes triggered by Linear, | draft |
| [merge-cleanup.md](merge-cleanup.md) | Reference for the merge-cleanup flow — post-merge housekeeping: worktree cleanup | draft |
| [pr-comment-reviewer.md](pr-comment-reviewer.md) | Reference for the pr-comment-reviewer flow — handles inbound PR comments (Grepti | draft |
| [project-construct.md](project-construct.md) | Reference for the project-construct flow — builds Linear project + initial board | draft |
| [review-response.md](review-response.md) | Reference for the review-response flow — wraps Greptile/Devin/human PR review fe | draft |
| [slack-mention.md](slack-mention.md) | Reference for the slack-mention flow — entry point for top-level @mentions of th | draft |
| [slack-thread-reply.md](slack-thread-reply.md) | Reference for the slack-thread-reply flow — handles follow-up messages inside an | draft |

## Filing rules

- One `.md` per flow in `src/neura/flows/`.
- Each doc names the trigger, entry source path, state transitions, side effects, failure modes.

## Related

- [Reference root](../CLAUDE.md)
- [Architecture flow-runner](../../architecture/flow-runner.md)

