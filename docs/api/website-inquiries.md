---
doc_id: api.website-inquiries
title: Website Inquiries Router — /api/website-inquiries
section: api
type: api-route
doc_kind: api_reference
status: current
sync_mode: manual
owners:
- team: platform
created_at: '2026-08-10'
last_updated: '2026-08-10'
last_reviewed_at: '2026-08-10'
review_due_at: '2026-11-08'
review_cadence: 90d
human_summary: 'Reference for /api/website-inquiries: the bearer-auth read surface
  behind the dashboard''s inquiries table. Offset-paginated, newest first, with
  optional processing_status and form_type filters, and PostHog replay/person links
  derived server-side from the stored context. Carries the tri-state
  has_session_recording so the UI can tell a replay link that resolves from one
  pointing at a session PostHog never recorded.'
machine_summary: "FastAPI router at /api/website-inquiries in src/neura/server/api_website_inquiries.py (website_inquiries_router); router-level dependencies rate_limit_dependency + api_auth_dependency, so shared API_AUTH_TOKEN or a per-user bearer is required on every route. GET / -> {inquiries, total, limit, offset, next_offset}; query params limit (default 50, max 200), offset (0..1_000_000; the cap is an int8-overflow crash guard), status (processing_status, 422 on unknown), form_type (demo|contact). Ordered received_at DESC, id DESC via ix_website_inquiries_received_at (migration 069_inquiries_received_at). The list query selects an explicit column set including (posthog_snapshot IS NOT NULL) AS has_snapshot plus CASE jsonb_typeof(posthog_snapshot -> 'hasSessionRecording') WHEN 'boolean' THEN (posthog_snapshot ->> 'hasSessionRecording')::boolean END AS has_session_recording, and never the blob itself. GET /{id} -> full row incl. context + posthog_snapshot; malformed uuid and unknown id both 404. posthog_replay_url always constructs {POSTHOG_API_HOST}/project/{POSTHOG_PROJECT_ID}/replay/{urlencoded session id} and ignores context.posthogReplayUrl outright (posthog-js writes the phc_ write key where the UI wants the numeric project id); posthog_person_url is .../person/{urlencoded distinct id}; both null when the ids are absent. has_session_recording: bool | None on both WebsiteInquiryListItem and WebsiteInquiryDetail, derived from posthog_snapshot.hasSessionRecording — true/false = the snapshot job asked PostHog, null = not determined yet (30-minute settle window, or a snapshot predating the flag, or a non-boolean value). posthog_replay_url is NOT suppressed when the flag is false and posthog_person_url is unconditional. Repository: WebsiteInquiryRepository.list_inquiries returns (rows, total)."
source_of_truth: markdown_frontmatter
generated_from: null
audiences:
- engineer
- agent
systems:
- api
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
  - api.webhook-website-inquiry
  - projects.030-website-inquiries
disclosure_group: reference
source_paths:
  md: docs/api/website-inquiries.md
  html: docs/api/website-inquiries.html
metadata_quality:
  state: human_reviewed
  inferred_from: []
  review_required_fields: []
changelog:
- date: '2026-08-10'
  author: website-inquiries-ui
  change_type: updated
  summary: Adds has_session_recording (tri-state) and the "Why a replay link can be
    missing" note — PostHog mints a session id for every visitor whether or not it
    records one. Also corrects the posthog_replay_url rule, which still described the
    pre-2026-08-10 "honour the stored URL on the configured origin" behaviour after
    that value stopped being read at all.
  content_changed: true
  reviewers: []
  related_pr: null
- date: '2026-08-10'
  author: website-inquiries-ui
  change_type: created
  summary: Authored alongside the dashboard read surface (GET list + detail) and the
    /inquiries page.
  content_changed: true
  reviewers: []
  related_pr: null
---

# Website Inquiries Router — /api/website-inquiries

> **Companion HTML:** [website-inquiries.html](website-inquiries.html)

The read side of project 030. The ingest sink
([`POST /webhook/website-inquiry`](webhook-website-inquiry.md)) is public and
HMAC-authed; this router is the opposite — bearer-auth only, and it is what the
dashboard's **Website inquiries** page reads through the Next `/api/proxy/*`
shim.

## Mount

| Field | Value |
|---|---|
| Prefix | `/api/website-inquiries` |
| Source | [`src/neura/server/api_website_inquiries.py`][src] (`website_inquiries_router`) |
| Auth | bearer — `rate_limit_dependency` + `api_auth_dependency` as **router-level** dependencies |
| Audience | engineer (dashboard) |

Auth is declared on the router, not per route, so there is no path on which a
new endpoint could be added unauthenticated by omission. Both the shared
`API_AUTH_TOKEN` and a per-user bearer are accepted, matching every other
dashboard read surface.

**The browser never reaches this router directly.** It calls
`/api/proxy/website-inquiries`, and the Next proxy
(`frontend/src/app/api/proxy/[...path]/route.ts`) attaches the shared
`API_AUTH_TOKEN` on the way through. That makes the proxy an authentication
boundary in its own right: it requires a valid Better Auth session and returns
401 without contacting this backend at all. Treat any change that relaxes the
proxy gate as a change to *this* endpoint's access control.

## Routes

| Method | Path | Auth | Source |
|---|---|---|---|
| `GET` | `/api/website-inquiries` | bearer | [`list_website_inquiries`][r1] |
| `GET` | `/api/website-inquiries/{id}` | bearer | [`get_website_inquiry`][r2] |

## GET /api/website-inquiries

Newest-first page of inquiries.

| Param | Type | Default | Notes |
|---|---|---|---|
| `limit` | int | `50` | `1..200`; outside the range is a `422` |
| `offset` | int | `0` | `0..1_000_000`. The ceiling is a crash guard: `ge=0` alone lets `?offset=2**63` reach asyncpg's int8 codec, which raises `OverflowError` → 500 |
| `status` | string | — | `processing_status` filter. An unknown value is a **`422`**, not an empty page |
| `form_type` | `demo` \| `contact` | — | Anything else is a `422` |

```json
{
  "inquiries": [
    {
      "id": "0a2ed0b7-25f4-49ef-9b1d-7fd58bcfd9fa",
      "request_id": "3f2f1a9e-7c4d-4e8a-9b6a-1c2d3e4f5a6b",
      "form_type": "demo",
      "name": "Ada Lovelace",
      "work_email": "ada@example.com",
      "company": "Analytical Engines Ltd",
      "systems": "Salesforce, SAP ECC — ~40k tickets/month",
      "topic": null,
      "message": null,
      "processing_status": "snapshot_done",
      "received_at": "2026-08-09T12:00:05.123456Z",
      "submitted_at": "2026-08-09T12:00:00Z",
      "page_path": "/book-a-demo",
      "referrer": "https://www.linkedin.com/",
      "attribution": { "utm_source": "linkedin" },
      "posthog_replay_url": "https://us.posthog.com/project/12345/replay/0198c0de-…",
      "posthog_person_url": "https://us.posthog.com/project/12345/person/0198c0de-…",
      "has_snapshot": true,
      "has_session_recording": true
    }
  ],
  "total": 137,
  "limit": 50,
  "offset": 0,
  "next_offset": 50
}
```

`next_offset` is `null` on the last page, so the UI's "Load more" reads exactly
like the `next_cursor` contract the other list endpoints use.

**Ordering is `received_at DESC, id DESC`**, served as an index-only scan by
`ix_website_inquiries_received_at` (migration `069_inquiries_received_at`),
declared on exactly that key pair. The `id` tiebreak is load-bearing: two
inquiries can share a `received_at` under a burst, and without a total ordering
an offset page can repeat or skip one of them.

**The list does not return `posthog_snapshot`.** It carries two scalars the
database computes from it instead: `has_snapshot`
(`(posthog_snapshot IS NOT NULL)`) and the tri-state `has_session_recording`
(see below). The snapshot runs to hundreds of events (~150-250 KB per row is
ordinary), so selecting it for a table view would move tens of megabytes at
`limit=200` and decode every one to answer two scalar questions. Fetch the
detail route for the real thing.

**Why offset and not a cursor.** The other high-volume list endpoints
(`/api/telemetry/sessions`, `/api/github/prs`) use an opaque cursor and expose no
total. A lead table wants "137 inquiries" and page math, and this table's volume
is a marketing form's — so the extra `COUNT(*)` (filtered identically to the
page query) is cheap and honest. See the project spec for the trade-off note.

## GET /api/website-inquiries/{id}

The full row: everything above plus `context` (the raw stored JSONB),
`posthog_snapshot`, `posthog_snapshot_at`, and `created_at`.

- `404` — unknown id, **and** a malformed one. `id` is a `uuid` column, so
  binding a non-UUID string would raise `DataError` inside asyncpg; an id that
  cannot exist is indistinguishable, to a caller, from one that does not.

## PostHog links

Both links are derived **server-side** and appear on list items and the detail
row alike. The project id and app host are config, and the fallback rules are
exactly the kind of thing that drifts when two codebases each own half of it.

| Field | Rule |
|---|---|
| `posthog_replay_url` | `{POSTHOG_API_HOST}/project/{POSTHOG_PROJECT_ID}/replay/{url-encoded posthogSessionId}`, or `null` when no session id was attached |
| `posthog_person_url` | `{POSTHOG_API_HOST}/project/{POSTHOG_PROJECT_ID}/person/{url-encoded posthogDistinctId}`, or `null` |
| `has_session_recording` | `true` / `false` / `null` — see [below](#why-a-replay-link-can-be-missing) |

`POSTHOG_API_HOST` (`https://us.posthog.com`) doubles as the app host on PostHog
Cloud, so there is no second setting to keep in sync.

**The stored replay URL is ignored, not merely validated.**
`context.posthogReplayUrl` is captured by the website from posthog-js's
`get_session_replay_url()`, which builds `/project/<phc_ write key>/replay/<id>`
— the public API token in the slot the PostHog UI expects a *numeric project id*
in. Every link derived from a browser that supplied one was dead until
2026-08-10. We hold the session id ourselves, so the canonical URL is always
constructible and the stored one is pure downside: it is client-supplied and
lands in an `href` a salesperson clicks, so a `javascript:` value would be
stored XSS and an off-host `https://` one a phishing hop wearing our chrome.
Ignoring it outright makes both structurally impossible rather than filtered.

## Why a replay link can be missing

**PostHog mints a session id for every visitor, whether or not it ever records
that session.** Sampling, an ad blocker that lets the capture script through but
not the recorder, and bot-detected browsers all produce a session with events and
no recording. So a perfectly-formed `posthog_replay_url` can resolve to
"Recording not found" — that is PostHog behaving normally, **not** a bug in this
pipeline, and not a symptom of the write-key bug fixed above.

`has_session_recording` is how a caller tells the two apart. The deferred
snapshot job already asks PostHog
(`GET /api/projects/{id}/session_recordings/{session_id}`) and stores the answer
as `posthog_snapshot.hasSessionRecording`; this field surfaces it.

| Value | Means | UI |
|---|---|---|
| `true` | The job asked and PostHog has a recording | Render the replay link |
| `false` | The job asked and there is none | Render muted text, **not** a link |
| `null` | Nobody has asked yet | Render the link, marked provisional |

`null` is load-bearing, not a decoration: the snapshot job runs on a 30-minute
settle window (recordings are not queryable the instant a visit ends), so a
fresh lead legitimately has no answer, and collapsing `null` into `false` would
claim "no recording" for the first half hour of every lead's life. A snapshot
written before the job recorded the flag, or one carrying a non-boolean, is also
`null` — "not determined" is the honest reading of both.

Two deliberate non-behaviours:

- **`posthog_replay_url` is not suppressed when the flag is `false`.** The UI
  needs the URL for the positive case and the flag to decide; a server that
  nulled the URL would leave the UI unable to distinguish "no recording" from
  "no session id".
- **`posthog_person_url` is unconditional.** The person page resolves whether or
  not a recording exists, so it stays the useful fallback.

The list route computes the flag in SQL —
`CASE jsonb_typeof(posthog_snapshot -> 'hasSessionRecording') WHEN 'boolean'
THEN (posthog_snapshot ->> 'hasSessionRecording')::boolean END` — so the tri-state
survives without the blob crossing the wire, and the cast cannot error on a shape
the job did not write. The detail route reads it off the blob it already selects.

## Failure modes

- `401` — missing or invalid bearer.
- `422` — `limit` out of range, negative `offset`, unknown `status`, unknown `form_type`.
- `429` — per-token rate limit (`rate_limit_dependency`, 100/60s).
- `404` — unknown or malformed inquiry id.
- `503` — the repository is unwired (no database configured).

## Consumers

- Dashboard page `/inquiries` — `frontend/src/app/(dashboard)/inquiries/page.tsx`,
  via `frontend/src/lib/api/website-inquiries.ts`.

## Governing decisions

- [ADR-0028 — Website inquiry ingest](../decisions/0028-website-inquiry-ingest.md)

## Related

- [Website inquiry webhook](webhook-website-inquiry.md) — the ingest half.
- [Project 030 spec](../projects/030-website-inquiries/spec.md).

[src]: ../../src/neura/server/api_website_inquiries.py
[r1]: ../../src/neura/server/api_website_inquiries.py#L695
[r2]: ../../src/neura/server/api_website_inquiries.py#L732
