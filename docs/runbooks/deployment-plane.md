---
doc_id: runbooks.deployment-plane
title: Deployment plane operations
section: runbooks
type: runbook
doc_kind: runbook
status: active
sync_mode: manual
owners:
- team: platform
created_at: '2026-10-07'
last_updated: '2026-10-07'
last_reviewed_at: '2026-10-07'
review_due_at: '2027-01-05'
review_cadence: 90d
human_summary: Safely inspect advisory deployment evidence and verify the foundation locally with all collection and canary schedules disabled.
machine_summary: Disabled deployment plane operations, signed identity troubleshooting, local migration tests and explicit expired-only retention cleanup.
source_of_truth: markdown_frontmatter
generated_from: null
audiences: [engineer, operator, agent]
systems: [deployment-plane, database]
related_docs:
  implements: []
  depends_on: [reference.deployment-plane]
  governed_by: []
  verified_by: []
  supersedes: []
  superseded_by: []
  related_to: []
disclosure_group: procedure
source_paths:
  md: docs/runbooks/deployment-plane.md
metadata_quality:
  state: needs_human_review
  inferred_from: [implementation]
  review_required_fields: [owners]
changelog:
- date: '2026-10-07'
  author: devin
  change_type: created
  summary: Added disabled-by-default local verification and operator procedure.
  content_changed: true
  reviewers: []
  related_pr: null
---

# Deployment plane operations

## Scope

Main application DB, advisory read surfaces and local evidence writes only. This
procedure authorizes **no** deployment, promotion, rollback, production migration,
feature mutation, human-account canary or business write. `deployment_evidence` is
registered in the existing automation runner; no active schedule is installed.
`DEPLOYMENT_PLANE_COLLECTION_ENABLED=false`, project collection false,
and canary schedules false are the defaults. Production identity, isolated fixture,
cadence and thresholds still require approval; references alone do not enable runs.
`DEPLOYMENT_PLANE_EXECUTION_GRANTS` is an empty-default, typed process allowlist,
not an owner-editable binding. Before credential access or network execution it
must bind the exact project, stored actor and action: canary registration plus the
complete definition and digest (identity, fixture, credential references, origins
and topology); GitHub integration ID/config digest, repository, account and exact
installation; Railway integration ID/config digest, exact partition and token
reference/kind. Policy automation also needs a registration-bound grant. Grant
definitions contain references only, never secret values. Changed bindings or
definitions require fresh operator approval; all existing process/project gates
still apply. Direct trusted in-process collectors remain separate from automation.

## Alert / signal

401/404/503 on the dedicated API, a 409 receipt conflict, empty or stale evidence,
or a consumer treating deployment success as readiness. See the complete
[contract](../reference/deployment-plane.md) before diagnosing provider behavior.

## Severity

- SEV-1: confirmed project isolation failure or secret retained in evidence; stop
  ingestion and escalate to platform on-call. Never expose the affected value.
- SEV-2: evidence integrity failure or API unavailable for a configured project.
- SEV-3: intentionally disabled/unbound project or expected missing evidence.

## Cause per flavor and recovery

### Missing identity / membership / database

1. Use a personal API token or the trusted proxy with a dedicated identity signing
   key distinct from its bearer. Expected: authenticated user exists and is active.
   Never print bearer/signing key; credentials stay in Infisical/injected environment.
2. Inspect the stored user's project membership using approved operator tools.
   Expected: read access needs membership; config/receipt writes need owner or
   stored admin **and membership**. Do not grant global-token bypass or trust
   forwarded role/email headers. An operator-verified `auth_user_id` link is required
   when the signed auth ID differs from the users primary key.
3. For 503, inspect main DB connectivity/migration head through normal deployment
   operations. Expected: a connected main pool and migration 081. Do not migrate a
   production database under this runbook; obtain the normal deployment approval.

### Empty, stale or conflicting evidence

Keep every collection/canary gate off until activation is separately approved.
The existing `deployment_evidence` automation requires process, project and
operator opt-ins; canaries additionally require the process canary flag, matching
immutable definition, isolated identity/fixture, cadence and approved HTTPS topology.
Production schedules remain disabled. Preview has no canary definitions.

Use `/registrations` to inspect source/policy/canary provenance and `/assessments`
to inspect aggregate historical shadow decisions. These are separate from service
receipts; `would_allow` does not mean ready or authorize promotion. Assessment reads
support `known_at` ingestion and `as_of` evaluation bounds with keyset pagination.

1. Read project `/deployment-plane/config` and `/snapshot`. Expected: disabled or
   unbound projects return empty data and unknown readiness/coverage, not green.
2. Compare exact release manifest repository/full commit/service/environment with
   receipt target. Expected: no branch-head or short-SHA joins. Provider deployment
   success and reported SHA alone never prove runtime/readiness.
3. Use `as_of` (source observed time) and `known_at` (ingestion knowledge time)
   on history reads. Expected: late evidence is absent from earlier knowledge views.
4. For 409, compare the normalized producer/source-event/time identity without
   printing raw provider payloads. Expected: exact retries return the existing row;
   changed original facts remain rejected. A genuine later provider transition
   appends with its later observed time, never rewrites earlier receipts.
5. Do not enable production canaries as a recovery shortcut. Expected: schedule
   enablement is rejected by the foundation contract. The first eventual journey
   is sign in → Feed/tickets → read an isolated fixture ticket, with no business writes.

### Local validation and migration recovery

1. Install repo dependencies using `uv sync --extra dev`. Provide a disposable local
   Postgres with pgvector installed (the existing full migration chain needs it).
   Expected: no external DB or provider credentials used.
2. For a local-only DB, inject `DATABASE_URL` and run:

   ```bash
   uv run alembic upgrade head
   uv run alembic downgrade 079_comment_objective_v2
   uv run alembic upgrade head
   ```

   Expected: 080 creates four tables, rollback drops only plane tables/function,
   and re-upgrade succeeds. Downgrade destroys all stored plane history, so this
   rollback exercise is **local only**. Root config and the existing
   `-c src/neura/db/migrations/alembic.ini` target the same active main tree.
3. Inject `DEPLOYMENT_PLANE_TEST_DSN` pointing to local Postgres, then run:

   ```bash
   GITHUB_WEBHOOK_SECRET=ci-test-secret uv run pytest tests/test_deployment_plane*.py -q
   uv run ruff check src/neura/deployment_plane src/neura/db/repositories/deployment_plane_repo.py
   uv run neura docs check --format json
   ```

   Expected: tests create/drop uniquely named disposable schemas, refusing remote
   DSNs. Without explicit DSN, DB tests skip; do not call that full SQL verification.

### Retention cleanup

1. Review `observation_retention_days` (30–3650, default 90) in project config.
   Expected: expiry is fixed at ingestion, so config changes never rewrite past facts.
2. Call `await repo.prune_expired(project_id, actor_user_id, limit=100)` through
   approved local/operator code. Expected: only this member-authorized project's
   expired observations are removed, at most 100 per invocation. No automatic job
   or production schedule is registered. Release/config history remains durable.
3. Keep missing or retained-history gaps unknown. Expected: cleanup never fabricates
   passing receipts or reclassifies an old deployment as ready.

## Escalation

Platform owner handles identity mappings, DB availability and integrity failures.
The final integrator handles collector/queue wiring after review and approval;
provider/canary/dependency/policy workers must not modify shared Settings or enable
cron independently. Do not query provider variable values to diagnose missing access.

## Changelog

2026-10-07: foundation runbook; collection and schedules disabled, no live runs.
