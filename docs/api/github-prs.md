---
doc_id: api.github-prs
title: GitHub PR Cache Router - cached PR lists and comments
section: api
type: api-route
doc_kind: api_reference
status: current
sync_mode: manual
owners:
- team: platform
created_at: '2026-06-02'
last_updated: '2026-06-02'
last_reviewed_at: '2026-06-02'
review_due_at: '2026-07-02'
review_cadence: 90d
human_summary: Reference for cached GitHub PR list, detail, summary projection, cursor, and comment pagination endpoints.
machine_summary: Documents project-scoped and org-wide cached GitHub PR APIs; list endpoints support keyset cursor pagination and view=summary; PR comments support kind filters and cursors.
source_of_truth: markdown_frontmatter
generated_from: null
audiences:
- engineer
- agent
systems:
- api
- github
- payload-efficiency
related_docs:
  implements: []
  depends_on:
  - api.github-app
  - api.projects
  governed_by: []
  verified_by: []
  supersedes: []
  superseded_by: []
  related_to:
  - projects.017-react-score-and-page-efficiency
disclosure_group: reference
source_paths:
  md: docs/api/github-prs.md
  html: docs/api/github-prs.html
metadata_quality:
  state: needs_human_review
  inferred_from:
  - src/neura/server/api_github.py
  - src/neura/server/api_repos.py
  review_required_fields:
  - owners
changelog:
- date: '2026-06-02'
  author: codex
  change_type: created
  summary: Documented cached PR summary views, cursor pagination, and comment filters.
  content_changed: true
  reviewers: []
  related_pr: null
---

# GitHub PR Cache Router - cached PR lists and comments

> **Companion HTML:** [github-prs.html](github-prs.html)

Cached PR endpoints read from the local GitHub PR cache. They are optimized for
dashboard list pages: callers can use cursor pagination and opt into compact
summary rows when the UI does not need full PR bodies or comment payloads.

## Routes

| Route | Query | Payload note |
|---|---|---|
| `GET /api/projects/{project_id}/prs` | `state=open\|closed\|merged\|all`, `limit=1..200`, `cursor`, `view=full\|summary` | `view=summary` returns projected PR rows and omits large list-only fields such as body and raw labels. |
| `GET /api/projects/{project_id}/prs/{pr_number}` | `repo=owner/name` optional | Full cached PR detail. Use `repo` when a project links multiple repositories with overlapping PR numbers. |
| `GET /api/projects/{project_id}/prs/{pr_number}/comments` | `repo`, `kind=issue_comment\|review_comment\|review\|all`, `limit=1..200`, `cursor` | Paginates the active comment kind and returns `next_cursor` when more cached comments remain. |
| `GET /api/repos/prs` | `state=open\|closed\|merged\|all`, `repo=owner/name`, `author`, `limit=1..100`, `cursor`, `view=full\|summary` | Org-wide PR firehose with the same summary projection and keyset cursor contract as project PR lists. |

## Cursor contract

PR list cursors encode `(updated_at_remote, id)` and are ordered by
`updated_at_remote DESC NULLS LAST, id DESC`. Comment cursors encode
`(created_at_remote, id)` for the selected comment kind.

## Failure modes

- `401` - auth missing.
- `403` - project not visible to caller.
- `404` - cached PR not found.
- `503` - GitHub PR cache repositories unavailable.

## Source

- [`src/neura/server/api_github.py`](../../src/neura/server/api_github.py)
- [`src/neura/server/api_repos.py`](../../src/neura/server/api_repos.py)
