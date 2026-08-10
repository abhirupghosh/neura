---
doc_id: decisions.0028-website-inquiry-ingest
title: "0028. Website Inquiry Ingest — Neura Is the Store of Record"
section: decisions
type: adr
doc_kind: adr_madr
status: accepted
sync_mode: manual
owners:
- team: platform
created_at: '2026-08-09'
last_updated: '2026-08-09'
last_reviewed_at: '2026-08-09'
review_due_at: '2026-11-07'
review_cadence: 90d
human_summary: Marketing-site demo and contact form submissions are posted to an HMAC-signed webhook on neura-api and stored in a plain website_inquiries table on the main app database. Neura, not the website, is the system of record for a lead — the website only treats a submission as durable once Neura returns 202 after commit, and falls back to a Slack rescue message otherwise. Idempotency is a website-generated requestId with a UNIQUE constraint and INSERT ... ON CONFLICT DO NOTHING, so a rescue retry cannot duplicate a lead. A deferred, config-gated arq job attaches a bounded PostHog interaction snapshot 30 minutes later. Alternatives rejected - storing first in the website's own Neon database and forwarding (two stores of record, reconciliation burden), and reusing the sales event store (no idempotency key, redaction destroys posthogSessionId, pseudo-runs break GET /api/sales/runs).
machine_summary: "ADR for project 030. POST /webhook/website-inquiry, include_in_schema=False, no bearer auth; header x-neura-signature: sha256=<hex HMAC-SHA256 over raw body> against WEBSITE_INQUIRY_INGEST_SECRET; feature flag WEBSITE_INQUIRIES_ENABLED (default False) evaluated before signature verification; 503 when flag off or secret empty, 401 on missing/bad signature, 422 on schemaVersion != 1 or unknown formType or length-bound violation, 413 over 64 KB, 202 {accepted, deduped, id} after commit. Storage: Alembic 068_website_inquiries creates public.website_inquiries(id uuid pk, request_id uuid unique, form_type text check demo|contact, name, work_email, company, systems, topic, message, context jsonb, submitted_at timestamptz, received_at timestamptz default now(), posthog_snapshot jsonb, posthog_snapshot_at timestamptz, processing_status text check pending|snapshot_done|snapshot_skipped|snapshot_failed, created_at timestamptz) on the main app DB (ADR-0027), not the telemetry Timescale substrate. Repository json.dumps + NUL/lone-surrogate sanitizes the context dict before binding (no asyncpg JSONB codec on this pool). Enrichment: arq cron process_website_inquiry_snapshots on the quarter hour, 30-minute settle window, PostHog HogQL via POST /api/projects/{id}/query/ with named queries, keyset pagination on timestamp, placeholders not interpolation, explicit date_from=-90d on session-recording lookups; quiet no-op when POSTHOG_PERSONAL_API_KEY is empty. Table is pre-tenant: no tenant_id, no RLS."
source_of_truth: markdown_frontmatter
generated_from: null
audiences:
- engineer
- agent
- reviewer
systems:
- api
- webhooks
- database
- integrations
related_docs:
  implements: []
  depends_on:
  - decisions.0027-unify-postgres-databases
  governed_by: []
  verified_by: []
  supersedes: []
  superseded_by: []
  related_to:
  - projects.030-website-inquiries
  - api.webhook-website-inquiry
  - reference.webhooks
  - architecture.deployment
disclosure_group: decisions
source_paths:
  md: docs/decisions/0028-website-inquiry-ingest.md
  html: docs/decisions/0028-website-inquiry-ingest.html
metadata_quality:
  state: human_reviewed
  inferred_from: []
  review_required_fields: []
changelog:
- date: '2026-08-09'
  author: website-inquiry-ingest
  change_type: created
  summary: ADR authored alongside the project 030 implementation (migration 068, POST /webhook/website-inquiry, PostHog snapshot job).
  content_changed: true
  reviewers: []
  related_pr: null
order: 280
summary: Architecture decision — marketing-site leads are HMAC-posted to neura-api and stored in a plain website_inquiries table on the main app DB. Neura is the store of record; the website's Slack rescue is the fallback.
---

# 0028. Website Inquiry Ingest — Neura Is the Store of Record

> **Companion HTML:** [0028-website-inquiry-ingest.html](0028-website-inquiry-ingest.html)

- Status: accepted
- Decision date: 2026-08-09
- Deciders: @abhirup
- Shipped surface: `src/neura/server/api_website_inquiries.py`, `src/neura/db/repositories/website_inquiry_repo.py`, `src/neura/db/migrations/versions/068_website_inquiries.py`, `src/neura/integrations/posthog/client.py`, `src/neura/queue/jobs/website_inquiry_snapshots.py`

## Context and Problem Statement

The abhirupghosh.com marketing site has two lead-capture forms — "book a demo" and
"contact us". Until now a submission had nowhere durable to land: the site is a
static Next.js app on Vercel with no database of its own on the request path,
so a submission was, at best, a Slack message. Slack is a notification channel,
not a store: it has no idempotency, no query surface, no retention guarantee we
control, and no join to anything else we know about the visitor.

A lead is the highest-value event the marketing site produces. Losing one is
strictly worse than any other failure mode on that site. So the question is not
"where is it convenient to put this" but **which system is accountable for the
lead surviving**, and how the sender knows whether it did.

Two further constraints shaped the answer:

1. **The sender must be able to retry.** Any network path fails sometimes. If a
   retry can duplicate a lead, sales sees the same person twice and the retry
   becomes a thing people are afraid to do — which means, in practice, leads get
   dropped instead.
2. **The lead is worth more with context than without.** The site already runs
   PostHog; a submission carries a `posthogDistinctId` and `posthogSessionId`.
   Knowing which pages someone read before filling the form is the difference
   between a cold call and a warm one. But PostHog is a third-party, rate-limited,
   team-shared dependency with a data retention window — it can inform the record
   but must not be part of it.

## Decision

1. **Neura is the system of record for a website inquiry.** The website POSTs to
   `POST /webhook/website-inquiry` on `neura-api` and treats a 2xx — and only a
   2xx — as "this lead is stored". On anything else it falls back to its Slack
   rescue path so a human still sees the lead.

2. **The 202 is emitted after commit, never before.** There is no queue-and-ack
   in v1. The response body is
   `{"accepted": true, "deduped": <bool>, "id": "<row uuid>"}` and it is only
   produced once the row exists. A "we'll get to it" ack would make the
   durability signal a lie.

3. **HMAC over the raw body is the credential.** Header
   `x-neura-signature: sha256=<hex>` verified against
   `WEBSITE_INQUIRY_INGEST_SECRET` with `hmac.compare_digest`, exactly mirroring
   `POST /automations/tick`. `WEBSITE_INQUIRIES_ENABLED` (default `False`) is
   checked **before** signature verification, so a deployment with the feature
   off never does crypto work on unauthenticated input. **An unconfigured secret
   is a 503, not a bypass** — this route never fails open, because failing open
   would mean accepting unauthenticated writes into the lead table.

4. **Idempotency is the sender's `requestId`, enforced by the database.**
   `request_id uuid NOT NULL UNIQUE` plus
   `INSERT ... ON CONFLICT (request_id) DO NOTHING RETURNING id`; on conflict we
   re-select and answer `deduped: true` with the *same* id. A rescue retry is
   therefore free — from the lead's point of view, indistinguishable from a clean
   first delivery.

5. **A plain table on the main app database, not the telemetry substrate.**
   Migration `068_website_inquiries` creates `public.website_inquiries` on the
   OLTP database that ADR-0027 unified. This is business state joined to the rest
   of the app, not a time-series fact; the Timescale instance is the wrong home
   for it.

6. **`context` is client-controlled and treated as such.** The router allowlists
   a fixed key set (`pagePath`, `pageUrl`, `referrer`, `attribution.utm_*`,
   `gclid`, the three PostHog fields), drops everything else, bounds every value,
   and caps the serialized object at 16 KB. The repository then `json.dumps`es
   it before binding — the main pool registers no asyncpg JSONB codec, so a bare
   dict raises `DataError` (the c125530f regression).

7. **Characters Postgres cannot store are dropped, not rejected.** U+0000 and
   unpaired UTF-16 surrogates are stripped from *every* string in the payload —
   the `text` columns as well as `context` — before validation and again at the
   bind boundary (`neura.db.pg_text.sanitize_pg_text`). Postgres rejects a NUL
   in `text` as `22021`, and a lone surrogate has no UTF-8 encoding, so asyncpg
   raises client-side; both would be a 500 on the store-of-record route. The
   sanitization runs *before* pydantic because pydantic rejects a lone surrogate
   and echoes it into the error detail, which then makes the 422 response fail
   to render. A truncation that splits an emoji is a normal thing for a browser
   form to do; losing the lead over it is not acceptable, so the unpaired half
   is silently discarded and the submission is accepted. Same failure class as
   NEURA-653 / NEURA-654, with NEURA-658's lesson (sanitize the decoded object, never
   the encoded text) carried over.

8. **PostHog enrichment is deferred, bounded, and config-gated.** An arq cron job
   runs on the quarter hour and, for rows older than 30 minutes (recordings need
   time to land), attaches a bounded interaction snapshot to `posthog_snapshot`.
   `processing_status` tracks the outcome (`pending` → `snapshot_done` /
   `snapshot_skipped` / `snapshot_failed`). An empty
   `POSTHOG_PERSONAL_API_KEY` makes the job a quiet no-op that leaves rows
   `pending`, so enabling the key later back-fills rather than finding every row
   already burnt.

9. **`snapshot_failed` is reserved for failures that are about the row.** The
   sweep only ever re-selects `pending`, so a terminal status is a one-way door
   out of enrichment. A rate limit, an auth failure, a PostHog 5xx, or a
   transport error says nothing about the inquiry and would hit every row in the
   batch identically — those stop the tick and leave rows `pending`. Only a
   non-auth 4xx or a bad token value marks `snapshot_failed`. The cost is that a
   sustained outage retries forever; that is the right direction to fail,
   because a stuck `pending` row is recovered by fixing the outage and a
   wrongly-terminal row is recovered only by hand-written SQL.

10. **No side effects beyond the DB write in v1.** Neura does not post to Slack,
   does not emit a sales event, and does not trigger enrichment. The website owns
   its own Slack rescue; adding a second notifier here would produce duplicate
   pings on the exact path where duplicates are most confusing.

## Consequences

**Positive**

- A lead has one accountable owner, one query surface, and one retention policy.
- Retry is safe by construction, so the website's rescue path can be aggressive.
- The lead arrives joinable: `context` carries attribution and PostHog ids on
  day one, even before the snapshot job is switched on.
- The endpoint ships dormant. Flag off ⇒ 503; secret empty ⇒ 503. Turning it on
  is a config change, not a deploy.

**Negative / accepted risks**

- **Marketing-form durability now depends on `neura-api` uptime.** Previously the
  form's worst case was "no Slack message"; now it is "the store of record is
  unreachable". Mitigation: the website's Slack rescue fires on any non-2xx, so
  an outage degrades to the old behaviour rather than to silence. This is an
  accepted coupling, not an unnoticed one.
- **The PostHog snapshot is a decaying, rate-limited, team-shared dependency.**
  Retention windows expire, the personal API key is shared across the team, and
  the query API is rate-limited per project. A snapshot is therefore *best
  effort* and explicitly not part of the record: `snapshot_failed` is a normal
  terminal state and nothing downstream may require a snapshot to exist.
- **Identified-events pricing ratchet accepted.** Querying person-level events
  keeps these visitors on the identified-events side of PostHog's billing model.
  The volume is a marketing form's worth of leads, and the alternative — an
  anonymous-only view — would not answer the question the snapshot exists to
  answer.
- **`/webhook/*` is rate-limited per client IP at 60 requests / 60 seconds**, and
  all website traffic arrives from a handful of Vercel egress IPs. That is
  comfortable for a marketing form and fatal for a replay or backfill: any
  bulk re-delivery must throttle below the shared budget.
- **The context allowlist is a maintenance point.** A new telemetry key on the
  website is silently dropped until Neura's allowlist learns it. That is the
  intended trade — silent drop beats unreviewed client JSON in a JSONB column —
  but it will surprise someone once.

## Alternatives considered

- **Store first in the website's own Neon database, then forward to Neura.**
  Gives the website a local durability guarantee with no cross-service
  dependency on the submit path. Rejected: it creates two stores of record for
  the same object and a reconciliation problem nobody owns. "Which one is
  right?" has no good answer at 2am, and the forwarding job becomes a second
  place a lead can be lost — with the added cruelty that the loss is invisible
  because the website already said yes.

- **Reuse the sales event store as the record.** Superficially attractive: it
  already exists, already has a UI, already models "a thing that happened to a
  prospect". Rejected on three concrete grounds. (a) It has **no idempotency
  key**, so a rescue retry duplicates the lead — which is the single property
  this design must have. (b) Its **redaction pass destroys `posthogSessionId`**,
  which is precisely the field that makes the PostHog snapshot possible. (c) It
  would require synthesising **pseudo-runs** to hang the event off, and those
  pseudo-runs break `GET /api/sales/runs` for every existing consumer.

- **Slack-only, as before.** Zero new infrastructure. Rejected: it is not a
  store. No idempotency, no query, no retention control, no join. It remains the
  right *rescue*, which is how it is used.

## Open questions

- **Tenant scoping.** `website_inquiries` is pre-tenant in v1: no `tenant_id`
  column, no RLS policy, org-global. This is coherent while there is exactly one
  marketing site and one tenant, and it is the shape multi-tenancy (ADR-0005)
  will have to retrofit. Adding the column later is cheap; adding it now with no
  populated value and no policy would be theatre.
- **Hookdeck routing.** Project 028's gateway is not in front of this endpoint
  yet. When it lands, the delivery path changes but the contract does not.
- **Auto-enrichment.** Whether a stored inquiry should automatically trigger the
  sales enrichment pipeline is deliberately out of scope for v1.

## Related

- [Project 030 spec](../projects/030-website-inquiries/spec.md)
- [API reference — POST /webhook/website-inquiry](../api/webhook-website-inquiry.md)
- [ADR-0027 — Unify the Postgres databases](0027-unify-postgres-databases.md)
- [Webhooks reference](../reference/webhooks.md)
