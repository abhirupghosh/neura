---
doc_id: api.admin-orchestration
title: Admin Orchestration Router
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
human_summary: 'Reference for /admin/orchestration and /proxy/* admin endpoints: cron
  triggers, person-merge, Notion revoke, meeting briefs, PR diff/files/comments/reviews/checks/stack
  proxies, inline + conversation PR comments.'
machine_summary: FastAPI router with admin-only writes and authenticated reads; proxies
  GitHub + Linear + meeting + person data; runs admin actions (cron triggers, person
  merge, Notion revoke); persists meeting brief preferences.
source_of_truth: markdown_frontmatter
generated_from: null
audiences:
- engineer
- agent
systems:
- api
- orchestrator
related_docs:
  implements: []
  depends_on:
  - encyclopedia.db.meeting-user-preferences
  - encyclopedia.db.entities
  - encyclopedia.db.linear-issues
  governed_by: []
  verified_by: []
  supersedes: []
  superseded_by: []
  related_to:
  - api.entities
  - api.admin-purge
disclosure_group: reference
source_paths:
  md: docs/api/admin-orchestration.md
  html: docs/api/admin-orchestration.html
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

# Admin Orchestration Router

> **Companion HTML:** [admin-orchestration.html](admin-orchestration.html)

Catch-all admin/operator router. Mixes admin-only writes (cron triggers, person
merge, Notion revoke, seed test data) with authenticated reads against a proxy
surface (`/proxy/...`) over PRs, entities, meetings, and decisions. Also hosts
meeting brief preferences and PR comment writeback endpoints.

## Mount

| Field | Value |
|---|---|
| Prefix | `/api` (no router-level prefix — paths are absolute) |
| Source | [`src/neura/server/api_admin_orchestration.py`][src] |
| Auth | mixed — see per-route table |
| Audience | engineer (operator), agent |

## Routes (selected — full list in source)

| Method | Path | Auth | Source |
|---|---|---|---|
| `POST` | `/api/admin/cron/run-now` | admin | [`cron_run_now`][r1] |
| `POST` | `/api/admin/notion/revoke` | admin | [`notion_revoke`][r2] |
| `POST` | `/api/admin/persons/merge` | admin | [`person_merge`][r3] |
| `GET` | `/api/proxy/entities/{entity_id}` | session | [`proxy_entity`][r4] |
| `GET` | `/api/proxy/prs/{owner}/{repo}/{number}/diff` | session | [`proxy_pr_diff`][r5] |
| `GET` | `/api/proxy/prs/{owner}/{repo}/{number}/files` | session | [`proxy_pr_files`][r6] |
| `GET` | `/api/proxy/prs/{owner}/{repo}/{number}/comments` | session | [`proxy_pr_comments`][r7] |
| `GET` | `/api/proxy/prs/{owner}/{repo}/{number}/reviews` | session | [`proxy_pr_reviews`][r8] |
| `GET` | `/api/proxy/prs/{owner}/{repo}/{number}/checks` | session | [`proxy_pr_checks`][r9] |
| `GET` | `/api/proxy/prs/{owner}/{repo}/{number}/stack` | session | [`proxy_pr_stack`][r10] |
| `GET` | `/api/proxy/prs/{number}` | session | [`proxy_pr_by_number`][r11] |
| `GET` | `/api/proxy/meetings/{meeting_id}` | session | [`proxy_meeting`][r12] |
| `POST` | `/api/admin/seed-test-data` | admin | seed action |
| `POST` | `/api/proxy/prs/.../comments` (inline + reply + conversation) | session | PR comment writeback |

## Schemas (selected)

`CronRunNowRequest/Response`, `PersonMergeRequest/Response`, `NotionRevokeResponse`,
`SeedTestDataRequest/Response`, `ProxyPayloadResponse`, `MeetingActionRequest/Response`,
`MeetingBriefPreferenceRequest/Response`, `CreateInlineCommentRequest`,
`CreateReplyCommentRequest`, `CreateConversationCommentRequest`.

## Failure modes

- `401` — auth missing.
- `403` — admin endpoint hit by non-admin.
- `404` — proxied PR/entity/meeting not visible.
- `409` — person merge collision.
- `502` — GitHub/Linear upstream error (mapped via `_map_github_error_to_http`).

[src]: ../../src/neura/server/api_admin_orchestration.py
[r1]: ../../src/neura/server/api_admin_orchestration.py#L174
[r2]: ../../src/neura/server/api_admin_orchestration.py#L209
[r3]: ../../src/neura/server/api_admin_orchestration.py#L233
[r4]: ../../src/neura/server/api_admin_orchestration.py#L268
[r5]: ../../src/neura/server/api_admin_orchestration.py#L522
[r6]: ../../src/neura/server/api_admin_orchestration.py#L542
[r7]: ../../src/neura/server/api_admin_orchestration.py#L562
[r8]: ../../src/neura/server/api_admin_orchestration.py#L738
[r9]: ../../src/neura/server/api_admin_orchestration.py#L774
[r10]: ../../src/neura/server/api_admin_orchestration.py#L808
[r11]: ../../src/neura/server/api_admin_orchestration.py#L855
[r12]: ../../src/neura/server/api_admin_orchestration.py#L1014

