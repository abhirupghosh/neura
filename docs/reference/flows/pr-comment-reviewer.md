---
doc_id: reference.flows.pr-comment-reviewer
title: PR Comment Reviewer Flow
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
human_summary: PRCommentReviewerFlow — GitHub PR comment with @neura mention spawns
  a review-and-respond agent.
machine_summary: PRCommentReviewerFlow in src/neura/flows/pr_comment_reviewer.py;
  consumes GitHub PR comment / review-comment events; uses AgentLifecycleManager +
  GitHubClient to respond inline.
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
  - api.webhook-github
  - reference.flows.review-response
disclosure_group: reference
source_paths:
  md: docs/reference/flows/pr-comment-reviewer.md
  html: docs/reference/flows/pr-comment-reviewer.html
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

# PR Comment Reviewer Flow

> **Companion HTML:** [pr_comment_reviewer.html](pr_comment_reviewer.html)

`PRCommentReviewerFlow` lives in [`src/neura/flows/pr_comment_reviewer.py`][src]. It implements `FlowDefinition.run` and is
dispatched by `webhook_fanout` or the orchestrator when its `event_filter` matches a
`NormalizedEvent`.

## Trigger

A GitHub `issue_comment` or `pull_request_review_comment` event delivered to `/webhook/github`, where the comment body addresses the agent (e.g. `@neura …`).

## Inputs

`NormalizedEvent` with `pr_url`, `comment_body`, `comment_author`, repo coordinates.

## Steps

1. Filter: skip if comment is from the bot itself or doesn't address it.
2. Resolve repo + worktree via `RepoManager` / `WorktreeManager`.
3. Construct an `AgentLifecycleManager` task with the comment as the prompt + the PR diff as context.
4. Run the agent (default: configured default agent name).
5. Format the response via `format_error_response`-aware helpers + truncation to GitHub's comment-size limit.
6. Post the response via `GitHubClient.create_review_comment` (inline) or `create_issue_comment` (conversation).
7. Return `FlowResult` with outputs.comment_url.

## Outputs

`FlowResult` with `outputs.comment_url`, `outputs.session_id`. Persisted rows: agent_sessions + agent_actions.

## Failure modes

- GitHub posting fails — flow returns failure but logs the formatted response for replay.
- Comment too long — truncated to GitHub's limit and continued in a follow-up comment.
- Agent session fails — error message posted as the response.

## Related

- [GitHub webhook](../../api/webhook-github.md)
- [Review response flow](review-response.md)

[src]: ../../../src/neura/flows/pr_comment_reviewer.py

