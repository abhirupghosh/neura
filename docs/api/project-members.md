---
doc_id: api.project-members
title: Project Members Router — /api/projects/{id}/members
section: api
type: api-route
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
human_summary: 'Reference for /api/projects/{project_id}/members: add, list, remove
  members and look up candidate users to invite.'
machine_summary: FastAPI router rooted at /api/projects; bearer or session auth; member
  CRUD reads/writes the project_members table; candidate lookup scoped to the calling
  user's workspace.
source_of_truth: markdown_frontmatter
generated_from: null
audiences:
- engineer
- agent
systems:
- api
- projects
- auth
related_docs:
  implements: []
  depends_on:
  - encyclopedia.db.project-members
  - encyclopedia.db.projects
  - encyclopedia.db.users
  governed_by: []
  verified_by: []
  supersedes: []
  superseded_by: []
  related_to:
  - api.projects
disclosure_group: reference
source_paths:
  md: docs/api/project-members.md
  html: docs/api/project-members.html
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

# Project Members Router — /api/projects/{project_id}/members

> **Companion HTML:** [project-members.html](project-members.html)

Member CRUD on a project. Each row maps a user to a project with a role; callers
must be at least a member of the project to read, and at least an owner to write.

## Mount

| Field | Value |
|---|---|
| Prefix | `/api/projects` |
| Source | [`src/neura/server/api_projects_members.py`][src] |
| Auth | bearer (`API_AUTH_TOKEN`) OR session cookie |
| Audience | engineer, agent |

## Routes

The router mounts member management under the project prefix:

- `GET /api/projects/{project_id}/members` — list current members.
- `POST /api/projects/{project_id}/members` — add by user_id with role.
- `DELETE /api/projects/{project_id}/members/{member_id}` — remove.
- `GET /api/projects/{project_id}/members/candidates` — workspace users not yet on
  the project, suitable for an invite picker.

Consult the [source][src] for exact decorators.

## Schemas

- `ProjectMemberResponse` — `id`, `project_id`, `user_id`, `role`, `created_at`.
- `ProjectMemberCreateRequest` — `user_id`, `role`.
- `ProjectMemberCandidateResponse` — workspace user without a membership row yet.

## Failure modes

- `401` — auth missing.
- `403` — caller is not a project owner (writes) or member (reads).
- `404` — project or member row not visible.
- `409` — duplicate membership.

## Backing table

- `project_members` — see [`encyclopedia/db/project-members.md`](../encyclopedia/db/project-members.md).

[src]: ../../src/neura/server/api_projects_members.py

