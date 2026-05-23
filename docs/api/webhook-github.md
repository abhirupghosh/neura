---
doc_id: api.webhook-github
title: GitHub Webhook — /webhook/github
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
human_summary: 'Reference for POST /webhook/github: receives GitHub deliveries, verifies
  x-hub-signature-256 against GITHUB_WEBHOOK_SECRET, fans out via webhook_fanout.'
machine_summary: FastAPI POST /webhook/github; HMAC verified by HMACMiddleware against
  settings.GITHUB_WEBHOOK_SECRET (x-hub-signature-256); dispatches to webhook_fanout
  which forwards to flows + downstream agent instances.
source_of_truth: markdown_frontmatter
generated_from: null
audiences:
- engineer
- agent
systems:
- api
- github-integration
- webhooks
related_docs:
  implements: []
  depends_on:
  - encyclopedia.db.github-app-installations
  governed_by:
  - decisions.0016-github-app-auth-model
  verified_by: []
  supersedes: []
  superseded_by: []
  related_to:
  - reference.webhooks
  - reference.flows.pr-comment-reviewer
  - reference.flows.merge-cleanup
disclosure_group: reference
source_paths:
  md: docs/api/webhook-github.md
  html: docs/api/webhook-github.html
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

# GitHub Webhook — POST /webhook/github

> **Companion HTML:** [webhook-github.html](webhook-github.html)

GitHub delivery sink. HMAC verified against `GITHUB_WEBHOOK_SECRET`; on success the
payload is fanned out to flows + downstream agent instances via `webhook_fanout`.

## Mount

| Field | Value |
|---|---|
| Prefix | `/webhook` |
| Source | [`src/neura/server/app.py`][src] (`@router.post("/github")`) |
| Auth | HMAC (`x-hub-signature-256`) via [`HMACMiddleware`][hmac] |
| Audience | system (GitHub deliveries) |

## Route

| Method | Path | Auth | Source |
|---|---|---|---|
| `POST` | `/webhook/github` | HMAC | [`github_webhook`][r1] |

## Verification

`HMACMiddleware` computes `sha256(secret, body)` and compares constant-time to the
delivery's `x-hub-signature-256` header. On mismatch the request is rejected with
401 before reaching the handler. Verified deliveries set
`request.state.hmac_verified = True`.

```text
secret = settings.GITHUB_WEBHOOK_SECRET   # see reference/config.md
header = x-hub-signature-256: sha256=<hexdigest>
```

## Fanout

The handler imports `fanout_webhook` and dispatches to:

1. Internal flows — PR comment reviewer, merge cleanup, project construct.
2. Downstream agent instances configured in Redis (`agents/{repo}/webhooks`).

Per-event branches handle install/uninstall via
`neura.github.installation_webhook.process_installation_event`.

## Failure modes

- `401` — HMAC mismatch.
- `400` — malformed JSON body.
- `5xx` — fanout failures are logged but the handler still returns `202 Accepted`
  to GitHub to prevent redelivery storms; backpressure lives in the fan-out workers.

## Governing decisions

- [ADR-0016 — GitHub App auth model](../decisions/0016-github-app-auth.md)

## Related

- [Webhooks reference](../reference/webhooks.md) — adapter overview, HMAC verification, fanout.
- [PR comment reviewer flow](../reference/flows/pr-comment-reviewer.md).
- [Merge cleanup flow](../reference/flows/merge-cleanup.md).

[src]: ../../src/neura/server/app.py
[r1]: ../../src/neura/server/app.py#L144
[hmac]: ../../src/neura/server/middleware.py#L154

