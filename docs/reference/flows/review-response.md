---
doc_id: reference.flows.review-response
title: Review Response Flow
section: reference
type: module
doc_kind: api_reference
status: current
sync_mode: manual
owners:
- team: platform
created_at: '2026-05-23'
last_updated: '2026-05-23'
last_reviewed_at: '2026-05-23'
review_due_at: '2026-06-23'
review_cadence: 90d
human_summary: ReviewResponseFlow — handles GitHub PR review comments (Greptile, human
  reviewers) and drives fix iterations via the agent.
machine_summary: ReviewResponseFlow in src/neura/flows/review_response.py; consumes
  pull_request_review and pull_request_review_comment events; loops fix-and-push until
  reviewer score / approval is met.
source_of_truth: markdown_frontmatter
generated_from: null
audiences:
- engineer
- agent
systems:
- flows
- github-integration
- agents
related_docs:
  implements: []
  depends_on: []
  governed_by: []
  verified_by: []
  supersedes: []
  superseded_by: []
  related_to:
  - reference.flows.pr-comment-reviewer
  - reference.flows.coding-task
  - reference.mcp.consumed-greptile
disclosure_group: reference
source_paths:
  md: docs/reference/flows/review-response.md
  html: docs/reference/flows/review-response.html
metadata_quality:
  state: human_reviewed
  inferred_from: []
  review_required_fields: []
changelog:
- date: '2026-05-23'
  author: docs-overhaul-reference-author
  change_type: updated
  summary: Authored content during Phase 2 of docs overhaul.
  content_changed: true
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

# Review Response Flow

> **Companion HTML:** [review_response.html](review_response.html)

`ReviewResponseFlow` lives in [`src/neura/flows/review_response.py`][src]. It implements `FlowDefinition.run` and is
dispatched by `webhook_fanout` or the orchestrator when its `event_filter` matches a
`NormalizedEvent`.

## Trigger

A `pull_request_review` event (Greptile bot review, human reviewer requesting changes) or a `pull_request_review_comment` event addressed to the agent.

## Inputs

`NormalizedEvent` with PR coordinates, review payload, comments list.

## Steps

1. Parse the review payload — extract actionable comments, scores, threading.
2. Load `ProjectContext` for the repo.
3. Load scoped memory + the run journal from the originating coding-task session.
4. Spawn an agent session in the existing PR branch worktree.
5. Apply fixes per comment, commit, push.
6. If Greptile, re-trigger review after push and wait/poll for score >= 4/5.
7. Reply to each addressed comment with the fix summary via `GitHubClient`.
8. Return `FlowResult` with the new commit SHA + post-fix Greptile score.

## Outputs

`FlowResult` with outputs.commit_sha, outputs.greptile_score, outputs.session_id.

## Failure modes

- Loop budget exceeded (e.g. 4 cycles in /check-pr-loop) — flow returns success=False with last score.
- Greptile review unreachable — flow falls back to single-shot fix without re-trigger.
- Fix introduces new regressions — pytest gate in the agent session catches it; flow loops once more or fails.

## Related

- [PR comment reviewer flow](pr-comment-reviewer.md)
- [Coding task flow](coding-task.md)

[src]: ../../../src/neura/flows/review_response.py

