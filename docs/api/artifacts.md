---
doc_id: api.artifacts
title: Artifacts Router — /api/artifacts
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
human_summary: 'Reference for /api/artifacts: list, fetch, create, patch, and delete
  chat-scoped artifacts (canvases, code blocks, files agents emit).'
machine_summary: FastAPI router at /api/artifacts; bearer or session auth; persists
  artifact rows owned by a conversation/user; soft-delete via DELETE returning 204.
source_of_truth: markdown_frontmatter
generated_from: null
audiences:
- engineer
- agent
systems:
- api
- artifacts
related_docs:
  implements: []
  depends_on:
  - encyclopedia.db.artifacts
  governed_by: []
  verified_by: []
  supersedes: []
  superseded_by: []
  related_to:
  - api.chats
disclosure_group: reference
source_paths:
  md: docs/api/artifacts.md
  html: docs/api/artifacts.html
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

# Artifacts Router — /api/artifacts

> **Companion HTML:** [artifacts.html](artifacts.html)

Artifacts are durable outputs an assistant emits during a chat: canvases, code blocks,
file uploads. The router exposes CRUD; emit happens inline from the chat append path,
which calls into the artifact repository in the same transaction as the message row.

## Mount

| Field | Value |
|---|---|
| Prefix | `/api/artifacts` |
| Source | [`src/neura/server/api_artifacts.py`][src] |
| Auth | bearer (`API_AUTH_TOKEN`) OR session cookie |
| Audience | engineer, agent |

## Routes

| Method | Path | Auth | Source |
|---|---|---|---|
| `GET` | `/api/artifacts?conversation_id=…` | bearer/session | [`list_artifacts`][r1] |
| `GET` | `/api/artifacts/{artifact_id}` | bearer/session | [`get_artifact`][r2] |
| `POST` | `/api/artifacts` | bearer/session | [`create_artifact`][r3] |
| `PATCH` | `/api/artifacts/{artifact_id}` | bearer/session | [`patch_artifact`][r4] |
| `DELETE` | `/api/artifacts/{artifact_id}` | bearer/session | [`delete_artifact`][r5] |

## Schemas

- `ArtifactResponse` — `id`, `conversation_id`, `kind`, `title`, `content`, `metadata`, `created_at`, `updated_at`.
- `ArtifactCreateRequest` — `conversation_id`, `kind`, `title`, `content`, optional `metadata`.
- `ArtifactPatchRequest` — partial update of `title`, `content`, `metadata`.

`kind` is free-form (`canvas`, `code`, `file_ref`, …); enforce semantics in the
producing agent or the front-end renderer.

## Example

```bash
curl -X POST https://api.neura.abhirupghosh.com/api/artifacts \
  -H 'authorization: Bearer $API_AUTH_TOKEN' \
  -d '{"conversation_id": "<uuid>", "kind": "canvas", "title": "Triage notes", "content": "…"}'
```

## Failure modes

- `401` — auth missing.
- `403` — calling user cannot read/write artifacts in this conversation.
- `404` — artifact does not exist OR conversation not visible to caller.
- `422` — invalid body.

[src]: ../../src/neura/server/api_artifacts.py
[r1]: ../../src/neura/server/api_artifacts.py#L104
[r2]: ../../src/neura/server/api_artifacts.py#L127
[r3]: ../../src/neura/server/api_artifacts.py#L136
[r4]: ../../src/neura/server/api_artifacts.py#L160
[r5]: ../../src/neura/server/api_artifacts.py#L211

