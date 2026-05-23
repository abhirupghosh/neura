---
doc_id: reference.flows.merge-cleanup
title: Merge Cleanup Flow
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
human_summary: MergeCleanupFlow — merges approved PRs and cleans up resources (worktrees,
  branches, agent sessions).
machine_summary: MergeCleanupFlow in src/neura/flows/merge_cleanup.py; triggered on
  PR-approved + CI-green; calls GitHubClient.merge, deletes the head branch and the
  agent worktree.
source_of_truth: markdown_frontmatter
generated_from: null
audiences:
- engineer
- agent
systems:
- flows
- github-integration
related_docs:
  implements: []
  depends_on: []
  governed_by: []
  verified_by: []
  supersedes: []
  superseded_by: []
  related_to:
  - reference.flows.coding-task
  - reference.flows.review-response
disclosure_group: reference
source_paths:
  md: docs/reference/flows/merge-cleanup.md
  html: docs/reference/flows/merge-cleanup.html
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

# Merge Cleanup Flow

> **Companion HTML:** [merge_cleanup.html](merge_cleanup.html)

`MergeCleanupFlow` lives in [`src/neura/flows/merge_cleanup.py`][src]. It implements `FlowDefinition.run` and is
dispatched by `webhook_fanout` or the orchestrator when its `event_filter` matches a
`NormalizedEvent`.

## Trigger

A `pull_request_review` event with `state=approved`, OR a CI completion event whose check_suite passes against the PR's head commit. Branch protection sometimes drives this too.

## Inputs

`NormalizedEvent` with PR coordinates, approval state, CI states.

## Steps

1. Verify: PR is mergeable, all required checks pass (see CI states allowlist), at least one approving review.
2. Refuse if head is `main` or `develop` (`PROTECTED_BRANCHES`).
3. Call `GitHubClient.merge_pr` (squash/rebase configured per repo).
4. Delete the head branch on GitHub.
5. Clean up the local worktree via `WorktreeManager.remove`.
6. Mark the originating `agent_sessions` row as `merged`.
7. Return `FlowResult` with outputs.merge_sha.

## Outputs

`FlowResult` with outputs.merge_sha, outputs.cleaned_worktree.

## Failure modes

- Merge conflict — flow returns failure, leaves the PR for human resolution.
- Branch deletion fails (protected) — flow logs but does not retry destructively.
- Worktree cleanup fails — flow returns success with `outputs.cleaned_worktree=False`.

## Related

- [Review response flow](review-response.md)

[src]: ../../../src/neura/flows/merge_cleanup.py

