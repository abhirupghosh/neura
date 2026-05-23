---
doc_id: architecture.webhook-fanout
title: "Webhook Fan-out"
section: architecture
type: system
doc_kind: architecture_detail
status: current
sync_mode: manual
owners:
- team: platform
created_at: '2026-05-23'
last_updated: '2026-05-23'
last_reviewed_at: '2026-05-23'
review_due_at: '2026-06-23'
review_cadence: 90d
human_summary: "Architecture of the webhook fan-out layer — HMAC, normalization, dispatch, agent forwarding, idempotency."
machine_summary: "Webhook routes (GitHub, Linear, Teams, Outlook) verify HMAC then parse_*_event → NormalizedEvent → EventRouter.route. Parallel fanout via fanout_webhook reads port-registry.json and re-signs payloads to active agent worktrees over HTTP. IngestEventRepository persists raw + normalized events for durability."
source_of_truth: markdown_frontmatter
generated_from: null
audiences:
- engineer
- agent
systems:
- architecture
- server
- flows
related_docs:
  implements: []
  depends_on:
  - architecture.overview
  - architecture.request-lifecycle
  governed_by:
  - decisions.0016-github-app-auth-model
  verified_by: []
  supersedes: []
  superseded_by: []
  related_to:
  - architecture.flow-runner
  - encyclopedia.webhooks
recommended_next_docs:
- architecture.flow-runner
- encyclopedia.webhooks
disclosure_group: reference
source_paths:
  md: docs/architecture/webhook-fanout.md
  html: docs/architecture/webhook-fanout.html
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
order: 9
summary: "Architecture of the webhook fan-out layer — HMAC, dispatch, idempotency, agent forwarding."
---

# Webhook Fan-out

> **Companion HTML:** [webhook-fanout.html](webhook-fanout.html)

Five sources push signals into Neura over HTTP: GitHub (Issues, PRs,
PR-reviews, comments, deployments), Linear (Issues, Comments,
ProjectUpdates), Microsoft Teams (chat, online meetings), Outlook
Calendar (events), and Outlook Mailbox (messages). Slack lands via Bolt
on a separate mount (`/slack/events`) but funnels into the same
normalize → route → execute pipeline. Each source is HMAC-verified at
the edge, normalized into a `NormalizedEvent`, persisted to the ingest
ledger, and dispatched to the flow runner.

## Components

| Component | Source | Purpose |
|---|---|---|
| Webhook router | [`server/app.py`][app] | `POST /webhook/{github,linear,teams,outlook/calendar,outlook/mailbox}`. |
| `HMACMiddleware` | [`server/middleware.py`][mw] | Verifies `x-hub-signature-256` (GitHub), `linear-signature` (Linear) before the route runs. |
| GitHub adapter | [`server/adapters/github.py`][gh_adapter] | `parse_github_event` + `build_github_ingest_event`. |
| Linear adapter | [`server/adapters/linear.py`][linear_adapter] | `parse_linear_webhook` + `build_linear_ingest_event`. |
| Teams adapter | [`server/adapters/teams.py`][teams_adapter] | `parse_teams_notification` + `build_teams_ingest_event`. |
| Outlook calendar adapter | [`server/adapters/outlook_calendar.py`][outlook_cal] | Microsoft Graph change-notification parsing. |
| Outlook mailbox adapter | [`server/adapters/outlook_mailbox.py`][outlook_mb] | Microsoft Graph mailbox notifications. |
| Slack adapter | [`server/adapters/slack.py`][slack_adapter] | `build_slack_ingest_event`; Slack flow already arrives normalized via Bolt. |
| `IngestEventRepository` | [`ingest/repository.py`][ingest_repo] | Persists `IngestEventDraft` → `IngestEventRecord`; lease + FOR UPDATE SKIP LOCKED for worker drain. |
| `SourceEventMaterializer` | [`ingest/materializer.py`][materializer] | Projects an ingest row into entity/edge upserts inside a tenant transaction. |
| `EventRouter` | [`router/router.py`][router] | Dispatch to the first matching `FlowDefinition`. |
| `fanout_webhook` | [`server/webhook_fanout.py`][fanout] | Forwards webhooks to running agent worktrees via the slot registry. |
| `pr_companion_*_writeback` | [`server/pr_companion_linear_writeback.py`][pr_writeback_linear], [`pr_companion_github_writeback.py`][pr_writeback_github] | PR Companion side-effects: stamp Linear ticket comment + reply on the PR. |

## Data flow

```
GitHub webhook ──► /webhook/github (HMAC verified by middleware)
  │
  ▼
parse_github_event(payload, headers) → NormalizedEvent
  │
  ▼
_safe_enqueue_ingest_event(repo, draft, ctx)
  │
  │  ┌─► IngestEventRepository.enqueue_event  (tenant-scoped INSERT)
  │  │      │
  │  │      ▼
  │  │  SourceEventMaterializer.materialize  (entities + edges)
  │  │
  │  └─► PR-companion writeback (Linear comment + GitHub PR comment)
  ▼
EventRouter.route(event)
  │
  ▼
flow.execute(event, context)
  │
  └─► (parallel, background) fanout_webhook(source, event_type, body, headers)
              │
              ▼
       _load_registry() → /tmp/neura-agents/port-registry.json
              │
              ▼  for each enabled slot subscription matching (source, event_type):
       httpx.post(f"http://localhost:{slot.port}/webhook/{source}",
                  headers={..., "x-hub-signature-256": resign_github_payload(body, secret)},
                  content=body)
```

## Lifecycle

1. **Edge verification** — `HMACMiddleware` runs *before* the route. A
   missing or invalid signature → 403 with no body inspection.
2. **Parse** — Each route calls its adapter's `parse_*` to convert the
   raw payload + headers into a `NormalizedEvent`.
3. **Persist + materialize** — `_safe_enqueue_ingest_event` writes the
   raw + normalized event to `ingest_events` (tenant-scoped), then runs
   `SourceEventMaterializer` to upsert org-brain entities/edges in the
   same tenant transaction. Failures here are logged but do not 5xx —
   webhook reliability beats org-brain freshness.
4. **Route** — `EventRouter.route(event)` finds the first matching
   `FlowDefinition` and `await`s `flow.execute(event, context)`.
5. **Fan out** — In parallel, `fanout_webhook` reads the per-slot port
   registry and forwards the *original* body (re-signed for HMAC) to
   any active agent worktree subscribed to this `(source, event_type)`.
   This is how the PR-review agents in `.claude/worktrees/` receive
   live GitHub events without duplicating webhook configs.
6. **ACK** — Route returns 200 (or 202 if work was deferred).

## Failure modes

- **HMAC mismatch.** Middleware short-circuits at 403; nothing is
  parsed. Logged with source + signature header presence (not value).
- **Adapter parse failure.** A malformed payload from an upstream
  source returns 400. The ingest ledger receives nothing — this is
  intentional, we only persist parseable events.
- **Materializer failure.** Catches and logs
  `ingest.materialization_failed`; the raw event is still persisted, so
  re-running the materializer (idempotent on idempotency key) backfills.
- **Flow raises.** Webhook returns 500 → upstream retries. Mitigation:
  idempotency keys on each mutation inside flows. The ingest ledger
  refuses duplicate `(source, source_event_id)` rows so re-delivery
  doesn't double-materialize.
- **Slot registry stale.** A killed agent worktree leaves its port
  entry; `fanout_webhook` retries 1× then logs. Mitigation: the agent's
  startup hook rewrites the registry on launch.
- **Microsoft Graph clientState mismatch.** Teams + Outlook
  notifications carry a `clientState` opaque token;
  `_verify_microsoft_graph_client_state` rejects on mismatch (replaces
  HMAC for those sources).

## Configuration

| Setting | Source | Default | Purpose |
|---|---|---|---|
| `GITHUB_WEBHOOK_SECRET` | env | required | HMAC secret. |
| `GITHUB_APP_WEBHOOK_SECRET` | env | `""` | Separate secret for the GitHub App path per [ADR-0016][adr16]. |
| `LINEAR_WEBHOOK_SECRET` | env | `""` | HMAC for Linear. |
| `ALLOWED_IPS` | env | `""` | Extra CIDRs added to `IPAllowlistMiddleware`. |
| `/tmp/neura-agents/port-registry.json` | filesystem | n/a | Per-slot agent worktree port table. |
| `webhook-subscription.json` per slot | filesystem | n/a | Per-slot `{enabled, events: {github: [...], linear: [...]}}`. |

## Governing decisions

- [ADR-0016 — GitHub App auth model (vs PAT)][adr16]

## References

- Encyclopedia: [`../encyclopedia/webhooks.md`](../encyclopedia/webhooks.md)
- Flow runner: [`flow-runner.md`](flow-runner.md)
- Request lifecycle: [`request-lifecycle.md`](request-lifecycle.md)

[app]: ../../src/neura/server/app.py
[mw]: ../../src/neura/server/middleware.py
[gh_adapter]: ../../src/neura/server/adapters/github.py
[linear_adapter]: ../../src/neura/server/adapters/linear.py
[teams_adapter]: ../../src/neura/server/adapters/teams.py
[outlook_cal]: ../../src/neura/server/adapters/outlook_calendar.py
[outlook_mb]: ../../src/neura/server/adapters/outlook_mailbox.py
[slack_adapter]: ../../src/neura/server/adapters/slack.py
[ingest_repo]: ../../src/neura/ingest/repository.py
[materializer]: ../../src/neura/ingest/materializer.py
[router]: ../../src/neura/router/router.py
[fanout]: ../../src/neura/server/webhook_fanout.py
[pr_writeback_linear]: ../../src/neura/server/pr_companion_linear_writeback.py
[pr_writeback_github]: ../../src/neura/server/pr_companion_github_writeback.py
[adr16]: ../decisions/0016-github-app-auth.md
