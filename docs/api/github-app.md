---
doc_id: api.github-app
title: GitHub App Router — /api/github-app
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
human_summary: 'Reference for /api/github-app: GitHub App registration via manifest
  flow, install URL generation, installation tracking, repo listing, and repo content
  reads.'
machine_summary: FastAPI router at /api/github-app; session + admin auth (manifest/admin)
  or session auth (installations/repos); persists app credentials to github_app_config
  and per-user installations to user_github_installations / github_app_installations.
source_of_truth: markdown_frontmatter
generated_from: null
audiences:
- engineer
- agent
systems:
- api
- github-integration
related_docs:
  implements: []
  depends_on:
  - encyclopedia.db.github-app-config
  - encyclopedia.db.github-app-installations
  - encyclopedia.db.user-github-installations
  governed_by:
  - decisions.0016-github-app-auth-model
  verified_by: []
  supersedes: []
  superseded_by: []
  related_to:
  - api.webhook-github
  - reference.mcp.consumed-github
disclosure_group: reference
source_paths:
  md: docs/api/github-app.md
  html: docs/api/github-app.html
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

# GitHub App Router — /api/github-app

> **Companion HTML:** [github-app.html](github-app.html)

GitHub App registration via manifest, install URL generation, installation tracking,
and per-installation repository access. Two routers — one authenticated, one public
for OAuth/manifest callbacks.

## Mount

| Field | Value |
|---|---|
| Prefix | `/api/github-app` |
| Source | [`src/neura/server/api_github_app.py`][src] |
| Auth | session (most); admin (manifest/config); public (callback) |
| Audience | engineer |

## Routes

| Method | Path | Auth | Source |
|---|---|---|---|
| `POST` | `/api/github-app/admin/manifest` | admin | [`submit_manifest`][r1] |
| `GET` | `/api/github-app/admin/config` | admin | [`get_admin_config`][r2] |
| `GET` | `/api/github-app/install` | session | [`get_install_url`][r3] |
| `GET` | `/api/github-app/installations` | session | [`list_installations`][r4] |
| `POST` | `/api/github-app/installations/{installation_id}/primary` | session | [`set_primary_installation`][r5] |
| `DELETE` | `/api/github-app/installations/{installation_id}` | session | [`delete_installation`][r6] |
| `GET` | `/api/github-app/repos` | session | [`list_repos`][r7] |
| `GET` | `/api/github-app/repos/{owner}/{repo}/contents` | session | [`get_contents_root`][r8] |
| `GET` | `/api/github-app/repos/{owner}/{repo}/contents/{path:path}` | session | [`get_contents_path`][r9] |

Public router exposes the install callback URL GitHub redirects to after the
GitHub App install flow.

## Schemas

`GitHubAppManifestRequest`/`Response`, `GitHubAppConfigResponse`,
`GitHubAppInstallURLResponse`, `GitHubAppInstallationResponse`,
`GitHubRepoResponse`, `GitHubContentResponse`.

## Auth model

Per [ADR-0016](../decisions/0016-github-app-auth.md), this surface uses the
GitHub App auth model (JWT-signed install tokens) rather than per-user PATs.

## Failure modes

- `401` — session missing.
- `403` — non-admin on admin endpoints.
- `404` — installation/repo not visible to caller.
- `409` — manifest already submitted (admin re-submit prevented).
- `502` — GitHub upstream error.

## Backing tables

- `github_app_config` — app credentials (one row).
- `github_app_installations` — installation registry.
- `user_github_installations` — per-user binding to a primary installation.

[src]: ../../src/neura/server/api_github_app.py
[r1]: ../../src/neura/server/api_github_app.py#L275
[r2]: ../../src/neura/server/api_github_app.py#L455
[r3]: ../../src/neura/server/api_github_app.py#L482
[r4]: ../../src/neura/server/api_github_app.py#L705
[r5]: ../../src/neura/server/api_github_app.py#L738
[r6]: ../../src/neura/server/api_github_app.py#L761
[r7]: ../../src/neura/server/api_github_app.py#L823
[r8]: ../../src/neura/server/api_github_app.py#L884
[r9]: ../../src/neura/server/api_github_app.py#L896

