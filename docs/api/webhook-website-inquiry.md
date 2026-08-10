---
doc_id: api.webhook-website-inquiry
title: Website Inquiry Webhook — /webhook/website-inquiry
section: api
type: api-route
doc_kind: api_reference
status: current
sync_mode: manual
owners:
- team: platform
created_at: '2026-08-09'
last_updated: '2026-08-09'
last_reviewed_at: '2026-08-09'
review_due_at: '2026-11-07'
review_cadence: 90d
human_summary: 'Reference for POST /webhook/website-inquiry: HMAC-signed sink for the abhirupghosh.com demo and contact forms. Verifies x-neura-signature against WEBSITE_INQUIRY_INGEST_SECRET behind the WEBSITE_INQUIRIES_ENABLED flag, validates contract v1, allowlists the client-controlled context block, and commits a website_inquiries row before answering 202. Replays of the same requestId return the existing row id with deduped=true.'
machine_summary: "FastAPI POST /webhook/website-inquiry in src/neura/server/api_website_inquiries.py; include_in_schema=False, no bearer auth. Order: WEBSITE_INQUIRIES_ENABLED (503) -> WEBSITE_INQUIRY_INGEST_SECRET empty (503) -> x-neura-signature missing (401) -> bounded body read, Content-Length or running total > 64 KB (413, before the digest is computed) -> hmac.compare_digest over bytes, mismatch (401) -> malformed JSON (400) -> NUL and lone-surrogate sanitization of the decoded payload -> pydantic contract v1 (422 on schemaVersion != 1, unknown formType, length bounds) -> context allowlist + 16 KB cap -> INSERT ... ON CONFLICT (request_id) DO NOTHING RETURNING id -> 202 {accepted, deduped, id}. Rate limit: /webhook/* 60 req/60 s per client IP via RateLimitMiddleware. HMACMiddleware passes non-GitHub /webhook/* through."
source_of_truth: markdown_frontmatter
generated_from: null
audiences:
- engineer
- agent
systems:
- api
- webhooks
- integrations
related_docs:
  implements: []
  depends_on: []
  governed_by:
  - decisions.0028-website-inquiry-ingest
  verified_by: []
  supersedes: []
  superseded_by: []
  related_to:
  - reference.webhooks
  - api.webhook-github
  - projects.030-website-inquiries
disclosure_group: reference
source_paths:
  md: docs/api/webhook-website-inquiry.md
  html: docs/api/webhook-website-inquiry.html
metadata_quality:
  state: human_reviewed
  inferred_from: []
  review_required_fields: []
changelog:
- date: '2026-08-09'
  author: website-inquiry-ingest
  change_type: created
  summary: Authored alongside the project 030 v1 implementation.
  content_changed: true
  reviewers: []
  related_pr: null
---

# Website Inquiry Webhook — POST /webhook/website-inquiry

> **Companion HTML:** [webhook-website-inquiry.html](webhook-website-inquiry.html)

HMAC-signed sink for the abhirupghosh.com marketing forms. Neura is the **store of
record** for a lead: the website treats a 2xx from this route — and only a 2xx —
as "durably stored", and falls back to its own Slack rescue on anything else.
The 202 is therefore emitted after the row commits, never before.

## Mount

| Field | Value |
|---|---|
| Prefix | `/webhook` |
| Source | [`src/neura/server/api_website_inquiries.py`][src] |
| Auth | HMAC (`x-neura-signature`) verified in the handler |
| OpenAPI | `include_in_schema=False` (machine-to-machine) |
| Audience | system (neura-website deliveries) |

## Route

| Method | Path | Auth | Source |
|---|---|---|---|
| `POST` | `/webhook/website-inquiry` | HMAC | [`ingest_website_inquiry`][r1] |

## Verification

Checked in this order — the feature flag comes **before** the signature so a
deployment with the feature off never does crypto work on unauthenticated input,
mirroring [`POST /automations/tick`](../reference/webhooks.md).

| Step | Condition | Response |
|---|---|---|
| 1 | `WEBSITE_INQUIRIES_ENABLED` is false | `503` |
| 2 | `WEBSITE_INQUIRY_INGEST_SECRET` is empty | `503` — never fail open |
| 3 | `x-neura-signature` header absent | `401 Missing inquiry signature` |
| 4 | Body exceeds 64 KB | `413 Inquiry payload too large` |
| 5 | `hmac.compare_digest("sha256=" + hexdigest, header)` fails | `401 Invalid inquiry signature` |

**Note the position of step 4.** The size cap is enforced *before* the
signature is verified, because the alternative is to buffer and hash an
arbitrary number of attacker-supplied bytes in order to find out we did not
want them. The body is streamed and abandoned the moment the running total
crosses the cap; an oversized `Content-Length` is rejected without reading
anything. A request with no signature header still 401s at step 3 without
reading the body at all, so the unauthenticated path is bounded either way.

```text
secret = settings.WEBSITE_INQUIRY_INGEST_SECRET   # see reference/config.md
header = x-neura-signature: sha256=<hexdigest over the RAW request body>
```

The digest is over the **raw bytes** as sent. Re-serializing the JSON (different
key order, different whitespace) invalidates the signature. The comparison runs
on `bytes`, not `str`: Starlette decodes headers as latin-1, and
`hmac.compare_digest` raises `TypeError` on two non-ASCII `str` operands — so a
header carrying a high byte would 500 instead of 401.

`HMACMiddleware` sits in front of every `/webhook/*` path but only resolves a
secret for `/webhook/github`, so this route passes through it untouched —
asserted against the assembled app in
`tests/test_website_inquiries_ingest.py::TestAssembledAppMiddleware`.

## Request — contract v1

`content-type: application/json`. The `neura-website` repo implements the
sender half of this contract byte-for-byte; the canonical example lives at
`tests/fixtures/website_inquiry_v1.json` and is pinned identically in both repos.

```json
{
  "schemaVersion": 1,
  "event": "website.inquiry.created",
  "requestId": "3f2f1a9e-7c4d-4e8a-9b6a-1c2d3e4f5a6b",
  "submittedAt": "2026-08-09T12:00:00.000Z",
  "inquiry": {
    "formType": "demo",
    "name": "Ada Lovelace",
    "workEmail": "ada@example.com",
    "company": "Analytical Engines Ltd",
    "systems": "Salesforce, SAP ECC — ~40k tickets/month",
    "topic": "Ticket triage automation",
    "context": {
      "pagePath": "/book-a-demo",
      "pageUrl": "https://www.abhirupghosh.com/book-a-demo?utm_source=linkedin",
      "referrer": "https://www.linkedin.com/",
      "attribution": { "utm_source": "linkedin" },
      "posthogDistinctId": "0198c0de-aaaa-7bbb-8ccc-dddddddddddd",
      "posthogSessionId": "0198c0de-eeee-7fff-8000-111111111111",
      "posthogReplayUrl": "https://us.posthog.com/project/12345/replay/0198c0de-eeee-7fff-8000-111111111111"
    }
  }
}
```

### Envelope

| Field | Type | Notes |
|---|---|---|
| `schemaVersion` | `1` | Anything else is a `422` |
| `event` | string | `website.inquiry.created` |
| `requestId` | uuid v4 | **Top-level only.** The idempotency key. A copy inside `inquiry` is ignored |
| `submittedAt` | ISO-8601 | Generated at **send** time — advisory. A rescue retry carries a later `submittedAt` for the same lead. Stored, but `received_at` (stamped by Postgres on insert) is authoritative |

### `inquiry`

| Field | Type | Max | Notes |
|---|---|---|---|
| `formType` | `"demo"` \| `"contact"` | — | Anything else is a `422` |
| `name` | string | 200 | |
| `workEmail` | string | 254 | Trimmed and lowercased before storage |
| `company` | string | 200 | |
| `systems` | string | 4000 | Sent by the **demo** form |
| `topic` | string | 200 | |
| `message` | string | 4000 | Sent by the **contact** form |
| `context` | object | 16 KB serialized | Allowlisted — see below |

`systems` and `message` are the form-specific fields (demo and contact
respectively). Both columns are nullable and neither is cross-field-required:
the reject list is deliberately limited to `schemaVersion`, `formType`, and the
length bounds, because a 422 on this route loses a lead.

### `context` allowlist

`context` is client-controlled, so Neura keeps only these keys and drops
everything else — including unknown `utm_*` variants:

| Key | Max chars |
|---|---|
| `pagePath` | 512 |
| `pageUrl`, `referrer`, `posthogReplayUrl` | 2048 |
| `posthogDistinctId`, `posthogSessionId` | 200 |
| `attribution.{utm_source,utm_medium,utm_campaign,utm_content,utm_term,gclid}` | 512 each |

Non-string values are dropped rather than stringified, which bounds the stored
object at depth 2 by construction. The serialized result is capped at 16 KB;
if it somehow exceeds that, the least load-bearing keys are shed first
(`referrer`, `pageUrl`, `posthogReplayUrl`, `attribution`).

### Unstorable characters are dropped, not rejected

Every string in the payload — the text fields as well as `context` — is
stripped of **U+0000** and **unpaired UTF-16 surrogates** before validation.
Postgres can store neither: a NUL in a `text` bind is `22021 character not in
repertoire`, and a lone surrogate has no UTF-8 encoding at all, so asyncpg
raises before the wire.

This is not hypothetical. A client-side `.slice(0, 4000)` truncation can cut a
4-byte emoji in half and leave a trailing lone high surrogate on a perfectly
ordinary submission. Such a payload is **accepted** with the unpaired half
removed, rather than 422'd — the alternative loses a lead over an invisible
character. Valid surrogate pairs (real emoji) are preserved untouched.

## Responses

| Status | Body | When |
|---|---|---|
| `202` | `{"accepted": true, "deduped": false, "id": "<row uuid>"}` | Fresh insert, **after commit** |
| `202` | `{"accepted": true, "deduped": true, "id": "<existing row uuid>"}` | Replay of the same `requestId` |
| `400` | `Malformed JSON body` | Body is not JSON |
| `401` | `Missing inquiry signature` / `Invalid inquiry signature` | |
| `413` | `Inquiry payload too large` | Raw body over 64 KB — checked **before** signature verification |
| `422` | pydantic error list | `schemaVersion != 1`, unknown `formType`, or a length bound exceeded |
| `503` | | Feature disabled, secret unconfigured, or storage unwired |

Idempotency is `request_id uuid NOT NULL UNIQUE` plus
`INSERT ... ON CONFLICT (request_id) DO NOTHING RETURNING id`. On conflict the
handler re-selects and returns the **same** id with `deduped: true`, so a
rescue retry is indistinguishable from a clean first delivery.

## Signing example

```bash
SECRET='...'                       # WEBSITE_INQUIRY_INGEST_SECRET
BODY="$(cat tests/fixtures/website_inquiry_v1.json)"
SIG="sha256=$(printf '%s' "$BODY" | openssl dgst -sha256 -hmac "$SECRET" -r | cut -d' ' -f1)"

curl -sS -X POST https://api.neura.abhirupghosh.com/webhook/website-inquiry \
  -H 'content-type: application/json' \
  -H "x-neura-signature: $SIG" \
  --data-binary "$BODY"
```

`--data-binary` matters: `--data` mangles newlines and the signature is over the
raw bytes.

## Rate limiting

`/webhook/*` is rate-limited **per client IP at 60 requests / 60 seconds**
(`RateLimitMiddleware`, [`src/neura/server/middleware.py`][mw]). All website
traffic arrives from a handful of Vercel egress IPs, so the entire site shares
one bucket. That is comfortable for a marketing form and **fatal for a replay or
backfill** — any bulk re-delivery must throttle well under 60/min or it will
start collecting `429`s, and a `429` is a non-2xx, which the website reads as
"not stored".

## Storage

Rows land in `public.website_inquiries` on the main app database (migration
`068_website_inquiries`). `processing_status` starts at `pending`; a deferred
arq cron job attaches a PostHog interaction snapshot ~30 minutes later and moves
it to `snapshot_done` / `snapshot_skipped` / `snapshot_failed`. See the
[project 030 spec](../projects/030-website-inquiries/spec.md).

## Governing decisions

- [ADR-0028 — Website inquiry ingest](../decisions/0028-website-inquiry-ingest.md)

## Related

- [Webhooks reference](../reference/webhooks.md) — adapter overview, HMAC verification, rate limits.
- [Project 030 spec](../projects/030-website-inquiries/spec.md).
- [GitHub webhook](webhook-github.md) — the other HMAC-verified sink.

[src]: ../../src/neura/server/api_website_inquiries.py
[r1]: ../../src/neura/server/api_website_inquiries.py#L262
[mw]: ../../src/neura/server/middleware.py#L131
