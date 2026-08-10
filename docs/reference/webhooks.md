---
doc_id: reference.webhooks
title: Webhook Adapters
section: reference
type: module
doc_kind: api_reference
status: current
sync_mode: manual
owners:
- team: platform
created_at: '2026-05-23'
last_updated: '2026-08-09'
last_reviewed_at: '2026-05-23'
review_due_at: '2026-06-23'
review_cadence: 90d
human_summary: Webhook adapters and HMAC verification — GitHub, Linear, Microsoft
  Graph (Teams + Outlook), website inquiries. Verified deliveries fan out to flows
  and downstream agent instances.
machine_summary: Webhook router in src/neura/server/app.py mounted at /webhook; HMACMiddleware
  in src/neura/server/middleware.py verifies x-hub-signature-256 (GitHub) and linear-signature
  (Linear); webhook_fanout dispatches to flows + downstream agents.
source_of_truth: markdown_frontmatter
generated_from: null
audiences:
- engineer
- agent
systems:
- webhooks
- github-integration
- linear-integration
related_docs:
  implements: []
  depends_on: []
  governed_by:
  - decisions.0016-github-app-auth-model
  verified_by: []
  supersedes: []
  superseded_by: []
  related_to:
  - api.webhook-github
  - api.webhook-linear
  - api.webhook-website-inquiry
  - decisions.0028-website-inquiry-ingest
  - reference.flows.pr-comment-reviewer
  - reference.flows.merge-cleanup
disclosure_group: reference
source_paths:
  md: docs/reference/webhooks.md
  html: docs/reference/webhooks.html
metadata_quality:
  state: human_reviewed
  inferred_from: []
  review_required_fields: []
changelog:
- date: '2026-08-09'
  author: website-inquiry-ingest
  change_type: updated
  summary: Added the /webhook/website-inquiry route row (project 030, ADR-0028) and
    documented the per-IP rate limit that applies to every /webhook/* path.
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

# Webhooks

> **Companion HTML:** [webhooks.html](webhooks.html)

Webhook intake adapters and HMAC verification. Verified deliveries fan out to
flows (`pr_comment_reviewer`, `merge_cleanup`, …) and to downstream agent
instances configured in Redis.

## Mount

| Field | Value |
|---|---|
| Prefix | `/webhook` |
| Router source | [`src/neura/server/app.py`][app] |
| Middleware | [`HMACMiddleware`][hmac] |
| Fanout | [`webhook_fanout`][fanout] |

## Routes

| Method | Path | Verification | Source |
|---|---|---|---|
| `POST` | `/webhook/github` | `x-hub-signature-256` vs `GITHUB_WEBHOOK_SECRET` | [api.webhook-github](../api/webhook-github.md) |
| `POST` | `/webhook/linear` | `linear-signature` vs `LINEAR_WEBHOOK_SECRET` | [api.webhook-linear](../api/webhook-linear.md) |
| `POST` | `/webhook/teams` | Microsoft Graph clientState | [`app.py`][app] |
| `POST` | `/webhook/outlook/calendar` | Microsoft Graph clientState | [`app.py`][app] |
| `POST` | `/webhook/outlook/mailbox` | Microsoft Graph clientState | [`app.py`][app] |
| `POST` | `/webhook/website-inquiry` | `x-neura-signature` vs `WEBSITE_INQUIRY_INGEST_SECRET` | [api.webhook-website-inquiry](../api/webhook-website-inquiry.md) |

## Verification

`HMACMiddleware` runs before the route handler. For GitHub + Linear, it computes
SHA-256 HMAC over the raw body using the configured secret and compares (constant
time) to the delivery header. On match, `request.state.hmac_verified = True`.

For Microsoft Graph, the middleware checks the configured `clientState` per
subscription before forwarding.

`/webhook/website-inquiry` verifies in its **handler**, not in the middleware:
`HMACMiddleware` only resolves a secret for `/webhook/github`, so every other
`/webhook/*` path falls through to its router untouched. That route checks its
feature flag *before* the signature and 503s on an unconfigured secret rather
than failing open — see [ADR-0028](../decisions/0028-website-inquiry-ingest.md).

## Rate limiting

`RateLimitMiddleware` caps **every** `/webhook/*` path at **60 requests / 60
seconds per client IP** (in-memory, per process). Providers that egress from a
small pool of NAT addresses — Vercel, for the marketing site — therefore share
one bucket across all their traffic. Fine for normal delivery; a replay or
backfill must throttle below it.

## Fanout

`fanout_webhook(path, body, headers)` dispatches the delivery to:

1. The matching internal flow (e.g. `pr_comment_reviewer` for `issue_comment` events).
2. Configured downstream agent instances (per `agents/{repo}/webhooks` Redis keys).

Agent instances share the same `GITHUB_WEBHOOK_SECRET` as production — the
fanout layer re-signs to maintain HMAC validity to those receivers.

## Failure modes

- HMAC mismatch — middleware rejects with `401` before reaching the handler.
- Fanout failure — logged but handler still returns `202` to suppress redelivery.
- Microsoft Graph subscription validation request (POST with `validationToken`) — handled inline by the route, no HMAC.

## Related

- [GitHub webhook](../api/webhook-github.md)
- [Linear webhook](../api/webhook-linear.md)
- [PR comment reviewer flow](flows/pr-comment-reviewer.md)
- [Merge cleanup flow](flows/merge-cleanup.md)

[app]: ../../src/neura/server/app.py
[hmac]: ../../src/neura/server/middleware.py#L154
[fanout]: ../../src/neura/server/webhook_fanout.py

