---
doc_id: runbook.infisical-railway-sync
title: Infisical to Railway Secret Sync
section: runbooks
type: runbook
doc_kind: runbook
status: maintained
sync_mode: manual
owners:
- team: platform
created_at: '2026-05-20'
last_updated: '2026-05-20'
last_reviewed_at: '2026-05-20'
review_due_at: '2026-06-20'
review_cadence: 90d
human_summary: Operational runbook for keeping Infisical production secrets synchronized
  into Railway services through a native integration or fallback script.
machine_summary: Infisical Railway secret sync runbook covering native integration
  setup, verification, rollback, fallback CLI dry-run/apply flow, scoping, and failure
  handling.
source_of_truth: markdown_frontmatter
generated_from: null
audiences:
- engineer
- agent
- operator
systems:
- secrets-management
- infisical
- railway
related_docs:
  implements: []
  depends_on: []
  governed_by: []
  verified_by: []
  supersedes: []
  superseded_by: []
  related_to: []
disclosure_group: runbooks
source_paths:
  md: docs/operations/infisical-railway-sync.md
  html: docs/operations/infisical-railway-sync.html
metadata_quality:
  state: needs_human_review
  inferred_from:
  - .docs-pairs.yaml
  - existing document content
  review_required_fields:
  - owners
  - systems
  - related_docs
  - created_at
  - machine_summary
changelog:
- date: '2026-05-20'
  author: docs-metadata-backfill
  change_type: metadata_backfill
  summary: Added required metadata, review ownership, typed relationship fields, and
    initialized the page changelog.
  content_changed: false
  reviewers: []
  related_pr: null
order: 50
summary: Operational runbook for keeping Infisical production secrets synchronized
  into Railway services through a native integration or fallback script.
---

# Infisical → Railway secret sync

## Why this exists

Secrets live in Infisical (project `neura`, default environment `prod`)
as the single source of truth, but each Railway service (`neura-api`,
`neura-worker`, `neura-frontend`) keeps its own copy in Railway's
environment-variables table. When a new secret is added on Infisical the
Railway services don't see it until someone manually runs `railway variables`.
That gap caused a production 503 on the shotgun route when `OPENAI_API_KEY`
was added to Infisical but never propagated to Railway's `neura-api` service.
This doc covers the two ways to keep the two stores in sync: a native push
integration (preferred) and a fallback CLI script (`scripts/sync-secrets-to-railway.sh`).

## Option A — Native Infisical → Railway integration (recommended)

Use this for steady-state sync. Infisical pushes secret changes into Railway
automatically; no humans, no scripts.

### Set it up

1. Open <https://app.infisical.com> and switch to the **neura** project.
2. Go to **Projects → neura → Integrations**.
3. Search **Railway** in the integration list and click **Connect**.
4. Authorize Infisical with your Railway account via OAuth.
5. Select the source environment **`prod`**.
6. Select the target Railway project (Neura).
7. Bind each target service one by one:
   - `neura-api`
   - `neura-worker`
   - `neura-frontend`
8. Save. Infisical will perform an initial sync immediately.

### Verify

Add a throwaway secret on Infisical `prod`:

```bash
infisical secrets set --env=prod INTEGRATION_PROBE=1
```

Wait ~60s, then confirm it surfaces in Railway:

```bash
railway variable list --service neura-api --json | jq -r '.INTEGRATION_PROBE'
# expect: 1
```

Clean up:

```bash
infisical secrets delete --env=prod INTEGRATION_PROBE
```

### Rollback

In Infisical: **Integrations → Railway → Revoke**. The Railway environment
variables already pushed remain in place; Infisical just stops syncing new
changes.

### Constraint: per-environment binding

Each Railway environment (`production`, `preview-*`, ephemeral `pr-*`) needs
its own connector binding if you want it to inherit Infisical secrets.
The integration is configured per Railway environment, not per project. If
you spin up a long-lived `staging` Railway environment, bind it separately
(typically from an Infisical environment that imports `prod`).

## Option B — Fallback sync script

Use this when:

- Option A is not yet configured (the integration is still being set up).
- Option A is configured but stuck (rare; check Infisical's integration log).
- You need a one-shot push for an emergency — e.g. a missing key just caused
  a 5xx and you want to push the Infisical value to Railway in 30 seconds.

The script is `scripts/sync-secrets-to-railway.sh`. It reads every secret in
the chosen Infisical environment and sets the matching key+value on every
named Railway service. It is idempotent: secrets that already match are
skipped, and the diff is printed before any writes.

### Preflight

```bash
infisical user get token >/dev/null && echo OK
railway whoami
```

Both must succeed. The script refuses to run otherwise.

### Dry-run first

```bash
scripts/sync-secrets-to-railway.sh --dry-run
```

This prints one line per `(secret, service)` tuple:

- `ADD` — secret missing on Railway, will be created.
- `UPDATE` — secret present but value differs.
- `SKIP` — value already matches.
- `MISSING-FROM-INFISICAL` — exists on Railway only (informational; not touched).
  Railway system variables (`RAILWAY_*`, `DATABASE_URL` provisioned by the
  Railway Postgres plugin, etc.) live in this bucket on purpose.

**Read the diff before running for real.** In particular, look for `UPDATE`
lines on keys where Railway intentionally diverges from Infisical (e.g. a
local `MYSQL_HOST=localhost` in Infisical would overwrite Railway's
service-discovery URL). If you see such a row, fix Infisical first or run
with a narrower `--service=` scope.

### Apply

```bash
scripts/sync-secrets-to-railway.sh
```

Defaults to all three services (`neura-api`, `neura-worker`, `neura-frontend`)
and the `prod` Infisical environment. The script exits non-zero on the first
Railway write failure.

### Scoping

Useful when you want to push a specific secret to one service only — set the
key on Infisical first, then sync just that service. The script always writes
every Infisical key, so use `--service=` to limit the blast radius:

```bash
# Only neura-api (e.g. after adding OPENAI_API_KEY)
scripts/sync-secrets-to-railway.sh --service=neura-api

# Multiple services
scripts/sync-secrets-to-railway.sh --service=neura-api --service=neura-worker
```

A different Infisical environment:

```bash
scripts/sync-secrets-to-railway.sh --env=staging --dry-run
```

### Redeploy?

Not required. Railway auto-restarts the service when an environment variable
changes, within roughly 30 seconds. The script sets variables with
`--skip-deploys` to avoid double-redeploys when several keys change in a row;
the restart still happens at the end as part of the variable-change flow.

### Output anatomy

```
==> fetching Infisical secrets (env=prod)
    51 secrets in Infisical/prod
==> service: neura-api
ADD     neura-api :: OPENAI_API_KEY
SKIP    neura-api :: GITHUB_WEBHOOK_SECRET
UPDATE  neura-api :: SLACK_BOT_TOKEN
MISSING-FROM-INFISICAL neura-api :: RAILWAY_ENVIRONMENT
...
==> summary
    1 added, 1 updated, 49 skipped
```

## Future — CI drift guard

Wire `sync-secrets-to-railway.sh --dry-run` into a GitHub Action on
push-to-main. Fail CI if any secret would `ADD` or `UPDATE`, i.e. Railway
has drifted from Infisical. This is a follow-up and is not in scope for the
current change. Once Option A is live this guard becomes the canary for
"integration is broken"; until then it serves as a manual catch-up signal.
