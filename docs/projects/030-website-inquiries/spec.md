---
doc_id: projects.030-website-inquiries
title: "030 — Website Inquiries"
section: projects
type: spec
doc_kind: project_spec
status: draft
sync_mode: manual
owners:
- team: platform
created_at: '2026-08-09'
last_updated: '2026-08-10'
last_reviewed_at: '2026-08-09'
review_due_at: '2026-09-08'
review_cadence: 30d
human_summary: Marketing-site lead ingest. The abhirupghosh.com demo and contact forms POST an HMAC-signed contract-v1 envelope to POST /webhook/website-inquiry on neura-api; Neura commits the row and only then answers 202, which is the website's durability signal. Idempotency is the sender's requestId with a UNIQUE constraint, so the website's rescue retry cannot duplicate a lead. A deferred, config-gated arq cron job attaches a bounded PostHog interaction snapshot 30 minutes after arrival. A bearer-auth read surface (GET /api/website-inquiries and /{id}) backs an /inquiries dashboard page that lists leads with their PostHog replay and person links. v1 deliberately does nothing else — no Slack from Neura, no sales-store emission, no enrichment trigger, no Hookdeck routing.
machine_summary: "Project 030. Surface: POST /webhook/website-inquiry (src/neura/server/api_website_inquiries.py, include_in_schema=False, no bearer auth, HMAC via x-neura-signature and WEBSITE_INQUIRY_INGEST_SECRET, gated by WEBSITE_INQUIRIES_ENABLED default False). Storage: Alembic 068_website_inquiries -> public.website_inquiries on the main app DB, plus 069_inquiries_received_at (file 069_website_inquiries_received_at.py; id shortened because alembic_version.version_num is varchar(32)) adding ix_website_inquiries_received_at on (received_at DESC, id DESC); model src/neura/db/models/website_inquiry.py; repository src/neura/db/repositories/website_inquiry_repo.py (INSERT ... ON CONFLICT (request_id) DO NOTHING RETURNING id, json.dumps + NUL/lone-surrogate sanitization before binding). Wiring: AppContext.website_inquiry_repo in src/neura/bootstrap.py against db_pool; router included in src/neura/main.py. Enrichment: src/neura/integrations/posthog/client.py + src/neura/queue/jobs/website_inquiry_snapshots.py, arq cron minute={0,15,30,45}, 30-minute settle window, processing_status pending|snapshot_done|snapshot_skipped|snapshot_failed. Config: WEBSITE_INQUIRIES_ENABLED, WEBSITE_INQUIRY_INGEST_SECRET, POSTHOG_PERSONAL_API_KEY, POSTHOG_PROJECT_ID, POSTHOG_API_HOST. Read surface: website_inquiries_router (same module) at /api/website-inquiries, router-level rate_limit_dependency + api_auth_dependency; GET / -> {inquiries, total, limit, offset, next_offset} with limit<=200, offset<=1_000_000 (int8 overflow guard), status, form_type; the list query selects an explicit column set with (posthog_snapshot IS NOT NULL) AS has_snapshot rather than SELECT *, so the snapshot blob never crosses the wire for a table view; GET /{id} -> full row incl. context + posthog_snapshot; posthog_replay_url / posthog_person_url derived server-side from POSTHOG_API_HOST + POSTHOG_PROJECT_ID, context.posthogReplayUrl ignored outright (posthog-js writes the phc_ write key where the UI wants the numeric project id); has_session_recording: bool | None on both the list item and the detail, derived from posthog_snapshot.hasSessionRecording and computed in SQL on the list path via CASE jsonb_typeof(posthog_snapshot -> 'hasSessionRecording') WHEN 'boolean' THEN (posthog_snapshot ->> 'hasSessionRecording')::boolean END, null = not determined yet (30-minute settle window); the UI renders link / muted 'No recording' / provisional link off it via replayLinkState() in frontend/src/lib/api/website-inquiries.ts. UI: frontend/src/app/(dashboard)/inquiries/page.tsx + frontend/src/components/inquiries/{InquiriesTable,InquiryDetailPanel}.tsx + frontend/src/lib/api/website-inquiries.ts, nav entry in frontend/src/components/sidebar.tsx. Tests: tests/test_website_inquiries_ingest.py, tests/test_website_inquiries_read.py, tests/db/test_website_inquiry_repo.py, tests/db/test_website_inquiry_migration.py, tests/db/test_pg_text.py, tests/test_posthog_client.py, tests/test_website_inquiry_snapshots.py, frontend/src/lib/api/__tests__/website-inquiries.test.ts, fixture tests/fixtures/website_inquiry_v1.json."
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
  - decisions.0028-website-inquiry-ingest
  governed_by:
  - decisions.0027-unify-postgres-databases
  verified_by: []
  supersedes: []
  superseded_by: []
  related_to:
  - api.webhook-website-inquiry
  - api.website-inquiries
  - reference.webhooks
  - projects.028-hookdeck-gateway-and-dev-console
disclosure_group: overview
source_paths:
  md: docs/projects/030-website-inquiries/spec.md
  html: docs/projects/030-website-inquiries/spec.html
metadata_quality:
  state: human_reviewed
  inferred_from: []
  review_required_fields: []
changelog:
- date: '2026-08-10'
  author: website-inquiries-ui
  change_type: updated
  summary: has_session_recording added to the read surface and the UI's three-state
    replay affordance. PostHog mints a session id for every visitor whether or not
    it records the session, so a well-formed replay link could still land on
    "Recording not found" — which read as a broken feature.
  content_changed: true
  reviewers: []
  related_pr: null
- date: '2026-08-10'
  author: website-inquiries-ui
  change_type: updated
  summary: Read surface delivered — the "no contact page in the dashboard" non-goal
    was overtaken when the owner asked for one. Documents GET /api/website-inquiries
    (+ detail), the /inquiries page, migration 069's list index, and the Next
    proxy's session gate.
  content_changed: true
  reviewers: []
  related_pr: null
- date: '2026-08-09'
  author: website-inquiry-ingest
  change_type: created
  summary: Spec authored alongside the v1 implementation (migration 068, ingest route, PostHog snapshot job).
  content_changed: true
  reviewers: []
  related_pr: null
order: 30
summary: Marketing-site lead ingest — HMAC webhook into a plain website_inquiries table on the main app DB, requestId idempotency, deferred PostHog snapshot. Neura is the store of record.
---

# 030 — Website Inquiries

> **Companion HTML:** [spec.html](spec.html)
> **Governing ADR:** [0028 — Website inquiry ingest](../../decisions/0028-website-inquiry-ingest.md)
> **API reference:** [POST /webhook/website-inquiry](../../api/webhook-website-inquiry.md)

## Problem

The abhirupghosh.com marketing site captures demo and contact requests and has
nowhere durable to put them. A lead is the most valuable thing that site
produces and the only one with no store of record.

## Goal

One accountable owner for a website lead, with a durability signal the sender
can act on, and enough context attached that the lead is worth acting on.

## Lifecycle

1. **Submit.** A visitor completes the demo or contact form. The website builds a
   contract-v1 envelope — `schemaVersion`, `event`, `requestId` (uuid v4,
   top-level only), `submittedAt` (generated at *send* time), and an `inquiry`
   object carrying the form fields plus a `context` block with page path,
   referrer, UTM attribution, and the PostHog distinct/session ids.

2. **Sign and POST.** `x-neura-signature: sha256=<hex HMAC-SHA256 over the
   raw body>` using the shared `WEBSITE_INQUIRY_INGEST_SECRET`, to
   `POST /webhook/website-inquiry`.

3. **Verify.** Neura checks `WEBSITE_INQUIRIES_ENABLED` **first** (503 when off),
   then the secret (503 when unconfigured — never fail open), then the header
   (401 when missing), then reads the body through a bounded reader (413 over
   64 KB), then the signature (401 on mismatch). The size cap precedes the
   digest deliberately: hashing an unbounded flood to discover we did not want
   it is the wrong order. The comparison runs on `bytes` — two non-ASCII `str`
   operands make `hmac.compare_digest` raise `TypeError`, which would turn a
   junk header into a 500.

4. **Sanitize characters.** Every string in the decoded payload is stripped of
   U+0000 and unpaired UTF-16 surrogates before validation. Postgres can store
   neither, and the website's client-side `.slice(0, 4000)` can split an emoji
   and leave a lone half — so this must be a silent repair, not a rejection.
   Doing it *before* pydantic also matters: pydantic rejects a lone surrogate
   and echoes it into the error detail, which then makes the 422 response fail
   to render at all.

5. **Validate.** `schemaVersion` must be `1` and `formType` must be `demo` or
   `contact`; field length bounds are enforced at the pydantic edge. Anything
   else is a 422.

6. **Sanitize `context`.** It is client-controlled: the router allowlists a
   fixed key set, drops the rest, bounds every value, and caps the serialized
   object at 16 KB. The repository re-sanitizes and `json.dumps`es the dict —
   and the free-text columns — before binding.

7. **Commit, then answer.** `INSERT ... ON CONFLICT (request_id) DO NOTHING
   RETURNING id`. Fresh insert ⇒ `202 {"accepted": true, "deduped": false, "id": …}`.
   Conflict ⇒ re-select and `202 {"accepted": true, "deduped": true, "id": …}`
   with the *same* id. The 202 is emitted **after** the write, because the
   website reads it as "durably stored".

8. **Rescue.** Any non-2xx ⇒ the website posts the lead to Slack itself and may
   retry. Retries are safe: the `requestId` is stable across them.

9. **Enrich (deferred).** An arq cron job on the quarter hour picks up rows older
   than 30 minutes with `processing_status='pending'`, pulls the visitor's
   PostHog events plus the submitting session in full, and writes
   `posthog_snapshot` / `posthog_snapshot_at` / `processing_status`. The delay
   exists because session recordings and the tail of a visit's events are not
   queryable the instant the visit ends.

   Failures are classified, because the sweep only re-selects `pending` and a
   terminal status is a one-way door:

   | Failure | Row | Batch |
   |---|---|---|
   | 429 rate limit | stays `pending` | stop tick |
   | auth error (bad/rotated key) | stays `pending` | stop tick |
   | PostHog 5xx or transport error | stays `pending` | stop tick |
   | other 4xx | `snapshot_failed` | continue |
   | bad token value | `snapshot_failed` | continue |

   Only the last two are properties of the row itself. The trade-off is that a
   sustained outage retries indefinitely — bounded to one query plus at most
   `DEFAULT_BATCH_LIMIT` rows per tick, and preferable to a PostHog incident
   permanently destroying enrichment for every lead in the queue.

## Data model

`public.website_inquiries` (main app DB — see [ADR-0027](../../decisions/0027-unify-postgres-databases.md);
**not** the telemetry Timescale substrate), created by Alembic
`068_website_inquiries`:

| Column | Type | Notes |
|---|---|---|
| `id` | `uuid` PK | `gen_random_uuid()` |
| `request_id` | `uuid` NOT NULL UNIQUE | sender-generated idempotency key |
| `form_type` | `text` NOT NULL | CHECK `demo` \| `contact` |
| `name` / `work_email` / `company` | `text` NOT NULL | bounded 200 / 254 / 200 at the edge |
| `systems` / `topic` / `message` | `text` NULL | demo carries `systems`, contact carries `message` |
| `context` | `jsonb` NOT NULL `'{}'` | allowlisted, bounded, sanitized |
| `submitted_at` | `timestamptz` NULL | **advisory** — stamped by the sender at send time |
| `received_at` | `timestamptz` NOT NULL `now()` | **authoritative** arrival time |
| `posthog_snapshot` / `posthog_snapshot_at` | `jsonb` / `timestamptz` NULL | written by the snapshot job |
| `processing_status` | `text` NOT NULL `'pending'` | CHECK `pending` \| `snapshot_done` \| `snapshot_skipped` \| `snapshot_failed` |
| `created_at` | `timestamptz` NOT NULL `now()` | |

Indexes: `ix_website_inquiries_created_at (created_at DESC)`,
`ix_website_inquiries_processing_status (processing_status)`, and —
added by `069_website_inquiries_received_at` — `ix_website_inquiries_received_at
(received_at DESC, id DESC)`, which is the key pair the list endpoint orders by
and whose leading column serves the snapshot sweep's range filter. `068`'s
`created_at` index turned out to match nothing anyone queries; it is left in
place (both columns are `now()` at insert, so it is redundant rather than
wrong) but the read path uses the `received_at` one.

`submittedAt` and `received_at` disagree on purpose. A rescue retry produces a
*later* `submittedAt` for the same lead, so `submittedAt` can only ever be a
hint about the sender's clock; `received_at` is what ordering and SLAs are
measured against.

## Surface

| Concern | Where |
|---|---|
| Route | `src/neura/server/api_website_inquiries.py` |
| Migrations | `068_website_inquiries.py` (table), `069_website_inquiries_received_at.py` (list index) |
| Model | `src/neura/db/models/website_inquiry.py` |
| Repository | `src/neura/db/repositories/website_inquiry_repo.py` |
| Bootstrap wiring | `AppContext.website_inquiry_repo` (main `db_pool`) |
| PostHog client | `src/neura/integrations/posthog/client.py` |
| Snapshot job | `src/neura/queue/jobs/website_inquiry_snapshots.py` |
| Read API | `website_inquiries_router` in `src/neura/server/api_website_inquiries.py` |
| Dashboard page | `frontend/src/app/(dashboard)/inquiries/page.tsx` |
| Dashboard client | `frontend/src/lib/api/website-inquiries.ts` |
| Proxy auth gate | `frontend/src/app/api/proxy/[...path]/route.ts` |

## Reading inquiries

The v1 spec listed "no contact page in the Neura dashboard" as a non-goal on the
grounds that nobody had asked to read the rows yet. The owner asked on
2026-08-10, so the read surface is now part of the project.

### API

Two bearer-auth routes on `website_inquiries_router`, mounted alongside the
public ingest sink in the same module (the two-router shape
`api_automations.py` uses for its public tick + authed management surface).
Auth is a **router-level** dependency pair (`rate_limit_dependency` +
`api_auth_dependency`), so no route on this prefix can be added
unauthenticated by omission.

| Method | Path | Returns |
|---|---|---|
| `GET` | `/api/website-inquiries` | `{inquiries, total, limit, offset, next_offset}` |
| `GET` | `/api/website-inquiries/{id}` | the full row, incl. `context` + `posthog_snapshot` |

`limit` defaults to 50 and caps at 200; `offset` caps at 1,000,000 (a crash
guard, not a business rule — `ge=0` alone lets `?offset=2**63` through pydantic
and asyncpg's int8 codec then raises `OverflowError`, which nothing catches).
`status` and `form_type` filter, and an unknown `status` is a 422 rather than an
empty page — an empty page reads as "no leads", which is a lie worth avoiding.
Ordering is `received_at DESC, id DESC`, served as an index-only scan by
`ix_website_inquiries_received_at`; the `id` tiebreak keeps offset pages from
repeating or skipping rows that share a timestamp.

The list query names its columns and asks the database for
`(posthog_snapshot IS NOT NULL) AS has_snapshot` and the tri-state
`has_session_recording` instead of selecting the blob. `posthog_snapshot` runs
to hundreds of events (~150-250 KB is ordinary), so `SELECT *` at `limit=200`
would move tens of megabytes and `json.loads` every row to compute two scalars.
The detail route still selects everything — it is the one place the snapshot is
rendered.

**Reads are gated at the Next proxy, not only at FastAPI.** `/api/proxy/*`
attaches the shared `API_AUTH_TOKEN`, so anything it forwards is already
trusted by the backend; the proxy therefore requires a valid Better Auth
session and 401s before contacting the backend. The sole exception is the OAuth
*callback* path, which is a provider redirect carrying no PII.

**Offset, not a cursor** — a deliberate divergence from the house style. The
other list endpoints (`/api/telemetry/sessions`, `/api/github/prs`) use an
opaque cursor and expose no total. A lead table wants "137 inquiries" and page
math, and a marketing form's volume makes the filtered `COUNT(*)` cheap.
`next_offset` is `null` on the last page so the UI's "Load more" consumes it
exactly like `next_cursor`.

`posthog_replay_url` and `posthog_person_url` are derived server-side, and the
client-supplied `context.posthogReplayUrl` is ignored outright — posthog-js
builds it with the `phc_` write key where the PostHog UI expects the numeric
project id, so every link derived from it was dead, and the value also ends up
in an `href` a salesperson clicks.

**A well-formed replay link can still point at nothing.** PostHog mints a
session id for every visitor whether or not it ever records that session
(sampling, ad blockers, bot-detected browsers), so a link built from a real
session id can resolve to "Recording not found" — normal PostHog behaviour, not
a fault in this pipeline. The snapshot job already resolves this into
`posthog_snapshot.hasSessionRecording`; the read surface exposes it as the
tri-state `has_session_recording` (`true` / `false` / `null` = not determined
yet, because the job runs on a 30-minute settle window). The UI renders three
states off it: a link, muted "No recording" text, or a link marked provisional.
`posthog_replay_url` is not suppressed when the flag is `false` — the UI needs
the URL for the positive case and the flag to decide — and `posthog_person_url`
stays unconditional because the person page resolves either way. Full contract:
[`docs/api/website-inquiries.md`](../../api/website-inquiries.md).

### Page

`/inquiries` (top-level under the `(dashboard)` route group), registered in
`GLOBAL_NAV_ITEMS` in `frontend/src/components/sidebar.tsx` next to Sales. The
nav is a flat list of top-level routes with no sub-nav mechanism, so a nested
`/sales/inquiries` would have had no way to appear in it.

A newest-first table (received, form type, name, company, work email, an
excerpt, a `processing_status` badge, and replay/person affordances shown only
when the ids exist) with a right-side `Sheet` for detail — full message, page context and
UTM attribution, and the pulled interaction set once `snapshot_done`. Paging is
"Load more" accumulating client-side pages, the shape `/transcripts` and
`/repos` use.

## Configuration

| Setting | Default | Effect |
|---|---|---|
| `WEBSITE_INQUIRIES_ENABLED` | `False` | Off ⇒ the route 503s before any HMAC work |
| `WEBSITE_INQUIRY_INGEST_SECRET` | `""` | Empty ⇒ 503. Never fail open |
| `POSTHOG_PERSONAL_API_KEY` | `""` | Empty ⇒ the snapshot job is a quiet no-op |
| `POSTHOG_PROJECT_ID` | `12345` | |
| `POSTHOG_API_HOST` | `https://us.posthog.com` | |

## Non-goals (v1)

- **No sales-store emission.** Inquiries are not written to the sales event store.
  See ADR-0028 §Alternatives for why that store is the wrong record for this.
- **No enrichment trigger.** Storing an inquiry does not kick off the sales
  enrichment pipeline.
- **No Hookdeck routing.** The endpoint is hit directly; project 028's gateway is
  not in front of it yet.
- **No Slack from Neura.** The website owns its own rescue message. A second
  notifier would double-ping exactly the path where duplicates confuse most.

## Operational notes

`/webhook/*` is rate-limited per client IP at **60 requests / 60 seconds**
(`RateLimitMiddleware`, `src/neura/server/middleware.py`), and all website
traffic arrives from a handful of Vercel egress IPs — so the whole site shares
one bucket. That is comfortable for a marketing form and fatal for a replay or
backfill: **any bulk re-delivery must throttle**.

`HMACMiddleware` runs on every `/webhook/*` request but only resolves a secret
for `/webhook/github`; this path falls through to the router untouched. That is
asserted against the assembled app in
`tests/test_website_inquiries_ingest.py::TestAssembledAppMiddleware`, not
assumed.

## Open questions

- **Tenant scoping.** The table is pre-tenant: no `tenant_id`, no RLS, org-global.
  Coherent for one marketing site and one tenant; it is what multi-tenancy
  ([ADR-0005](../../decisions/0005-postgres-with-rls-for-multitenancy.md)) will
  have to retrofit.
- **Hookdeck (project 028).** When the gateway fronts this endpoint the delivery
  path changes; the contract does not.
- **Auto-enrichment.** Should a stored inquiry automatically enter the sales
  enrichment pipeline, and if so on what signal?

## Related

- [ADR-0028 — Website inquiry ingest](../../decisions/0028-website-inquiry-ingest.md)
- [API reference — POST /webhook/website-inquiry](../../api/webhook-website-inquiry.md)
- [Webhooks reference](../../reference/webhooks.md)
