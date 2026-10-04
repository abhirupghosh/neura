---
doc_id: projects.028-hookdeck-gateway-and-dev-console.spec
title: 028. Hookdeck Event Gateway + Developer Console
section: projects
type: spec
doc_kind: feature_spec
status: draft
sync_mode: manual
owners:
- team: platform
created_at: '2026-08-04'
last_updated: '2026-08-04'
last_reviewed_at: '2026-08-04'
review_due_at: '2026-08-11'
review_cadence: 7d
human_summary: Route inbound push webhooks through Hookdeck as a single event gateway with fan-out to
  Railway PR preview environments; strip the dashboard down to a live, developer-first console; keep Hermes
  on the project-027 MCP seam (it is not the live-data backend).
machine_summary: Spec for Hookdeck-as-event-gateway (6 push webhook routes; prod + per-PR preview fan-out;
  Hookdeck-signature trust path; preview side-effect suppression via credential withholding + OUTBOUND_DRY_RUN),
  an SSE-first developer console (Redis Streams event bus, EventSource + Last-Event-ID, TanStack Virtual
  feed), and a research-backed Hermes role decision. Phase 1 = GitHub webhooks via Hookdeck into PR previews.
  Phase 2 = registry-driven provisioning (scripts/hookdeck_gateway.py PROVIDERS) + Notion source with
  org-brain page ingestion; Linear frozen out per D5 (GitHub Issues replaces it).
source_of_truth: markdown_frontmatter
generated_from: null
audiences:
- engineer
- architect
- agent
systems:
- ops
- railway
- webhooks
- frontend
- hermes
related_docs:
  implements: []
  depends_on:
  - runbooks.railway-preview-envs
  - projects.027-multi-tenancy-and-hermes.discovery
  governed_by: []
  verified_by: []
  supersedes: []
  superseded_by: []
  related_to:
  - reference.webhooks
disclosure_group: project
source_paths:
  md: docs/projects/028-hookdeck-gateway-and-dev-console/spec.md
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
  change_type: updated
  summary: Phase 2 re-scoped (user-confirmed D5–D7) — Linear frozen out in favor of GitHub Issues, Notion
    added as a gateway source with org-brain ingestion reaction, provisioning made registry-driven (scripts/hookdeck_gateway.py).
    Notion pull-only research correction superseded (native webhooks are GA).
  content_changed: true
  reviewers: []
  related_pr: null
- date: '2026-08-04'
  author: claude-code
  change_type: created
  summary: Scaffolded draft spec after problem-statement Q&A; research synthesis pending.
  content_changed: true
  reviewers: []
  related_pr: null
- date: '2026-08-04'
  author: claude-code
  change_type: updated
  summary: Filled all design sections from four research tracks (Hookdeck docs deep-dive, preview-env/Tailscale
    ecosystem, live-console UX, local repo + Hermes VM audit).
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

# 028. Hookdeck Event Gateway + Developer Console

## Problem

1. **Webhooks are untestable in preview environments.** Railway PR preview environments
   (`runbooks.railway-preview-envs`) get per-PR Postgres/Redis but zero webhook traffic —
   providers deliver only to production URLs, and the existing `webhook_fanout.py` targets
   `127.0.0.1` agent slots on the production host, so it can never reach a preview.
2. **The dashboard is product-shaped, not developer-shaped.** Nearly all views are
   snapshot + polling; the only true live streams are chat and CLI-session terminals.
3. **Hermes** (Gbrain personalization backend on a tailnet VM) has no defined role in the
   serving topology beyond project-027 discovery.

## Locked decisions (user-confirmed 2026-08-04)

| # | Decision | Choice |
|---|----------|--------|
| D1 | Hookdeck depth | **Full event gateway**: providers → Hookdeck → production destination + fan-out to per-PR preview destinations. |
| D2 | UI direction | **Strip down the existing dashboard**: keep the IA, remove product chrome, make views live (SSE-first), developer-dense. |
| D3 | Hermes role | Research-derived proposal (see §Hermes below). |
| D4 | Delivery | Light spec → **implement phase 1** (GitHub via Hookdeck into a Railway PR preview) → iterate. |
| D5 | Linear exit | **Freeze + strangle** (user-confirmed 2026-08-04): no Linear Hookdeck source, ever; new tracking work targets **GitHub Issues** (sub-issues, issue types, and issue fields are GA as of July 2026); migrating data and removing the ~139-file Linear surface is a follow-up project once GitHub Issues is proven. |
| D6 | Notion | **Through the gateway** (user-confirmed 2026-08-04): subscribe to `page.content_updated` + `page.properties_updated`; reaction = **org-brain ingestion** (fetch page via `NOTION_TOKEN`, reuse the manual-refresh runner). Preview fan-out off for Notion. Event scope is widened later by a Notion-UI checkbox + one registry constant. |
| D7 | Provisioning | **Registry-driven script** (user-confirmed 2026-08-04): `PROVIDERS` in `scripts/hookdeck_gateway.py` declares each provider (source type, edge-auth, webhook path, preview flag); `provision` upserts the standing topology idempotently; Terraform rejected (state overhead, poor fit for ephemeral per-PR connections). |

## Research corrections to the original framing

The audit (2026-08-04) corrected two load-bearing assumptions:

- **"All 10 webhook providers" is actually 6 push-webhook route families.** Notion,
  Figma, Railway, and Circleback are *pull/poll* ingest adapters with no webhook route —
  there is nothing to put behind Hookdeck for them. **Superseded for Notion
  (2026-08-04):** Notion native webhooks are GA (UI-managed subscriptions, one-time
  `verification_token` handshake that doubles as the permanent `X-Notion-Signature`
  HMAC secret, thin payloads, URL locked after verification — which makes a stable
  Hookdeck source URL the ideal subscription target). Phase 2 adds `/webhook/notion`.
  The real inbound surface:
  `/webhook/github`, `/webhook/linear`, `/slack/events`, Slack interactivity
  (`/webhooks/slack/interactivity`, `/slack/interactivity`), `/webhook/teams`,
  `/webhook/outlook/calendar`, `/webhook/outlook/mailbox`.
- **Hermes cannot be the live-data backend.** It is installed on a tailnet peer (not this
  host), exposes nothing on the tailnet today, and Gbrain's surface is request/response
  MCP tools + job delegation — there is no event-stream interface to power a live UI.

## Design — Hookdeck event gateway

### Topology

One Hookdeck **Source** per inbound route family, each fanned out via **Connections**:

| Source | Prod destination | Notes |
|--------|------------------|-------|
| `github` | `https://api.neura.abhirupghosh.com/webhook/github` | Native source-type verification (`x-hub-signature-256`). Phase 1. Also carries GitHub **Issues** traffic (`issues`, `issue_comment`, `sub_issues`) once the App subscribes — the D5 Linear replacement rides this source. |
| `notion` | `…/webhook/notion` | Generic `WEBHOOK` source + HMAC edge auth (`X-Notion-Signature`, sha256/hex — Hookdeck accepts Notion's `sha256=` prefix, verified empirically). Auth applied only after the handshake token is captured. Phase 2. |
| ~~`linear`~~ | — | **Removed per D5** — frozen out; never wired. |
| `teams`, `outlook-calendar`, `outlook-mailbox` | `…/webhook/teams` etc. | MS Graph `validationToken` handshake handled by Hookdeck automatically; `clientState` still verified in-app. Phase 2b. |
| `slack-events` | `…/slack/events` | **Deferred decision** — prod currently runs Socket Mode + HTTP; see Open Questions. |

**Excluded from the gateway (stay direct):**

- **Slack interactivity + slash commands.** Hookdeck cannot return dynamic synchronous
  response bodies; these endpoints reply inline within Slack's 3s window. They stay
  pointed at production directly.
- The four pull providers (Notion, Figma, Railway, Circleback) — no webhook exists.

Key Hookdeck facts this design relies on (verified against docs 2026-08-04):

- **Headers/body pass through unchanged** — the existing per-provider HMAC adapters keep
  working byte-for-byte. Exception: timestamped signatures (Slack `v0`) fail on
  retries/replays older than the provider's window.
- Fan-out = one source → N connections (prod + one per open PR), each with its own
  filter/retry rules. Each delivered event is billed per connection.
- `PUT /2025-07-01/connections` upserts idempotently — safe on `synchronize` re-runs.
- **Replay caveat:** request retries do *not* create events on connections that did not
  exist at original receipt. "Replay yesterday into a fresh preview" requires either
  standing preview-slot connections (re-point the destination URL per PR) or bookmarks
  triggered onto a re-associated connection. Phase 1 ships without replay; phase 2 adopts
  the standing-slot pattern.
- Hookdeck signs deliveries with `x-hookdeck-signature` (HMAC-SHA256, base64, project
  signing secret) and stamps `x-hookdeck-verified: true` when source verification passed.

### Trust path (backend changes)

Two problems arise when Hookdeck fronts `/webhook/github`:

1. `IPAllowlistMiddleware` only admits GitHub CIDRs on that path — Hookdeck delivery IPs
   would be 403'd.
2. In prod the GitHub App's **DB-stored webhook secret** overrides the env var; preview
   envs boot a fresh Postgres, so they verify against `GITHUB_WEBHOOK_SECRET` only. If
   the two secrets differ, pass-through signatures fail in previews.

Resolution — introduce a Hookdeck trust root, config-gated:

- New settings: `HOOKDECK_SIGNATURE_SECRET` (empty = feature off).
- A request bearing a **valid** `x-hookdeck-signature` (constant-time HMAC-SHA256/base64
  over the raw body) is treated as verified: it bypasses the GitHub IP allowlist and
  satisfies the HMAC gate (`request.state.hmac_verified = True`) even if the original
  provider signature cannot be re-verified locally. Invalid signatures are still 401'd;
  absent signatures fall through to the existing direct-delivery verification unchanged.
- Prod keeps double verification (Hookdeck source verification + original header
  pass-through + our HMAC); previews rely on the Hookdeck signature as the trust root.

### Per-PR lifecycle (GitHub Actions)

On `pull_request` `opened|reopened|synchronize` (after the Railway preview deploys):

1. Discover the preview URL: Railway GraphQL v2 — `environments(projectId)` matching the
   PR env name → `serviceInstances` for `neura-api` → `domains` (mint via
   `serviceDomainCreate` if absent). Requires `RAILWAY_API_TOKEN`.
2. `PUT https://api.hookdeck.com/2025-07-01/connections` upserting
   `gh-preview-pr-<N>`: source `github`, inline HTTP destination
   `https://<preview-domain>/webhook/github`, rules = header filter
   (`x-github-event ∈ {pull_request, push, issue_comment, pull_request_review, check_suite, workflow_run}`)
   + linear retry (3 × 30s). Requires `HOOKDECK_API_KEY`.

On `closed`: delete the connection and its destination. Railway tears the env down on its
own. Rate/parallelism is a non-issue at our volume (Admin API 240 req/min).

### Preview side-effect suppression (layered)

A preview receiving real production events must not act on the world:

1. **Credential withholding (strongest, ops-level).** Preview envs must not carry
   outbound write credentials. At minimum `SLACK_APP_TOKEN` must be absent in previews —
   a preview running Socket Mode would *steal* production Slack events (Slack
   round-robins across socket connections). Track the preview-scoped variable exclusion
   list in the runbook.
2. **`OUTBOUND_DRY_RUN` flag (code-level belt and braces).** Default off; set on preview
   services. Outbound writeback call sites (GitHub PR comments/writebacks, Slack posts,
   Linear mutations) check the flag and emit a structured `outbound.dry_run` log line
   ("would have sent X") instead of performing the action — which doubles as assertable
   E2E output. Phase 1 wires the GitHub-webhook-triggered paths; later phases sweep the
   rest.
3. **Idempotency.** Hookdeck delivery is at-least-once; handlers already tolerate
   redelivery (delivery-ID rewrite precedent in `webhook_fanout.py`). Keep event-ID
   dedup as handlers are touched.

### Cost / tier

Developer (free, 10k events/mo, 3-day retention) suffices for phase 1. Production
adoption ≈ Team ($39/mo, 7-day retention); Growth ($499) only if the 99.999% SLA or
30-day replay window becomes load-bearing. Fan-out multiplies billed events per open PR —
the per-PR event filter keeps this bounded.

## Design — developer console (UI strip-down)

Direction (from production-console research: Inngest, Trigger.dev v4, Hookdeck, Axiom,
Vercel Observability):

- **Transport:** SSE terminated **directly at FastAPI** through the existing
  `/api/proxy/*` passthrough (it already pipes `text/event-stream`). Native
  `EventSource` + cookie auth. Every event carries a monotonic `id:`; server honors
  `Last-Event-ID` with a short replay window. Heartbeat every ~25–30s — Railway closes
  idle SSE at 5 min and hard-caps streams at ~15 min, so resumability is mandatory, not
  optional.
- **Event bus:** repurpose the currently-dead `server/sse.py` plumbing (zero publishers
  today) into a real bus — **Redis Streams** (not bare pub/sub; streams give IDs +
  replay) with a global `stream:events` feed. Producers: webhook receipt (gateway
  metadata: provider, event type, delivery id, hookdeck-verified), flow dispatch, queue
  job transitions, agent session lifecycle. **Fix the auth gap**: the new `/api/events/stream`
  endpoint gets `api_auth_dependency`, unlike the existing unauthenticated session/chat
  stream endpoints (which should be fixed in the same pass).
- **State:** SWR stays. One module-level stream manager fans out to (a) `mutate()` into
  existing keyed SWR caches (`revalidate: false`) so current pages go live without
  rewrites, and (b) a ring-buffer store (~2–5k events, drop-oldest, rAF-batched flush)
  behind `useSyncExternalStore` for the firehose feed. Reconnect triggers snapshot
  revalidation. No TanStack Query migration (streamedQuery is still experimental).
- **Feed UI:** `@tanstack/react-virtual` v3 with `anchorTo: 'end'` + `followOnAppend`
  (purpose-built log-feed APIs), "Jump to latest (N)" pill, stable event-ID keys;
  `use-stick-to-bottom` for small transcript panes. Pause-on-scroll-away, never
  hover-pause.
- **Console UX grammar:** tables/feeds over cards; ~36px rows; dark-first; color reserved
  for state; status chips; in-place row expansion → right-side inspector (JSON tree with
  persistent expand state); dual timestamps (relative + absolute on hover); every view a
  URL; facet filter bar with autocomplete (CEL-style expression escape hatch later);
  `cmdk` command palette as primary navigation.
- **Strip-down waves** (page inventory in the audit report): wave A adds `/events` (live
  gateway/flow feed — replaces the cards-overview home) and converts the highest-churn
  polling surfaces (cli-sessions 3–5s, orchestrator boards 15s) to SSE-driven mutate.
  Wave B strips the developer-classified pages (board, telemetry, intelligence, PR
  companion) to the console grammar. Wave C re-evaluates product pages (chat, projects,
  memories) against the same density rules.

## Design — Hermes role (D3 proposal)

**Proposal: Hermes is a knowledge/memory provider behind the project-027 MCP seam — not
the live-data backend, not preview infrastructure.**

Rationale (verified 2026-08-04):

- Gbrain/Hermes is installed on a tailnet peer (plausibly `devbox`), not this host;
  nothing Hermes/Gbrain is exposed on the tailnet; `gbrain serve --http` (MCP + OAuth
  2.1) is supported but unprovisioned.
- Gbrain's surface is request/response tools + job delegation — **no event streams**, so
  "live information" cannot come from it without building new push infrastructure.
- The Neura consumer surface for it already exists flag-gated
  (`NEURA_MEMORY_QUERY_ENABLED` et al., PR #289), pointed at exactly this seam.

Concrete follow-through (phase 5, unchanged from 027's approved direction): provision
`gbrain serve --http` on the Hermes VM, expose it tailnet-only via `tailscale serve` (or
a Tailscale **Services** VIP — GA Feb 2026 — for a stable ACL-scoped name), and reach it
from Railway via a `railtail` sidecar. The dev console gets a Hermes **health/status
tile** (poll, not stream). Preview envs do not talk to Hermes at all. If a synchronous
Railway→tailnet path proves too fragile, the fallback is the reverse pattern: an
ingestion job replicating selected Gbrain data into Neura-owned stores (also already
approved in 027's decision log).

## Phases

| Phase | Scope | Exit criterion |
|-------|-------|----------------|
| **1 (this PR)** | Hookdeck trust path in backend (`HOOKDECK_SIGNATURE_SECRET`, IP-allowlist bypass, HMAC gate); `OUTBOUND_DRY_RUN` on GitHub-triggered writebacks; per-PR connection lifecycle workflow (Railway URL discovery + Hookdeck upsert/delete); runbook + `.env.example`; tests | A real PR preview receives live GitHub webhook traffic through Hookdeck; prod unaffected |
| **2 (this PR)** | Provider registry (`scripts/hookdeck_gateway.py`: provision / preview-upsert / preview-delete / fish-token); `notion` source + `/webhook/notion` route with org-brain page ingestion; Linear frozen out per D5 | Editing a shared Notion page re-ingests it into org-brain within seconds, end to end through Hookdeck |
| 2b | MS Graph sources; GitHub Issues adoption (App event subscriptions + workflows per D5); standing preview-slot connections + replay-on-boot; Slack events decision; sweep remaining outbound call sites into `OUTBOUND_DRY_RUN` | All gateway-eligible routes transit Hookdeck; preview boots seeded with recent events |
| 3 | Event bus (Redis Streams) + authed `/api/events/stream` + `/events` live feed page (console wave A); auth fix for existing stream endpoints | Live gateway/flow feed in the dashboard |
| 4 | Console strip-down waves B–C (shared stream manager, virtualized feed, cmdk, facet filters, density pass) | Developer-classified pages on the console grammar |
| 5 | Hermes seam per 027 (gbrain HTTP MCP + tailscale serve + railtail; console health tile) | Memory query answers served via Gbrain MCP in prod |

## Open questions

1. **Hookdeck account** — org account + `HOOKDECK_API_KEY` (GitHub Actions secret) +
   `HOOKDECK_SIGNATURE_SECRET` (Infisical). Developer tier is fine for phase 1.
2. **GitHub App secret alignment** — confirm the DB-stored App webhook secret equals
   `GITHUB_WEBHOOK_SECRET`; if not, previews depend entirely on the Hookdeck trust root
   (acceptable, but should be a conscious choice).
3. **Slack events routing** — Socket Mode vs HTTP-via-Hookdeck for prod; previews must
   never hold `SLACK_APP_TOKEN` regardless. Decide in phase 2.
4. **Hookdeck static IPs** (self-serve add-on) as an alternative hardening of the IP
   allowlist, instead of the signature-based bypass alone.
5. **Railway webhooks** (Railway → Hookdeck → Railway previews) — currently moot; the
   Railway adapter is a poll loop, not a webhook.
