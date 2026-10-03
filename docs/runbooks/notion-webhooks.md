---
doc_id: runbooks.notion-webhooks
title: Runbook — Notion Webhooks through the Hookdeck Gateway
section: runbooks
type: runbook
doc_kind: runbook
status: draft
sync_mode: manual
owners:
- team: platform
created_at: '2026-08-04'
last_updated: '2026-08-04'
last_reviewed_at: '2026-08-04'
review_due_at: '2026-11-04'
review_cadence: 90d
human_summary: How Notion page events reach org-brain ingestion through Hookdeck — the one-time subscription
  activation dance (verification token capture via the request log), edge HMAC auth, secret handling,
  and troubleshooting.
machine_summary: Notion webhook runbook (project 028 phase 2). Notion UI-managed subscription -> Hookdeck
  source `notion` (WEBHOOK type, HMAC edge auth on X-Notion-Signature keyed by the verification_token)
  -> connection notion-prod -> /webhook/notion (x-hookdeck-signature trust root) -> ScopedNotionPageClient
  fetch via NOTION_TOKEN -> ingest queue. Activation via scripts/hookdeck_gateway.py provision / fish-token
  / provision --set-verification; NOTION_WEBHOOK_SECRET in Infisical prod.
source_of_truth: markdown_frontmatter
generated_from: null
audiences:
- engineer
- agent
- operator
systems:
- ops
- webhooks
related_docs:
  implements:
  - projects.028-hookdeck-gateway-and-dev-console.spec
  depends_on:
  - runbooks.hookdeck-preview-webhooks
  governed_by: []
  verified_by: []
  supersedes: []
  superseded_by: []
  related_to:
  - reference.webhooks
disclosure_group: procedure
source_paths:
  md: docs/runbooks/notion-webhooks.md
metadata_quality:
  state: needs_human_review
  inferred_from:
  - existing frontmatter
  - document body
  - git history
  review_required_fields:
  - owners
  - systems
  - related_docs
  - machine_summary
  - last_reviewed_at
changelog:
- date: '2026-08-04'
  author: claude-code
  change_type: created
  summary: Initial runbook for Notion through the Hookdeck gateway (project 028 phase 2).
  content_changed: true
  reviewers: []
  related_pr: null
- date: '2026-10-03'
  author: docs-metadata-backfill
  change_type: metadata_backfill
  summary: Completed frontmatter to the DocMetadata contract when the HTML twin registry was removed;
    metadata is inferred and needs human review.
  content_changed: false
  reviewers: []
  related_pr: '407'
---

# Runbook — Notion Webhooks through the Hookdeck Gateway

## Scope

Notion page events (`page.content_updated`, `page.properties_updated`) flow:

```
Notion → https://hkdk.events/<notion source>   (edge HMAC: X-Notion-Signature)
       → connection notion-prod
       → https://api.neura.abhirupghosh.com/webhook/notion   (trust root: x-hookdeck-signature)
       → background fetch of the page via NOTION_TOKEN (ScopedNotionPageClient)
       → org-brain ingest queue (NotionIngestionRunner)
```

Payloads are thin (event type + entity id); the handler re-fetches the page,
so events for pages the integration cannot see fail the fetch harmlessly.
Adding event types later (e.g. `page.created`, comments) is a checkbox in the
Notion subscription UI plus one entry in `NOTION_INGEST_EVENT_TYPES`
(`src/neura/server/app.py`) — subscriptions allow event changes at any time
without re-verification.

## Why Hookdeck is load-bearing here

- **Notion locks the webhook URL after verification** — changing it means
  delete + recreate + re-verify. Pointing the subscription at the permanent
  `hkdk.events` source URL means backend URL changes are a Hookdeck
  destination edit, never a Notion re-verification.
- **The one-time `verification_token` doubles as the permanent signing
  secret** for `X-Notion-Signature` (HMAC-SHA256 hex over the raw body,
  header value `sha256=<hex>`). It is shown once and cannot be re-fetched.
- **Hookdeck's HMAC edge auth accepts Notion's `sha256=` prefix** (verified
  empirically 2026-08-04: bare hex and prefixed both accepted, forgeries
  rejected 401 at the edge). The app therefore never checks Notion's
  signature — the Hookdeck gateway signature is the in-app trust root, and
  `/webhook/notion` returns 401 to non-gateway requests whenever
  `HOOKDECK_SIGNATURE_SECRET` is set.

## One-time activation

1. **Provision the topology** (idempotent):

   ```bash
   infisical run --env=prod -- python3 scripts/hookdeck_gateway.py provision
   ```

   Expected: `Created source notion (WEBHOOK)` (or `exists`) with its
   `https://hkdk.events/…` URL printed, and `Created notion-prod ->
   https://api.neura.abhirupghosh.com/webhook/notion`. The source starts
   **without** auth — the handshake POST arrives unsigned.

2. **Create the subscription** (Notion UI, workspace admin):
   `https://app.notion.com/developers/connections` → the internal
   integration that owns `NOTION_TOKEN` → **Webhooks** tab → **+ Create a
   subscription** → paste the source URL from step 1 → select
   `page.content_updated` and `page.properties_updated` → create.

3. **Capture the verification token.** Notion POSTs it once to the source:

   ```bash
   infisical run --env=prod -- python3 scripts/hookdeck_gateway.py fish-token --provider notion
   ```

   Expected: `Request req_…: verification_token = secret_…`. Fallback: the
   Hookdeck dashboard → Requests → select the POST → copy the body's
   `verification_token`. If nothing arrived, use **Resend token** in the
   Notion UI.

4. **Verify the subscription**: back in the Notion Webhooks tab, click the
   ⚠️ verify prompt and paste the token. The subscription flips to active
   and the URL is now locked.

5. **Store the token as the permanent secret** (never logged, never in git):

   ```bash
   infisical secrets set --env=prod NOTION_WEBHOOK_SECRET=<token>
   ```

6. **Apply edge auth** so Hookdeck rejects forgeries at the source:

   ```bash
   infisical run --env=prod -- python3 scripts/hookdeck_gateway.py provision --set-verification
   ```

   Expected: `Applied HMAC edge auth to notion`.

7. **Share content with the integration.** Events fire only for pages and
   databases shared with the integration (Notion page → ⋯ → Connections).

8. **Verify end to end**: edit a shared page → Hookdeck dashboard shows a
   `SUCCESSFUL` delivery on `notion-prod` → app logs show
   `Received Notion event` then `notion.webhook_page_ingested`.

## Operational notes

- **Notion event batching**: rapid edits collapse into one
  `page.content_updated` (typically <1 min delay); ordering is not
  guaranteed. The handler re-fetches current state, so ordering doesn't
  matter.
- **Retries**: Notion retries non-2xx up to 8 times over ~24h; the
  `notion-prod` connection additionally retries delivery (exponential ×5).
  Re-ingesting the same page is idempotent (stable event id + payload
  fingerprint dedupe in the ingest layer).
- **API budget**: webhook-triggered fetches share the integration's ~3 req/s
  Notion API budget with the manual-refresh path.
- **Previews**: `preview_fanout=False` for Notion in the registry — preview
  environments receive no Notion traffic.

## Troubleshooting

| Symptom | Cause | Recovery |
|---------|-------|----------|
| `fish-token` finds nothing | Handshake predates the source, or went to the wrong URL | **Resend token** in the Notion UI; confirm the subscription URL matches the printed source URL |
| Edge 401s on every delivery after step 6 | Wrong token in `NOTION_WEBHOOK_SECRET` | Re-run step 3 (or Resend token → re-verify), reset the secret, re-run step 6 |
| Deliveries succeed but nothing ingests | `NOTION_TOKEN` empty in prod, page not shared with the integration, or event type not in `NOTION_INGEST_EVENT_TYPES` | Check app logs for `notion.webhook_skipped` / `notion.webhook_ignored` / `notion.scoped_page_fetch_failed` |
| `/webhook/notion` returns 401 | Request not gateway-signed (direct POST) | Expected — only Hookdeck-signed deliveries may act |
| Need to change the webhook URL | Notion locks it post-verification | Don't — edit the Hookdeck destination instead; the source URL never changes |

## Escalation

SEV-3 (fix forward). Losing the `verification_token` entirely means deleting
and recreating the Notion subscription (steps 2–6) — annoying, not urgent;
deliveries queue on the Hookdeck side meanwhile.
