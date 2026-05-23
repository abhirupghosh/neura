---
doc_id: decisions.0016-github-app-auth-model
title: 0016. GitHub App Auth Model (vs PAT)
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
human_summary: Neura authenticates to GitHub as a GitHub App, not via personal access
  tokens. App auth mints a per-installation token scoped to one organization with
  explicit permissions and 1-hour expiry; tokens are cached in Redis under installation
  keys. Encrypted private key lives in DB; JWT is minted on demand and exchanged for
  an installation token.
machine_summary: github/app_auth.py implements GitHub App auth — encrypted GITHUB_APP_PRIVATE_KEY
  decrypted at use site, signed RS256 JWT (10-min lifetime) exchanged for an installation
  token via POST /app/installations/{id}/access_tokens. Installation tokens cached
  in Redis via github_app_install_token key with TTL slightly under 1 hour. Two repos
  abstract config — github_app_config_repo (registered config providers) and github_app_installations_repo
  (DB-backed installation lookup).
source_of_truth: markdown_frontmatter
generated_from: null
audiences:
- engineer
- agent
- reviewer
- operator
systems:
- github
- auth
related_docs:
  implements: []
  depends_on: []
  governed_by: []
  verified_by: []
  supersedes: []
  superseded_by: []
  related_to:
  - decisions.0002-agent-backend-choice
  - decisions.0014-infisical-secrets-management
disclosure_group: decisions
source_paths:
  md: docs/decisions/0016-github-app-auth-model.md
  html: docs/decisions/0016-github-app-auth-model.html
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
  summary: Authored ADR body — GitHub App auth (per-installation scoped tokens) instead
    of personal access tokens; JWT-mint-then-exchange flow with Redis-cached installation
    tokens.
  content_changed: true
  reviewers: []
  related_pr: null
order: 160
summary: Architecture decision — Neura authenticates to GitHub as a GitHub App with
  per-installation scoped tokens; PAT auth is deprecated.
---

# 0016. GitHub App Auth Model (vs PAT)

> **Companion HTML:** [0016-github-app-auth-model.html](0016-github-app-auth-model.html)

- Status: accepted
- Decision date: 2026-Q2 (commit `b927228` — "feat(github-app): migrate from OAuth App to GitHub App (NEURA-485)", PR #53)
- Deciders: @abhirup
- Linear: [NEURA-485](https://linear.app/platform/issue/NEURA-485)
- Shipped surface: `src/neura/github/app_auth.py`, `src/neura/github/client.py`, `src/neura/github/installation_webhook.py`

## Context

Neura's GitHub integration started with a personal access token (PAT) belonging to one engineer. The constraints that broke that model:

- **Per-repo scope.** A PAT has broad scopes that apply to every repo the issuing user can access. Neura needed scope-by-installation — one customer's installation should not see another's repos via Neura's token.
- **Rate limits.** PAT requests count against the user's 5000/hour limit. Neura's PR-review flow can spike at 1000+ requests/hour during a busy day; the PAT was choking on rate limits multiple times per week.
- **Audit trail.** PAT requests show up as the engineer's identity in GitHub's audit log. There was no way to distinguish "Abhirup committed manually" from "Neura's PR review bot committed."
- **Rotation.** Rotating a PAT meant updating every place it was configured (Railway, GitHub Actions, local `.env`) — a manual chore that was easy to fumble.
- **Marketplace listing.** Future Neura distribution via the GitHub Marketplace requires GitHub App registration — PATs are not a valid product distribution path.

GitHub Apps solve every one of these. Tokens are per-installation, scoped to a single org's permissions; rate limits are per-installation (5000/hour each); audit-log identity is "Neura"; rotation is automatic (1-hour tokens); Marketplace-ready.

## Decision

Neura authenticates to GitHub as a GitHub App. Per-installation tokens are minted on demand from a signed JWT, cached in Redis, and used by all GitHub API calls. PAT auth is removed from production paths; the legacy code is deleted.

### §1 — App identity via signed JWT

[`src/neura/github/app_auth.py`][app-auth] holds the App's private key (encrypted at rest in `GITHUB_APP_PRIVATE_KEY` via Infisical, decrypted at use site). A JWT is minted per request that needs to identify *as the App* (not as an installation):

- Algorithm: RS256.
- Lifetime: 10 minutes (max allowed by GitHub).
- Claims: `iss = GITHUB_APP_ID`, `iat = now`, `exp = now + 10min`.

The JWT identifies Neura-the-App. It is *not* used to make repo API calls — those need an installation token.

### §2 — Installation token mint via JWT exchange

For repo-level API calls, Neura mints an installation token by POST-ing the App JWT to `/app/installations/{installation_id}/access_tokens`. The response carries a token (`ghs_…`) and an expiry (1 hour from issue). The token is scoped to the installation's permissions and repository selection — set once during App installation, can be modified by the customer.

### §3 — Token cache in Redis with TTL

Installation tokens cache in Redis under the key namespace `github_app_install_token` (see `src/neura/redis_keys.py`). TTL is slightly under 1 hour to give a safety window for callers to use the token before GitHub expires it. A second concurrent caller within the TTL window reuses the cached token; cache miss falls through to JWT exchange.

### §4 — Two repositories abstract config and installation lookup

The auth module registers two callable providers at module load:

- `github_app_config_repo` — returns the App config (private key, ID) from DB or env. Today reads from `settings.GITHUB_APP_PRIVATE_KEY` and `settings.GITHUB_APP_ID`; the DB-backed path is plumbed for future per-tenant App distribution.
- `github_app_installations_repo` — looks up installation ID by repo/org. Cached in Redis per repo.

The two-repo seam means the auth flow does not hard-depend on env-var-only config — a future "Bring Your Own App" customer flow can flip the DB-backed path on without touching auth logic.

### §5 — Failure modes have explicit error classes

- `CredentialDecryptionError` — private key fails to decrypt (rotated key, corrupted Infisical entry).
- Installation not found in the installations repo — logged as `github_app.installation_lookup_failed` and treated as no-op (we don't want to fail noisily when a repo we don't have an installation for sends a webhook).
- App config not found — logged as `github_app.config_lookup_failed` and propagated as a 5xx (configuration issue, not a routine condition).

### §6 — Webhook signature verification uses the App's webhook secret

Inbound GitHub webhooks (`POST /webhooks/github`) verify via HMAC against `GITHUB_WEBHOOK_SECRET`. This is the App-level secret set in the App's settings, separate from the per-installation tokens. See `src/neura/server/webhooks/github.py`.

## Consequences

### Positive

- Rate limits are per-installation, scaling linearly with customer count — Neura's PR-review burst load no longer chokes a shared PAT.
- Audit log shows "Neura" as the actor — operators can attribute changes correctly.
- Token rotation is automatic (1-hour cycle); leaked installation tokens have bounded blast radius.
- Per-customer permission scoping protects customer A from seeing customer B's repos via Neura's auth.
- Marketplace-ready architecture for future product distribution.

### Negative

- The JWT-then-exchange flow adds latency on cache miss (~200ms p99 for the exchange). Redis cache hides this from the hot path but cold-start traffic feels it.
- The encrypted private key adds a layer of crypto-in-prod that must be operated carefully. Key rotation requires uploading a new key to Infisical and waiting for caches to expire.
- Per-installation tokens mean multi-installation workflows (rare) need explicit installation_id threading through every call site. The client wrapper handles this transparently but agents must pick the right repo context.
- The two-repo seam is over-engineering for v1's single-installation case but is in place for future multi-installation use.

### Neutral

- The legacy OAuth App auth flow (commit predates `b927228`) is removed. Old PRs that referenced the OAuth callback have been re-pointed to the App's user-facing setup URL.

## Alternatives considered

1. **Personal access tokens (status quo before NEURA-485).** Rejected for the reasons in Context. Rate limits, scoping, audit-trail attribution, and rotation are all worse.
2. **OAuth App.** Considered. OAuth Apps act on behalf of users, not as an independent actor. Auth flows still tie back to a user's permissions; rate limits are still per-user. The bot identity for audit logs is wrong. Rejected.
3. **Fine-grained PATs.** Considered. They tighten the scoping but inherit the per-user rate limit and audit attribution issues. Rejected — App is strictly better.

## Implementation outline

1. `src/neura/github/app_auth.py` holds JWT minting, installation token exchange, Redis cache, and the two repo seams.
2. `src/neura/github/client.py` is the high-level API client; every method gets an installation_id and resolves a token via `app_auth`.
3. `src/neura/github/installation_webhook.py` handles the App's installation lifecycle webhooks (installation_created, installation_deleted, permissions_changed).
4. Settings: `GITHUB_APP_ID`, `GITHUB_APP_PRIVATE_KEY` (encrypted via Infisical), `GITHUB_WEBHOOK_SECRET`.
5. Redis: `github_app_install_token` namespace per installation_id.
6. Tests at `tests/github/test_app_auth.py`, `tests/github/test_client.py` cover JWT shape, installation token exchange, cache behavior, and error classes.

## Open questions

- Whether to expose installation health on `/healthz` (e.g., "X installations have failing token mints"). Today a failing installation is logged but invisible to ops dashboards.
- Multi-installation per-tenant routing — today the installation_id is resolved from repo metadata; per-tenant config would let one tenant span multiple installations.
- Key rotation operational drill — we haven't rotated the App private key end-to-end in production. Tracking as a security follow-up.

[app-auth]: ../../src/neura/github/app_auth.py
