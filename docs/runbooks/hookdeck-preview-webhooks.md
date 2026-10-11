---
doc_id: runbooks.hookdeck-preview-webhooks
title: Runbook — Hookdeck Webhooks into PR Preview Environments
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
human_summary: How GitHub webhook traffic reaches Railway PR preview environments through Hookdeck — one-time
  account setup, the per-PR connection lifecycle workflow, the gateway-signature trust path, preview side-effect
  suppression, and troubleshooting.
machine_summary: Hookdeck preview-webhook runbook (project 028 phase 2). One-time setup (provider sources
  via `scripts/hookdeck_gateway.py provision`, HOOKDECK_API_KEY/RAILWAY_* Actions secrets, HOOKDECK_SIGNATURE_SECRET
  in Infisical), per-PR connection lifecycle via scripts/hookdeck_gateway.py preview-upsert/preview-delete
  from .github/workflows/preview-webhooks.yml, x-hookdeck-signature trust path in middleware, OUTBOUND_DRY_RUN
  + credential-withholding posture for previews.
source_of_truth: markdown_frontmatter
generated_from: null
audiences:
- engineer
- agent
- operator
systems:
- ops
- railway
- webhooks
related_docs:
  implements:
  - projects.028-hookdeck-gateway-and-dev-console.spec
  depends_on:
  - runbooks.railway-preview-envs
  governed_by: []
  verified_by: []
  supersedes: []
  superseded_by: []
  related_to:
  - reference.webhooks
disclosure_group: procedure
source_paths:
  md: docs/runbooks/hookdeck-preview-webhooks.md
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
  summary: Phase 2 — script generalized into the registry-driven scripts/hookdeck_gateway.py (provision
    / preview-upsert / preview-delete / fish-token).
  content_changed: true
  reviewers: []
  related_pr: null
- date: '2026-08-04'
  author: claude-code
  change_type: created
  summary: Initial runbook for project 028 phase 1 (GitHub webhooks via Hookdeck into PR previews).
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

# Hookdeck Webhooks into PR Preview Environments

Phase 1 of project 028: GitHub webhook deliveries fan out through Hookdeck to
production **and** to each open PR's Railway preview environment, so
webhook-driven behavior is testable on a PR for the first time (previously:
previews received zero webhook traffic — see `runbooks.railway-preview-envs`).

## How it works

```
GitHub App ──► Hookdeck source `github` (https://hkdk.events/<source_id>)
                 ├── connection `github-prod`      ──► https://api.neura.abhirupghosh.com/webhook/github
                 ├── connection `gh-preview-pr-41` ──► https://<pr-41 domain>/webhook/github
                 └── connection `gh-preview-pr-57` ──► https://<pr-57 domain>/webhook/github
```

- Hookdeck passes the original body and headers through unchanged, so the
  existing `x-hub-signature-256` verification keeps working, and adds its own
  `x-hookdeck-signature` (HMAC-SHA256 over the raw body, base64, keyed by the
  project signing secret).
- Backend trust path (`src/neura/server/hookdeck.py`, wired into
  `IPAllowlistMiddleware` + `HMACMiddleware`): a **valid** gateway signature
  bypasses the GitHub IP allowlist (Hookdeck's delivery IPs aren't GitHub's)
  and satisfies the HMAC gate. This matters in previews, where the DB-stored
  GitHub App webhook secret doesn't exist (fresh per-PR Postgres) so the
  original signature may not be locally re-verifiable. An **invalid** gateway
  signature is always a 401. With `HOOKDECK_SIGNATURE_SECRET` empty the whole
  path is inert.
- Per-PR lifecycle: `.github/workflows/preview-webhooks.yml` runs
  `scripts/hookdeck_gateway.py` on PR open/reopen/synchronize
  (`preview-upsert` — discovers the preview URL via Railway GraphQL, waits up
  to ~10 min for the env **and its service instances** to provision — the env
  object appears in the API before the instances do, and mutations in that
  window fail with `ServiceInstance not found`, which the script treats as
  "keep waiting" rather than fatal — then wires one connection per registry
  provider with `preview_fanout=True`) and on close (`preview-delete`). Only a
  bounded event set is routed to previews (`pull_request`, `push`,
  `issue_comment`, reviews, `check_suite`, `workflow_run`) to keep fan-out
  billing bounded.
- Provider registry: `PROVIDERS` in `scripts/hookdeck_gateway.py` is the
  single place a webhook provider is declared — source name/type, optional
  edge-auth config, `/webhook/*` path, and preview fan-out flag.
  `python3 scripts/hookdeck_gateway.py provision` idempotently upserts every
  provider's source + prod connection and prints the source URLs. Linear is
  deliberately absent (frozen out in favor of GitHub Issues).

## One-time setup

1. **Hookdeck account** (Developer tier is fine for phase 1; Team when this
   goes production-critical). In the dashboard:
   - Create source `github` with source type **GITHUB** and set its
     verification to the GitHub App webhook secret.
   - Create connection `github-prod` → `https://api.neura.abhirupghosh.com/webhook/github`.
   - Point the GitHub App's webhook URL at the source's `https://hkdk.events/…`
     URL (Settings → GitHub App, or re-run the manifest flow). Prod traffic now
     transits Hookdeck; direct deliveries keep working during the cutover
     since the trust path is additive.
2. **Secrets:**
   - Infisical (`prod`): `HOOKDECK_SIGNATURE_SECRET` = dashboard → Project
     Secrets → signing secret. Syncs to all Railway services including
     previews.
   - GitHub Actions secrets: `HOOKDECK_API_KEY`, `RAILWAY_API_TOKEN`
     (account-scoped), `RAILWAY_PROJECT_ID`. Until these exist the workflow
     no-ops green.
3. **Enable the workflow:** set the Actions repository variable
   `PR_PREVIEWS_ENABLED` to `true`. PR previews are currently disabled, so the
   `hookdeck-connection` job is skipped on every PR until this variable is set
   (with previews off it could only fail: no `pr-<N>` Railway environment is
   ever created).

## Preview side-effect posture

A preview receives **real production events** and must not act on the world:

- `OUTBOUND_DRY_RUN=true` is **enforced automatically** by the upsert script:
  before creating the Hookdeck connection it upserts the variable on the
  preview's `neura-api`/`neura-worker` services via Railway GraphQL and
  redeploys them if the value changed; a failure aborts the run before any
  events can route to the preview. Guarded paths log `outbound.dry_run`
  instead of sending: PR-companion GitHub/Linear writebacks and the Slack
  merge-ready notification. The log lines double as assertable E2E output.
- **Never let previews hold `SLACK_APP_TOKEN`.** A preview running Socket
  Mode would steal production Slack events (Slack round-robins across socket
  connections). Withhold outbound write credentials from preview
  environments wherever possible — credential absence is a stronger guard
  than any flag.

## Verifying a preview receives traffic

1. Open a PR; wait for the Railway preview and the `Preview webhooks
   (Hookdeck)` workflow run.
2. Hookdeck dashboard → Events, filter connection `gh-preview-pr-<N>` —
   deliveries should show 2xx responses.
3. On the preview: `GET /health`, then check logs for
   `Received GitHub event:` lines and (with dry-run on) `outbound.dry_run`.

## Troubleshooting

| Symptom | Likely cause | Fix |
|---|---|---|
| Workflow green but no connection created | Secrets absent (script skips) | Add the three Actions secrets |
| `No Railway preview environment found` | Preview provisioning > 10 min, or PR env naming changed | Re-run the job; check env name matches `…pr-<N>` |
| `…was found, but its service instance never became ready` / `…still provisioning after 600s` | Service instance never provisioned within the wait budget — either Railway is genuinely slow (re-run) or the condition is permanent (service deleted/renamed, PR closed mid-run tearing down the env) | Re-run once; if it recurs, check the service exists in the PR environment on Railway. Transient `ServiceInstance not found` errors are retried automatically since BUG-004 — a job that still fails spent the full 20×30 s budget |
| Preview 401s `Invalid signature` | `HOOKDECK_SIGNATURE_SECRET` not synced to the preview env | Verify Infisical→Railway sync; watch the empty-secret-overwrite gotcha in `runbooks.railway-preview-envs` |
| Preview 401s `Invalid gateway signature` | Signing secret rolled in Hookdeck but not in Infisical | Update `HOOKDECK_SIGNATURE_SECRET` |
| Prod 403s Hookdeck deliveries | `HOOKDECK_SIGNATURE_SECRET` unset in prod while GitHub points at Hookdeck | Set the secret (the IP-allowlist bypass needs it) |
| Duplicate processing in previews | Hookdeck retries are at-least-once | Expected; handlers are idempotent-by-redelivery — see spec §side-effect suppression |
