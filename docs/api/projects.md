---
doc_id: api.projects
title: Projects Router — /api/projects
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
human_summary: 'Reference for /api/projects: workspace-scoped project CRUD, integration
  toggles (Linear / Slack / GitHub), project sessions/tasks, and membership lookups via the project_members table.'
machine_summary: FastAPI router at /api/projects; bearer or session auth; per-tenant
  project CRUD with integration metadata; lists derived from projects + project_integrations
  tables; project sessions and project tasks support opt-in summary projections.
source_of_truth: markdown_frontmatter
generated_from: null
audiences:
- engineer
- agent
systems:
- api
- projects
related_docs:
  implements: []
  depends_on:
  - encyclopedia.db.projects
  - encyclopedia.db.project-integrations
  - encyclopedia.db.project-members
  governed_by: []
  verified_by: []
  supersedes: []
  superseded_by: []
  related_to:
  - api.project-members
  - api.linear
  - api.slack-oauth
  - api.github-app
disclosure_group: reference
source_paths:
  md: docs/api/projects.md
  html: docs/api/projects.html
metadata_quality:
  state: human_reviewed
  inferred_from: []
  review_required_fields: []
changelog:
- date: '2026-06-02'
  author: codex
  change_type: updated
  summary: Documented project session/task pagination and the opt-in summary projections.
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

# Projects Router — /api/projects

> **Companion HTML:** [projects.html](projects.html)

Workspace-scoped project CRUD plus integration toggles. A "project" is a unit of work
that ties together a Linear team, a Slack workspace/channel, one or more GitHub
repos, and member access.

## Mount

| Field | Value |
|---|---|
| Prefix | `/api/projects` |
| Source | [`src/neura/server/api_projects.py`][src] |
| Auth | bearer (`API_AUTH_TOKEN`) OR session cookie |
| Audience | engineer, agent |

## Routes

The router exposes project CRUD plus integration management. Members are managed
under a sibling router — see [`project-members.md`](project-members.md).

Project CRUD routes (consult [the source][src] for exact decorators):

- `POST /api/projects` — create with optional integrations seed.
- `GET /api/projects` — list visible projects for the caller.
- `GET /api/projects/{project_id}` — single fetch.
- `PUT/PATCH /api/projects/{project_id}` — update name, description, integrations.
- `DELETE /api/projects/{project_id}` — soft/hard delete (see source).
- `GET /api/projects/{project_id}/sessions` — paginated project agent sessions.
  Supports `page`, `per_page`, `status`, and `view=summary`. The summary view is
  intended for list pages and returns `session_id`, `tool`, `name`, `status`,
  `branch`, and epoch-second `created_at` instead of the full `agent_sessions`
  row.
- `GET /api/projects/{project_id}/tasks` — paginated project tasks. Supports
  `page`, `per_page`, `status`, `include_canceled`, and `view=summary`. The
  summary view is intended for task boards and returns `id`, `title`,
  `description`, `status`, `assignee`, and `updated_at` instead of the full
  task row.
- Integration toggle endpoints — add/remove Linear/Slack/GitHub bindings via
  `AddIntegrationRequest`; rows persist into the `project_integrations` table.

## Schemas

- `ProjectResponse` — `id`, `name`, `description`, `owner_user_id`, `integrations`, `created_at`.
- `ProjectCreateRequest` / `ProjectUpdateRequest` — name, description, optional integration seeds.
- `IntegrationResponse` — `provider`, `external_id`, `metadata`.
- `AddIntegrationRequest` — `provider` enum (`linear`, `slack`, `github`), provider-specific payload.

## Failure modes

- `401` — auth missing.
- `403` — caller is not a member of the project.
- `404` — project not visible to caller.
- `409` — duplicate integration binding.
- `422` — invalid body.

## Related

- [Project members API](project-members.md)
- [Linear API](linear.md) for the OAuth + lookup endpoints the integration setup calls.
- [Slack OAuth API](slack-oauth.md).
- [GitHub App API](github-app.md).

[src]: ../../src/neura/server/api_projects.py
