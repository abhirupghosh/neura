---
doc_id: api.webhook-linear
title: Linear Webhook — /webhook/linear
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
human_summary: 'Reference for POST /webhook/linear: receives Linear deliveries, verifies
  linear-signature against LINEAR_WEBHOOK_SECRET, parses and fans out.'
machine_summary: FastAPI POST /webhook/linear; HMAC verified by HMACMiddleware against
  settings.LINEAR_WEBHOOK_SECRET (linear-signature header); parses LinearWebhook event
  payload; dispatches via webhook_fanout.
source_of_truth: markdown_frontmatter
generated_from: null
audiences:
- engineer
- agent
systems:
- api
- linear-integration
- webhooks
related_docs:
  implements: []
  depends_on:
  - encyclopedia.db.linear-issues
  governed_by: []
  verified_by: []
  supersedes: []
  superseded_by: []
  related_to:
  - reference.webhooks
  - api.linear
disclosure_group: reference
source_paths:
  md: docs/api/webhook-linear.md
  html: docs/api/webhook-linear.html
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

# Linear Webhook — POST /webhook/linear

> **Companion HTML:** [webhook-linear.html](webhook-linear.html)

Linear delivery sink. HMAC verified against `LINEAR_WEBHOOK_SECRET` via
`HMACMiddleware`; parsed into a typed event and fanned out to flows + downstream
agent instances.

## Mount

| Field | Value |
|---|---|
| Prefix | `/webhook` |
| Source | [`src/neura/server/app.py`][src] (`@router.post("/linear")`) |
| Auth | HMAC (`linear-signature`) via [`HMACMiddleware`][hmac] |
| Audience | system (Linear deliveries) |

## Route

| Method | Path | Auth | Source |
|---|---|---|---|
| `POST` | `/webhook/linear` | HMAC | [`linear_webhook`][r1] |

## Verification

`HMACMiddleware` checks `linear-signature` against `settings.LINEAR_WEBHOOK_SECRET`
and sets `request.state.hmac_verified` on success.

## Parsing

The handler calls `parse_linear_webhook(payload)` (see
[`src/neura/server/adapters/linear.py`][adapter]) to produce a typed event, then
constructs an ingestion event via `build_linear_ingest_event` before fanning out.

## Failure modes

- `401` — HMAC mismatch.
- `400` — payload doesn't match the expected Linear event shape.
- `5xx` — fanout failures logged; handler still returns `202` to suppress redelivery.

## Related

- [Linear API surface](linear.md).
- [Webhooks reference](../reference/webhooks.md).
- [`LinearWebhookProcessor`][processor] — the downstream consumer.

[src]: ../../src/neura/server/app.py
[r1]: ../../src/neura/server/app.py#L223
[hmac]: ../../src/neura/server/middleware.py#L154
[adapter]: ../../src/neura/server/adapters/linear.py
[processor]: ../../src/neura/linear/webhook_processor.py

