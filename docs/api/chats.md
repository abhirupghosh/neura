---
doc_id: api.chats
title: Chats Router — /api/chats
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
human_summary: 'Reference for the /api/chats router: chat CRUD, message append with
  streaming SSE, per-message feedback, and per-conversation usage summaries.'
machine_summary: FastAPI router at prefix /api/chats; bearer or session auth; conversation
  CRUD plus message append with SSE streaming and feedback rows persisted to conversation_message_feedback.
source_of_truth: markdown_frontmatter
generated_from: null
audiences:
- engineer
- agent
systems:
- api
- chat
- agents
related_docs:
  implements: []
  depends_on:
  - encyclopedia.db.conversations
  - encyclopedia.db.conversation-messages
  - encyclopedia.db.conversation-message-feedback
  - reference.agents.registry
  governed_by:
  - decisions.0007-langfuse-observability-and-chat-feedback
  verified_by: []
  supersedes: []
  superseded_by: []
  related_to:
  - api.artifacts
  - reference.memory
disclosure_group: reference
source_paths:
  md: docs/api/chats.md
  html: docs/api/chats.html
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

# Chats Router — /api/chats

> **Companion HTML:** [chats.html](chats.html)

Conversation CRUD plus message append + streaming for the chat surface. Sits in front
of the conversation tables and the agent registry; SSE is the streaming channel for
assistant tokens, tool calls, and artifact emit events.

## Mount

| Field | Value |
|---|---|
| Prefix | `/api/chats` |
| Source | [`src/neura/server/api_chats.py`][src] |
| Auth | bearer (`API_AUTH_TOKEN`) OR session cookie |
| Audience | engineer, agent |

## Routes

| Method | Path | Auth | Source |
|---|---|---|---|
| `POST` | `/api/chats` | bearer/session | [`create_conversation`][r1] |
| `GET` | `/api/chats` | bearer/session | [`list_conversations`][r2] |
| `GET` | `/api/chats/defaults` | bearer/session | [`get_chat_defaults`][r3] |
| `GET` | `/api/chats/{conversation_id}` | bearer/session | [`get_conversation`][r4] |
| `GET` | `/api/chats/{conversation_id}/messages` | bearer/session | [`list_messages`][r5] |
| `POST` | `/api/chats/{conversation_id}/feedback` | bearer/session | [`upsert_feedback`][r6] |
| `POST` | `/api/chats/{conversation_id}/messages` | bearer/session | [`append_message`][r7] |
| `GET` | `/api/chats/usage/me` | bearer/session | [`list_my_usage`][r8] |
| `GET` | `/api/chats/{conversation_id}/usage` | bearer/session | [`get_usage`][r9] |
| `PATCH` | `/api/chats/{conversation_id}` | bearer/session | [`patch_conversation`][r10] |
| `DELETE` | `/api/chats/{conversation_id}` | bearer/session | [`delete_conversation`][r11] |

Append (`POST .../messages`) optionally streams via SSE; non-streaming requests return
the persisted `ConversationMessageResponse` directly.

## Schemas

Pydantic models live in [`api_chats.py`][src]. Key types:

- `ConversationResponse` — `id`, `title`, `project_id`, `user_id`, `created_at`, `last_message_at`.
- `ConversationMessageResponse` — `id`, `role`, `content`, `tool_calls`, `attachments`, `langfuse_trace_id`, `langfuse_span_id`.
- `ConversationMessageRequest` — append payload (`role`, `content`, `attachments`, optional `stream`).
- `ConversationMessageFeedbackRequest` — `rating: "up" | "down"`, optional `comment`.
- `UsageSummaryResponse` — token + cost rollups per conversation.

## Example

```bash
curl -X POST https://api.neura.abhirupghosh.com/api/chats \
  -H 'authorization: Bearer $API_AUTH_TOKEN' \
  -H 'content-type: application/json' \
  -d '{"title": "Triage", "project_id": "<uuid>"}'
```

```bash
curl -N -X POST https://api.neura.abhirupghosh.com/api/chats/<id>/messages \
  -H 'authorization: Bearer $API_AUTH_TOKEN' \
  -H 'content-type: application/json' \
  -d '{"role": "user", "content": "Summarize PR #42", "stream": true}'
```

## Failure modes

- `401` — bearer missing/invalid OR session not authenticated.
- `403` — calling user lacks read/write on the conversation's project (cross-tenant access).
- `404` — conversation does not exist for the calling user.
- `422` — request body fails Pydantic validation (e.g. `role` not in `{user, assistant, system, tool}`).
- `5xx` — upstream agent backend failure surfaces as a streamed `error` event for SSE clients.

## Governing decisions

- [ADR-0007 — Langfuse observability](../decisions/0007-langfuse-observability.md) — `langfuse_trace_id` / `langfuse_span_id` propagation is wired here.

[src]: ../../src/neura/server/api_chats.py
[r1]: ../../src/neura/server/api_chats.py#L268
[r2]: ../../src/neura/server/api_chats.py#L288
[r3]: ../../src/neura/server/api_chats.py#L313
[r4]: ../../src/neura/server/api_chats.py#L339
[r5]: ../../src/neura/server/api_chats.py#L344
[r6]: ../../src/neura/server/api_chats.py#L358
[r7]: ../../src/neura/server/api_chats.py#L411
[r8]: ../../src/neura/server/api_chats.py#L482
[r9]: ../../src/neura/server/api_chats.py#L498
[r10]: ../../src/neura/server/api_chats.py#L508
[r11]: ../../src/neura/server/api_chats.py#L532

