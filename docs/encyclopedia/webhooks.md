---
doc_id: encyclopedia.webhooks
title: "Webhooks — Glossary"
section: encyclopedia
type: concept
doc_kind: encyclopedia_concept
status: current
sync_mode: manual
owners:
- team: platform
created_at: '2026-05-23'
last_updated: '2026-05-23'
last_reviewed_at: '2026-05-23'
review_due_at: '2026-06-23'
review_cadence: 90d
human_summary: "Glossary for webhooks — adapter, HMAC signature, fanout, idempotency, replay protection."
machine_summary: "Defines webhook adapter, HMAC signature header (x-hub-signature-256, linear-signature), Microsoft Graph clientState, fanout, idempotency key (source, source_event_id), replay protection, source IP allowlist."
source_of_truth: markdown_frontmatter
generated_from: null
audiences:
- engineer
- agent
- operator
systems:
- webhooks
- server
related_docs:
  implements: []
  depends_on: []
  governed_by:
  - decisions.0016-github-app-auth-model
  verified_by: []
  supersedes: []
  superseded_by: []
  related_to:
  - architecture.webhook-fanout
  - architecture.flow-runner
disclosure_group: reference
source_paths:
  md: docs/encyclopedia/webhooks.md
  html: docs/encyclopedia/webhooks.html
metadata_quality:
  state: human_reviewed
  inferred_from: []
  review_required_fields: []
changelog:
- date: '2026-05-23'
  author: docs-overhaul-architecture-author
  change_type: updated
  summary: Filled body content during Phase 2 PR3 of the docs overhaul (project 012).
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

# Webhooks — Glossary

> **Companion HTML:** [webhooks.html](webhooks.html)

Glossary for the webhook subsystem. Code lives in
[`src/neura/server/adapters/`][adapters],
[`src/neura/server/app.py`][app] (routes), and
[`src/neura/server/webhook_fanout.py`][fanout]. Architecture:
[`webhook-fanout.md`](../architecture/webhook-fanout.md).

## Webhook adapter

A per-source module under [`server/adapters/`][adapters] with
`parse_<source>_event(payload, headers) → NormalizedEvent` and
`build_<source>_ingest_event(...)` for the durability path. Five adapters
ship: GitHub, Linear, Slack, Teams, Outlook (calendar + mailbox).

## HMAC signature

A SHA-256 keyed hash of the raw body, sent in a header by the upstream
source. Neura's `HMACMiddleware` recomputes and compares. GitHub uses
`x-hub-signature-256`; Linear uses `linear-signature`. Mismatch → 403
before any parsing.

## Microsoft Graph clientState

The opaque token Teams + Outlook notifications carry instead of HMAC.
Verified by `_verify_microsoft_graph_client_state` against the value
Neura stored at subscription creation.

## Fanout

The parallel forwarding step in
[`webhook_fanout.py`][fanout]. Reads
`/tmp/neura-agents/port-registry.json` for active agent worktrees,
matches their subscription against `(source, event_type)`, re-signs the
payload with the same secret, and POSTs to each.

## Re-signing

When fanout forwards a GitHub event, it computes a new HMAC over the
same body with the same secret so the target agent's middleware
accepts it. See `resign_github_payload`.

## Idempotency key

The `(source, source_event_id)` pair stored on
`ingest_events.idempotency_key` (UNIQUE). Re-deliveries of the same
event are rejected at insert time so the materializer never runs twice
on the same payload.

## Replay protection

The combination of (a) idempotency key, (b) `source_event_ts` carried
on every adapter event, and (c) the GitHub IP allowlist. Together they
prevent both intentional replays from an attacker and accidental
re-deliveries from the source after retry.

## Source IP allowlist

`IPAllowlistMiddleware` restricts `POST /webhook/github` to GitHub's
known IPv4/IPv6 CIDRs plus any custom CIDRs in `ALLOWED_IPS`. Other
webhook paths are not IP-restricted — they rely on HMAC alone.

## Port registry

`/tmp/neura-agents/port-registry.json` — the per-slot agent worktree
port map. Each running agent writes its port; fanout reads to know
where to forward.

## Webhook subscription

`/tmp/neura-agents/<slot>/webhook-subscription.json` per slot, listing
which `(source, event_type)` pairs that agent wants forwarded.
Disabled subscriptions are skipped.

## Failure modes

- **HMAC mismatch → 403.** Source retries. If the secret was rotated,
  set both old + new in `HMACMiddleware`.
- **IP outside allowlist → 403.** GitHub publishes IP changes at
  `api.github.com/meta`; keep `GITHUB_WEBHOOK_CIDRS` fresh.
- **Idempotency collision.** Duplicate insert rejected — desired
  behavior; logged.
- **Stale port registry.** Killed worktree leaves entry; fanout retries
  once then logs. Agent's startup hook rewrites the registry.

## References

- Architecture: [`../architecture/webhook-fanout.md`](../architecture/webhook-fanout.md)
- Flow runner: [`../architecture/flow-runner.md`](../architecture/flow-runner.md)

[adapters]: ../../src/neura/server/adapters/
[app]: ../../src/neura/server/app.py
[fanout]: ../../src/neura/server/webhook_fanout.py
