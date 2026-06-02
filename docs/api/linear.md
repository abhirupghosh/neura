---
doc_id: api.linear
title: Linear Router — /api/linear
section: api
type: api-route
doc_kind: api_reference
status: current
sync_mode: manual
owners:
- team: platform
created_at: '2026-05-23'
last_updated: '2026-06-02'
last_reviewed_at: '2026-06-02'
review_due_at: '2026-06-23'
review_cadence: 90d
human_summary: 'Reference for /api/linear: per-user OAuth flow, admin OAuth config,
  and authenticated proxy reads/writes against Linear (teams, projects, users, labels,
  workflow states, issues, board view).'
machine_summary: FastAPI router at /api/linear; bearer or session auth; OAuth start/confirm/disconnect/admin-config
  plus authenticated proxy reads over Linear's GraphQL API; issue create/update/state-move
  backed by user_linear_tokens; cached project issues and boards support filters, cursors, per-column limits, and view=summary.
source_of_truth: markdown_frontmatter
generated_from: null
audiences:
- engineer
- agent
systems:
- api
- linear-integration
related_docs:
  implements: []
  depends_on:
  - encyclopedia.db.linear-oauth-config
  - encyclopedia.db.user-linear-tokens
  - encyclopedia.db.linear-issues
  - encyclopedia.db.linear-teams
  - encyclopedia.db.linear-workflow-states
  governed_by: []
  verified_by: []
  supersedes: []
  superseded_by: []
  related_to:
  - api.webhook-linear
  - reference.mcp.consumed-linear
disclosure_group: reference
source_paths:
  md: docs/api/linear.md
  html: docs/api/linear.html
metadata_quality:
  state: human_reviewed
  inferred_from: []
  review_required_fields: []
changelog:
- date: '2026-06-02'
  author: codex
  change_type: updated
  summary: Documented per-column Linear board limits and total/count metadata for capped board polls.
  content_changed: true
  reviewers: []
  related_pr: null
- date: '2026-06-02'
  author: codex
  change_type: updated
  summary: Documented cached issue filters, cursor pagination, and summary board/list modes.
  content_changed: true
  reviewers: []
  related_pr: null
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

# Linear Router — /api/linear

> **Companion HTML:** [linear.html](linear.html)

Linear integration surface: per-user OAuth, admin-controlled OAuth client config, and
authenticated proxy reads/writes against Linear's GraphQL API for teams, projects,
users, labels, workflow states, issues, and a synthesized board view.

## Mount

| Field | Value |
|---|---|
| Prefix | `/api/linear` |
| Source | [`src/neura/server/api_linear.py`][src] |
| Auth | bearer/session (most); admin role required for `/admin/config` |
| Audience | engineer, agent |

## Routes (representative — full table in source)

| Method | Path | Auth | Source |
|---|---|---|---|
| `GET` | `/api/linear/oauth/status` | session | [`oauth_status`][r1] |
| `GET` | `/api/linear/oauth/authorize` | session | [`oauth_authorize`][r2] |
| `POST` | `/api/linear/oauth/confirm` | session | [`oauth_confirm`][r3] |
| `DELETE` | `/api/linear/oauth/disconnect` | session | [`oauth_disconnect`][r4] |
| `GET` | `/api/linear/admin/config` | admin | [`get_admin_config`][r5] |
| `PUT` | `/api/linear/admin/config` | admin | [`put_admin_config`][r6] |
| `GET` | `/api/linear/teams` | session | [`list_teams`][r7] |
| `GET` | `/api/linear/projects` | session | [`list_projects`][r8] |
| `GET` | `/api/linear/projects/{linear_project_id}` | session | [`get_project`][r9] |
| `GET` | `/api/linear/users` | session | [`list_users`][r10] |
| `GET` | `/api/linear/labels/{team_id}` | session | [`list_labels`][r11] |
| `GET` | `/api/linear/projects/{project_id}/board` | session | [`get_board`][r12] |
| `GET` | `/api/linear/projects/{project_id}/issues` | session | [`list_issues`][r13] |
| `GET` | `/api/linear/issues/{issue_id}` | session | [`get_issue`][r14] |
| `POST` | `/api/linear/issues` | session | [`create_issue`][r15] |
| `PATCH` | `/api/linear/issues/{issue_id}` | session | [`update_issue`][r16] |
| `PATCH` | `/api/linear/issues/{issue_id}/state` | session | [`move_issue`][r17] |
| `POST` | `/api/linear/sync/{project_id}` | session | [`sync_project`][r18] |

A `linear_public_router` mounts unauthenticated callback endpoints; consult [source][src] for the OAuth callback path.

### Cached project issue and board payloads

- `GET /api/linear/projects/{project_id}/issues` accepts `state_id`, `q`,
  `limit`, `page`, `cursor`, and `view=summary`. Summary mode returns a bounded
  envelope for issue-list pages and omits long issue descriptions from each row.
- `GET /api/linear/projects/{project_id}/board` accepts `view=summary`,
  `limit`, and `per_column_limit`. Summary mode returns the same board column
  shape while omitting per-card descriptions. `per_column_limit` caps each
  workflow-state column independently and returns `total`, `limit`, and
  `next_cursor` metadata per column when capped.
- Legacy calls without `view=summary` preserve full issue rows for detail-heavy
  surfaces.

## Schemas

Heavy router; full Pydantic models in [`api_linear.py`][src]:
`OAuthStatusResponse`, `OAuthAuthorizeResponse`, `AdminConfigRequest/Response`,
`LinearTeamResponse`, `LinearProjectResponse`, `LinearUserResponse`,
`LinearLabelResponse`, `LinearWorkflowStateResponse`, `LinearIssueResponse`,
`BoardColumnResponse`, `BoardResponse`, `IssueCreateRequest`, `IssueUpdateRequest`,
`IssueMoveRequest`.

## Failure modes

- `401` — session missing.
- `403` — admin endpoint called without admin role; OR caller has no Linear token bound.
- `404` — Linear entity not visible to user's token.
- `502` — Linear API upstream error (rate limited, invalid token).

## Backing tables

- `linear_oauth_config` — admin-side client credentials.
- `user_linear_tokens` — per-user access + refresh tokens.
- `linear_teams`, `linear_workflow_states`, `linear_issues` — local caches.

[src]: ../../src/neura/server/api_linear.py
[r1]: ../../src/neura/server/api_linear.py#L258
[r2]: ../../src/neura/server/api_linear.py#L368
[r3]: ../../src/neura/server/api_linear.py#L568
[r4]: ../../src/neura/server/api_linear.py#L632
[r5]: ../../src/neura/server/api_linear.py#L666
[r6]: ../../src/neura/server/api_linear.py#L688
[r7]: ../../src/neura/server/api_linear.py#L785
[r8]: ../../src/neura/server/api_linear.py#L814
[r9]: ../../src/neura/server/api_linear.py#L841
[r10]: ../../src/neura/server/api_linear.py#L856
[r11]: ../../src/neura/server/api_linear.py#L885
[r12]: ../../src/neura/server/api_linear.py#L988
[r13]: ../../src/neura/server/api_linear.py#L1048
[r14]: ../../src/neura/server/api_linear.py#L1086
[r15]: ../../src/neura/server/api_linear.py#L1159
[r16]: ../../src/neura/server/api_linear.py#L1238
[r17]: ../../src/neura/server/api_linear.py#L1321
[r18]: ../../src/neura/server/api_linear.py#L1375
