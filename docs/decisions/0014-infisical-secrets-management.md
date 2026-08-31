---
doc_id: decisions.0014-infisical-secrets-management
title: 0014. Infisical Secrets Management
section: decisions
type: adr
doc_kind: adr_madr
status: accepted
sync_mode: manual
owners:
- team: platform
created_at: '2026-05-23'
last_updated: '2026-05-23'
last_reviewed_at: '2026-05-23'
review_due_at: '2026-08-23'
review_cadence: 90d
human_summary: All Neura secrets live in Infisical (project neura, workspace
  ***REMOVED***). The prod environment is the single source
  of truth — dev and staging import-from-prod. Local dev runs commands through `infisical
  run -- <cmd>`; .env files are deprecated for new work. CI authenticates via machine
  identity and uses `infisical run` or `infisical export`.
machine_summary: Infisical adopted as single source of truth for secrets. .infisical.json
  at repo root pins workspaceId and defaultEnvironment=prod. dev/staging environments
  use secret-imports from prod so values resolve via one canonical environment. Read
  — `infisical secrets get <KEY> --env=prod --plain`. Write — `infisical secrets set
  --env=prod KEY=value`. Sync to Railway via scripts/sync-secrets-to-railway.sh. CI
  uses machine-identity auth.
source_of_truth: markdown_frontmatter
generated_from: null
audiences:
- engineer
- agent
- reviewer
- operator
systems:
- secrets
- deployment
- ci
related_docs:
  implements: []
  depends_on: []
  governed_by: []
  verified_by: []
  supersedes: []
  superseded_by: []
  related_to: []
disclosure_group: decisions
source_paths:
  md: docs/decisions/0014-infisical-secrets-management.md
  html: docs/decisions/0014-infisical-secrets-management.html
metadata_quality:
  state: human_reviewed
  inferred_from: []
  review_required_fields: []
changelog:
- date: '2026-05-23'
  author: docs-overhaul-scaffolder
  change_type: created
  summary: Scaffolded empty stub during Phase 1 of docs overhaul (project 012).
  content_changed: false
  reviewers: []
  related_pr: null
- date: '2026-05-23'
  author: docs-overhaul-adr-author
  change_type: created
  summary: Authored ADR body — Infisical as single source of truth for secrets with
    prod-environment canonical resolution and dev/staging import-from-prod chain.
  content_changed: true
  reviewers: []
  related_pr: null
order: 140
summary: Architecture decision — Infisical is Neura's single source of truth for secrets;
  prod is canonical, dev/staging import from prod.
---

# 0014. Infisical Secrets Management

> **Companion HTML:** [0014-infisical-secrets-management.html](0014-infisical-secrets-management.html)

- Status: accepted
- Decision date: 2026-Q1 (commit `aac1f47` — "chore(secrets): adopt Infisical as single source of truth")
- Deciders: @abhirup
- Historical ticket: none
- Shipped surface: `.infisical.json`, `scripts/sync-secrets-to-railway.sh`, CLAUDE.md § Environment Variables

## Context

Neura's pre-Infisical secret management was a hand-managed `.env` file with secrets sprinkled into Railway via the web UI. The pain points compounded:

- **No single source of truth.** Railway's secret view, the local `.env`, and the developer's `~/.zshrc` all carried "the" value for `OPENROUTER_API_KEY`. When values drifted (rotation, typo), the resulting failure was "works on my machine."
- **No audit trail.** Who rotated `SLACK_BOT_TOKEN` last week and to what value? No record.
- **No environment promotion.** Promoting a value from dev → staging → prod meant re-entering it three times. Easy to typo; easy to forget one environment.
- **CI duplication.** GitHub Actions stored its own copy of the secret set, divergent from Railway and `.env`.
- **No machine-identity model.** CI authentication used a personal access token tied to one engineer; rotating a person off the team forced rotating every CI secret.

Infisical solved each of these in a managed product: per-environment secret stores, secret-imports between environments, an audit log, a CLI (`infisical secrets get/set/export`), and machine identities for CI.

## Decision

Adopt Infisical as Neura's single source of truth for secrets. The repo is linked to Infisical project `neura` (workspace `***REMOVED***`) via `.infisical.json` at repo root with `defaultEnvironment: prod`. The `prod` environment holds canonical values; `dev` and `staging` use Infisical's secret-imports to inherit from `prod` so there is one canonical resolution chain.

### §1 — `.infisical.json` pins the project and default environment

```json
{
  "workspaceId": "***REMOVED***",
  "defaultEnvironment": "prod"
}
```

Every developer's machine, every CI job, and every local script resolves the same project from this file. There is no per-machine project linkage.

### §2 — `prod` environment is canonical; `dev`/`staging` import from `prod`

The unusual choice — most teams have separate per-environment values — is intentional for v1 single-tenant deployments where there is no behavioral divergence between dev, staging, and prod. Every environment resolves to the same effective set of values. Adding a per-environment override (e.g., a different `SLACK_BOT_TOKEN` for a staging Slack workspace) is a one-time override on `staging` only; the default still resolves from `prod`.

When dev/staging diverge from prod in v1.x (e.g., dedicated staging Slack workspace), per-environment values land on the divergent environment directly. Never set values on dev/staging if they're meant to match prod — that defeats the import chain.

### §3 — `infisical run` is the canonical local-dev command

Every command that needs env vars runs through `infisical run -- <cmd>`:

```bash
infisical run -- uv run uvicorn neura.main:app
infisical run -- uv run pytest
infisical run -- alembic upgrade head
```

This injects secrets as env vars for the subprocess without touching the parent shell. `.env` files are deprecated for new work; legacy `.env` paths still work but should not be the source of new secrets.

### §4 — CI authenticates via machine identity

GitHub Actions and Railway both authenticate to Infisical via machine identities (not personal tokens). Rotating an engineer off the team has zero impact on CI or production secret resolution. The machine identity credentials are themselves stored as GitHub Actions secrets (the one secret that can't be in Infisical — chicken-and-egg).

### §5 — `scripts/sync-secrets-to-railway.sh` mirrors values to Railway

Railway's runtime needs the secrets as env vars at deploy time. `infisical export` produces an env-shaped output that the sync script feeds to `railway variables set`. The sync is run on demand by an operator (not on every push) because Railway has its own deploy cycle and we don't want every Infisical edit to redeploy.

### §6 — `.env.example` documents shape; `.env` is gitignored

`.env.example` enumerates every required and optional env var with a short comment. It documents shape — not values. Local development reads from `infisical run`, not from a hand-populated `.env`; an `.env` file in the repo is a process smell.

## Consequences

### Positive

- Single canonical source for secrets eliminates the "which copy is right?" debugging path.
- Per-secret audit log shows who changed what when — a missing capability before Infisical.
- Machine identities for CI mean engineer turnover does not cascade into secret rotation.
- The `infisical run -- <cmd>` pattern is dev-machine ergonomic — secrets are present for the subprocess and gone for the shell.
- Promoting a value to a new environment is one secret-import edit, not three set-secret calls.

### Negative

- One more service dependency. Infisical outage means local `infisical run` calls fail; production runtime is unaffected (Railway has its own copy from the last sync), but new deploys block.
- The bootstrap problem (Infisical needs a credential to start) is solved with the machine-identity-secret-in-GitHub-Actions; that one secret needs its own rotation discipline.
- New contributors learn two CLIs (Infisical + Railway) before they can run the app.
- The `prod`-canonical scheme is non-standard; engineers expecting per-environment values will find dev/staging "empty" until they look closer.

### Neutral

- Infisical's secret-versioning is enabled but rarely used in practice; rollback via version is available if needed.

## Alternatives considered

1. **Continue with Railway-managed env vars + local `.env`.** Rejected — the pre-Infisical pain points are exactly what we wanted to solve. No audit, no machine identity, no promotion.
2. **HashiCorp Vault.** Considered. Rejected for v1 — Vault's operational complexity (unseal procedure, audit logging, lease management) is unearned at our scale. Revisit if compliance posture demands it.
3. **AWS Secrets Manager / GCP Secret Manager.** Rejected — we have no cloud provider footprint (Railway hosts compute). Adopting one of these would mean adopting the rest of the provider too.
4. **Doppler.** Comparable to Infisical functionally. Infisical chosen because of strong CLI ergonomics, OSS option as fallback, and lower cost at v1 volume.

## Implementation outline

1. `.infisical.json` at repo root pins workspaceId + defaultEnvironment.
2. Every README / runbook / CLAUDE.md command that exports env vars is rewritten to use `infisical run -- <cmd>`.
3. CI workflows (`.github/workflows/*`) authenticate via the `INFISICAL_TOKEN` machine identity GitHub Actions secret and use `infisical run` or `infisical export`.
4. `scripts/sync-secrets-to-railway.sh` is the on-demand Infisical → Railway sync (operator runs after secret changes).
5. `.env.example` is the documentation surface; `.env` is gitignored and discouraged for new work.

## Open questions

- Whether to auto-sync Infisical → Railway on every Infisical secret change (currently manual). Would tighten deploy reactivity but couples deploys to secret edits.
- Whether to enforce secret rotation cadence (e.g., quarterly auto-rotate of long-lived API keys). Today rotation is ad-hoc; tracked as a security follow-up.
- Whether to expose a "secret deprecation" workflow (mark a secret unused, alert on read attempts) — Infisical supports it; we don't use it yet.
