---
doc_id: api.devin
title: Devin Router — /api/devin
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
human_summary: 'Reference for /api/devin: connect/disconnect a Devin workspace and
  proxy sessions, messages, knowledge notes, playbooks, secrets, consumption against
  the Devin API.'
machine_summary: FastAPI router at /api/devin; per-user session auth; persists Devin
  workspace tokens to user_devin_tokens; proxies session + knowledge + playbook +
  secret CRUD against Devin's API.
source_of_truth: markdown_frontmatter
generated_from: null
audiences:
- engineer
- agent
systems:
- api
- devin
related_docs:
  implements: []
  depends_on:
  - encyclopedia.db.user-devin-tokens
  governed_by: []
  verified_by: []
  supersedes: []
  superseded_by: []
  related_to: []
disclosure_group: reference
source_paths:
  md: docs/api/devin.md
  html: docs/api/devin.html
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

# Devin Router — /api/devin

> **Companion HTML:** [devin.html](devin.html)

Per-user Devin workspace integration. Connect/disconnect a workspace and proxy
sessions, messages, attachments, knowledge notes, playbooks, secrets, and
consumption against Devin's API.

## Mount

| Field | Value |
|---|---|
| Prefix | `/api/devin` |
| Source | [`src/neura/server/api_devin.py`][src] |
| Auth | per-user session |
| Audience | engineer |

## Routes

| Method | Path | Auth | Source |
|---|---|---|---|
| `GET` | `/api/devin/status` | session | [`get_status`][r1] |
| `POST` | `/api/devin/connect` | session | [`connect`][r2] |
| `DELETE` | `/api/devin/disconnect` | session | [`disconnect`][r3] |
| `POST` | `/api/devin/sessions` | session | [`create_session`][r4] |
| `GET` | `/api/devin/sessions` | session | [`list_sessions`][r5] |
| `GET` | `/api/devin/sessions/{session_id}` | session | [`get_session`][r6] |
| `DELETE` | `/api/devin/sessions/{session_id}` | session | [`delete_session`][r7] |
| `POST` | `/api/devin/sessions/{session_id}/messages` | session | [`post_message`][r8] |
| `GET` | `/api/devin/sessions/{session_id}/messages` | session | [`list_messages`][r9] |
| `GET` | `/api/devin/sessions/{session_id}/attachments` | session | [`list_attachments`][r10] |
| `POST` | `/api/devin/sessions/{session_id}/archive` | session | [`archive`][r11] |
| `GET/POST/PUT/DELETE` | `/api/devin/knowledge[/{note_id}]` | session | knowledge CRUD |
| `GET/POST/PUT/DELETE` | `/api/devin/playbooks[/{playbook_id}]` | session | playbook CRUD |
| `GET/POST/DELETE` | `/api/devin/secrets[/{secret_id}]` | session | secret CRUD |
| `GET` | `/api/devin/consumption` | session | [`get_consumption`][r12] |

## Schemas

`DevinConnectionStatus`, `DevinConnectRequest`/`Response`, `DevinSessionCreateRequest`,
`DevinSessionMessageRequest`, `DevinKnowledgeCreateRequest`/`Update`,
`DevinPlaybookCreateRequest`/`Update`, `DevinSecretCreateRequest`.

## Failure modes

- `401` — session missing.
- `403` — caller has no bound Devin token.
- `502` — Devin upstream error (mapped via `_handle_devin_error`).

## Backing table

- `user_devin_tokens`.

[src]: ../../src/neura/server/api_devin.py
[r1]: ../../src/neura/server/api_devin.py#L185
[r2]: ../../src/neura/server/api_devin.py#L206
[r3]: ../../src/neura/server/api_devin.py#L273
[r4]: ../../src/neura/server/api_devin.py#L288
[r5]: ../../src/neura/server/api_devin.py#L311
[r6]: ../../src/neura/server/api_devin.py#L338
[r7]: ../../src/neura/server/api_devin.py#L351
[r8]: ../../src/neura/server/api_devin.py#L368
[r9]: ../../src/neura/server/api_devin.py#L383
[r10]: ../../src/neura/server/api_devin.py#L400
[r11]: ../../src/neura/server/api_devin.py#L413
[r12]: ../../src/neura/server/api_devin.py#L621

