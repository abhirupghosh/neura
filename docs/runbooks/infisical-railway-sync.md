---
doc_id: runbooks.infisical-railway-sync
title: Infisical to Railway Secret Sync
section: runbooks
type: runbook
doc_kind: runbook
status: maintained
sync_mode: manual
owners:
- team: platform
created_at: '2026-05-20'
last_updated: '2026-06-19'
last_reviewed_at: '2026-05-20'
review_due_at: '2026-06-20'
review_cadence: 90d
human_summary: Operational runbook for keeping Infisical production secrets synchronized into Railway services through a native integration or the repository fallback script.
machine_summary: Infisical Railway sync runbook documenting native integration setup, scripts/sync-secrets-to-railway.sh dry-run/apply behavior, service scoping, skip-deploys semantics, private GitHub build-token requirements for root Python services, drift verification, and rollback.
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
  related_to:
  - runbooks.agent-workbench-r2-setup
disclosure_group: procedure
metadata_quality:
  state: human_reviewed
  inferred_from: []
  review_required_fields: []
changelog:
- date: '2026-06-19'
  author: unified-intelligence-orchestrator
  change_type: updated
  summary: Documented the read-scoped GH_TOKEN build variable required by root
    Python Railway services to fetch the private harness dependency.
  content_changed: true
  reviewers: []
  related_pr: '289'
- date: '2026-05-23'
  author: docs-overhaul-runbook-author
  change_type: updated
  summary: Phase 2 polish - normalized disclosure_group to procedure and deduplicated changelog entries from Phase 1 migration.
  content_changed: false
  reviewers: []
  related_pr: null
- date: '2026-05-23'
  author: docs-overhaul-scaffolder
  change_type: updated
  summary: Migrated to docs/runbooks/ during Phase 1 of the documentation overhaul (project 012).
  content_changed: false
  reviewers: []
  related_pr: null
- date: '2026-05-20'
  author: codex
  change_type: updated
  summary: Grounded the runbook in scripts/sync-secrets-to-railway.sh and its tests, clarifying preflight, dry-run labels, stdin writes, service scoping, and rollback.
  content_changed: true
  reviewers: []
  related_pr: null
- date: '2026-05-20'
  author: docs-metadata-backfill
  change_type: metadata_backfill
  summary: Added required metadata, review ownership, typed relationship fields, and initialized the page changelog.
  content_changed: false
  reviewers: []
  related_pr: null
order: 50
summary: Operational runbook for keeping Infisical production secrets synchronized into Railway services through a native integration or the repository fallback script.
source_paths:
  md: docs/runbooks/infisical-railway-sync.md
  html: docs/runbooks/infisical-railway-sync.html
---

# Infisical to Railway Secret Sync

## Scope

Infisical `prod` is the source of truth for Neura secrets. Railway services still need their own environment variables, so this runbook covers the steady-state native integration and the repo fallback script at `scripts/sync-secrets-to-railway.sh`.

Use it when a new secret was added, a Railway service is missing a value, or a deployment fails because Railway drifted from Infisical.

## Severity

* **SEV-3** — single missing secret on a single service. Run the scoped dry-run + apply.
* **SEV-2** — Railway drifted from Infisical on multiple services (deploy 5xxs from missing env vars). Run the cross-service sync.
* **SEV-1** — sync script writes a wrong value (e.g. a stale local Infisical cache); deploy goes live with a bad secret. Treat as a [`production-rollback`](production-rollback.md) trigger.

## Prerequisites

- Infisical CLI logged in and authorized for project `neura`.
- Railway CLI logged in and linked to the Neura Railway project.
- `jq` installed.
- You know which Railway service needs the sync. Defaults are `neura-api`, `neura-worker`, and `neura-frontend`.

Quick checks:

```bash
infisical user get token >/dev/null && echo infisical-ok
railway whoami
jq --version
```

## Preferred Path: Native Infisical Integration

Use the native integration for steady-state propagation.

1. Open Infisical project `neura`.
2. Go to Integrations -> Railway.
3. Authorize Railway through OAuth.
4. Select source environment `prod`.
5. Bind the production Railway environment and each target service that needs imported secrets.
6. Save and let Infisical perform the initial sync.

Verify with a harmless probe:

```bash
infisical secrets set --env=prod INTEGRATION_PROBE=1
sleep 60
railway variable list --service neura-api --json | jq -r '.INTEGRATION_PROBE'
infisical secrets delete --env=prod INTEGRATION_PROBE
```

Expected output from the read step is `1`.

Rollback is revoking the Railway integration in Infisical. Already-synced Railway variables remain in place; only future propagation stops.

## Fallback Script

Use `scripts/sync-secrets-to-railway.sh` when the native integration is not configured, delayed, or suspect.

The script behavior is code-defined:

- Fetches `infisical secrets --env=<env> --output=json --silent`.
- Requires Infisical, Railway, and `jq`.
- Reads current Railway variables via `railway variable list --service <name> --json`.
- Prints one decision per `(secret, service)` tuple.
- Writes values with `railway variable set <KEY> --service <service> --stdin --skip-deploys`, so secret values are not placed in argv.
- Stops on the first failed Railway write.

### Dry Run

```bash
scripts/sync-secrets-to-railway.sh --dry-run
```

Decision labels:

| Label | Meaning |
|---|---|
| `ADD` | Infisical has the key and Railway does not. |
| `UPDATE` | Both have the key but values differ. |
| `SKIP` | Railway already matches Infisical. |
| `MISSING-FROM-INFISICAL` | Railway has a key that Infisical does not; informational only. |

Read every `UPDATE` before applying. Railway-provided keys such as `RAILWAY_*` and plugin-provisioned values can appear as `MISSING-FROM-INFISICAL` and should usually be left alone.

### Apply

```bash
scripts/sync-secrets-to-railway.sh
```

The default service set is:

- `neura-api`
- `neura-worker`
- `neura-frontend`

The default Infisical environment is `prod`.

### Scope The Blast Radius

For a single service:

```bash
scripts/sync-secrets-to-railway.sh --service=neura-api --dry-run
scripts/sync-secrets-to-railway.sh --service=neura-api
```

For multiple services:

```bash
scripts/sync-secrets-to-railway.sh \
  --service=neura-api \
  --service=neura-worker
```

For a non-prod environment:

```bash
scripts/sync-secrets-to-railway.sh --env=staging --dry-run
```

## Private Git Build Token

The root Python image used by `neura-api` and `neura-worker` fetches the private
`neura-harness` dependency during Docker build. Those services need a
read-scoped `GH_TOKEN` Railway build variable synced from Infisical or set
directly in Railway. The token is consumed by the Docker builder stage and is
not needed by `neura-frontend` or `neura-share`.

If a clean Railway build fails while fetching `axon-harness` with an error like
`could not read Username for 'https://github.com': terminal prompts disabled`,
run a scoped secret sync for `neura-api` and `neura-worker`, then redeploy those
services. Keep the token read-only, service-scoped, and out of PR comments,
logs, and command output.

## Expected Output

```text
==> fetching Infisical secrets (env=prod)
    51 secrets in Infisical/prod

==> service: neura-api
ADD     neura-api :: OPENAI_API_KEY
SKIP    neura-api :: GITHUB_WEBHOOK_SECRET
UPDATE  neura-api :: SLACK_BOT_TOKEN
MISSING-FROM-INFISICAL neura-api :: RAILWAY_ENVIRONMENT

==> summary
    1 added, 1 updated, 49 skipped
```

In dry-run mode the summary ends with `(dry-run: no changes were made)`.

## Redeploy Behavior

The fallback script passes `--skip-deploys` for each variable write to avoid one redeploy per key. Railway still applies environment-variable changes; if the service does not automatically restart after the batch, manually redeploy the affected service.

For an outage fix, verify the application endpoint after variables are visible in Railway rather than assuming a restart completed.

## Rollback

1. Put the previous value back in Infisical `prod`.
2. Run a scoped dry-run against the affected service.
3. Apply only after confirming the diff is the intended rollback.
4. Verify the service health endpoint or the failed production route.

Do not set divergent long-term Railway values by hand unless the service intentionally differs from Infisical and that exception is documented.

## Test Coverage

`tests/scripts/test_sync_secrets_to_railway.sh` uses mocked `infisical` and `railway` binaries to cover:

- dry-run prints `ADD`, `UPDATE`, `SKIP`, and `MISSING-FROM-INFISICAL` without calling `railway variable set`;
- live mode writes only `ADD` and `UPDATE` keys;
- empty `--service=` is rejected;
- `--help` exits cleanly.

Run it after changing the script:

```bash
tests/scripts/test_sync_secrets_to_railway.sh
```

## Escalation

* **SEV-1 trigger**: sync wrote a wrong value to production Railway and the service is now using it. Route to [`production-rollback`](production-rollback.md).
* **SEV-2 trigger**: cross-service drift causing deploy failures. Notify on-call; the sync is the cheaper fix than per-service Railway dashboard edits.
* **Code ownership**: `scripts/sync-secrets-to-railway.sh` owned by `platform`. The native Infisical-Railway integration is configured in Infisical's dashboard.
* **Related**: [`secret-rotation`](secret-rotation.md) (rotation flows that depend on this sync), [`agent-workbench-r2-setup`](agent-workbench-r2-setup.md).
