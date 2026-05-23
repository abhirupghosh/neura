---
doc_id: runbooks.seed-preview-postgres
title: "Runbook — Seed Preview Postgres"
section: runbooks
type: runbook
doc_kind: runbook
status: validated
sync_mode: manual
owners:
- team: platform
created_at: '2026-05-23'
last_updated: '2026-05-23'
last_reviewed_at: '2026-05-23'
review_due_at: '2026-08-21'
review_cadence: 90d
human_summary: Runbook for seeding a Railway preview environment's Postgres with users and test data — covering the lightweight scripts/seed_users.py path, the agent-slot path, and the deep production-dump replay (routes to railway-preview-postgres-seeding).
machine_summary: Seed preview Postgres runbook covering three flavors — scripts/seed_users.py (3 default accounts via Alembic migration 005), scripts/seed-agent-user.py (agent-slot accounts via agent-env.sh), and production-dump replay (routes to railway-preview-postgres-seeding via pg_dump/pg_restore); ensures preview Postgres is provisioned before seeding.
source_of_truth: markdown_frontmatter
generated_from: null
audiences:
- engineer
- agent
- operator
systems:
- database
- railway
- preview-environments
related_docs:
  implements: []
  depends_on: []
  governed_by: []
  verified_by: []
  supersedes: []
  superseded_by: []
  related_to:
  - runbooks.railway-preview-envs
  - runbooks.railway-preview-postgres-seeding
  - runbooks.railway-postgres-cutover
disclosure_group: procedure
source_paths:
  md: docs/runbooks/seed-preview-postgres.md
  html: docs/runbooks/seed-preview-postgres.html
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
  author: docs-overhaul-runbook-author
  change_type: updated
  summary: Authored body content during Phase 2 of docs overhaul.
  content_changed: true
  reviewers: []
  related_pr: null
order: 80
summary: Runbook for seeding a Railway preview environment's Postgres with users and test data.
---

# Runbook — Seed Preview Postgres

> **Companion HTML:** [seed-preview-postgres.html](seed-preview-postgres.html)

## Scope

Covers populating a Railway preview environment's Postgres with the
minimum data an agent/engineer needs to exercise authenticated flows
end-to-end. Three flavors:

1. **Default users only** — three seed accounts via
   [`scripts/seed_users.py`][seed-users-script]. Cheapest path; matches
   what Alembic migration `005_seed_users.py` lands in production.
2. **Agent-slot user** — disposable test users keyed by agent slot via
   [`scripts/seed-agent-user.py`][seed-agent-script]. Used by
   `scripts/agent-env.sh` to give each parallel agent worktree its own
   user.
3. **Full production replay** — `pg_dump` from production + `pg_restore`
   into preview, then Alembic. Highest fidelity. Routes to
   [`railway-preview-postgres-seeding`][preview-seeding] for the
   `scripts/seed-preview-postgres-from-production.sh` flow.

**Out of scope:** provisioning the preview Postgres itself (covered by
[`railway-preview-envs`][preview-envs] §"What works in a preview env"
— previews boot in degraded-mode by default; this runbook assumes
the preview Postgres has already been deployed).

## Alert / signal

Reach for this runbook when:

* **Triggered** — you opened a PR, the preview env booted in
  `NEURA_SKIP_DB_LIFESPAN` degraded mode, and you need a working DB
  to test an auth-gated or DB-touching change.
* **Triggered** — running the agent-deploy slot harness
  (`scripts/agent-deploy.sh`) which expects a `neura__agent_<N>`
  database to exist with a slot-specific user.
* **Routine** — refresh stale preview data after several days; the
  prod snapshot drifts.

Operator-side signals:

* `curl https://neura-api-pr-<N>.up.railway.app/health` returns 200
  but a chat send returns `external/db_not_configured`.
* `SELECT count(*) FROM users;` against the preview Postgres returns
  `0`.
* `railway logs --service neura-api --environment <preview>` shows
  `pool.connection_failed` (preview Postgres not provisioned at all —
  this runbook doesn't help; go to
  [`railway-preview-envs`][preview-envs]).

## Severity

* **SEV-3** — preview Postgres has no users; can't run E2E. Run the
  default-users flavor.
* **SEV-2** — preview Postgres has stale data older than 1 week and
  a current PR depends on a recent schema/data interaction. Run the
  full production replay.
* **SEV-1** — N/A. Preview environments never carry production
  impact; treat all failures as SEV-3 unless you accidentally
  pointed a preview at production Postgres (in which case this is a
  data integrity issue — escalate to
  [`production-rollback`][prod-rollback] "Data corruption" flavor).

## Cause: empty preview — needs default users

**Diagnosis.** A freshly-provisioned preview Postgres has Alembic
schema (migration 005 ran via app startup) but `users` is empty, OR
the migration was rolled back, OR the database was reset.

**Recovery.**

1. **Confirm Postgres is reachable from your workstation.** Get the
   preview's public URL:
   ```bash
   railway link --project neura --environment neura-pr-<N>
   PG_URL="$(railway variables --service Postgres --kv \
     | awk -F= '/^DATABASE_PUBLIC_URL=/{print $2}')"
   psql "$PG_URL" -c "SELECT version();"
   ```
2. **Run the seed script.** It pings the database via
   `DATABASE_URL` or `POSTGRES_*` env vars:
   ```bash
   DATABASE_URL="$PG_URL" uv run python scripts/seed_users.py
   ```
   Expected output: three rows inserted (
   `abhirup.ghosh@abhirupghosh.com`, `test@abhirupghosh.com`,
   `agent@abhirupghosh.com`).
3. **Or run it from inside the preview's Railway service context:**
   ```bash
   railway run --service neura-api uv run python scripts/seed_users.py
   ```
4. **Verify:**
   ```bash
   DATABASE_URL="$PG_URL" uv run python scripts/seed_users.py --list
   ```
   Expected: 3 rows. Passwords are from the table in
   `CLAUDE.md` "Seed Users" section.

If the seed fails because users already exist with mismatched
passwords (e.g. someone changed them), use `--reset` to regenerate
bcrypt hashes:

```bash
DATABASE_URL="$PG_URL" uv run python scripts/seed_users.py --reset
```

## Cause: agent slot needs a user

**Diagnosis.** You're running an agent in a parallel slot (per
[`scripts/agent-env.sh`][agent-env-script], the harness for parallel
worktrees) and the slot-specific `neura__agent_<N>` database is
empty. The slot expects a dedicated user.

**Recovery.**

1. **Run the slot seed.** The script reads `POSTGRES_DATABASE` from
   env and writes the user to that database:
   ```bash
   POSTGRES_DATABASE=neura__agent_<N> \
     uv run python scripts/seed-agent-user.py \
     --slot agent-<N> \
     --password "$(openssl rand -base64 24)"
   ```
   The script prints JSON with the created user details. Capture
   the JSON; it's consumed by `scripts/agent-env.sh` downstream.
2. **Verify** by querying the slot DB directly.

## Cause: preview needs realistic production data

**Diagnosis.** Default users + empty rest of schema isn't enough.
The PR exercises chat history, org-brain queries, or complex
flows — you need realistic data.

**Recovery.**

**Route to** [`railway-preview-postgres-seeding`][preview-seeding].
That runbook covers the
`scripts/seed-preview-postgres-from-production.sh` flow:
production `pg_dump` → preview `pg_restore --clean --if-exists` →
preview-branch Alembic `upgrade head`. Pay attention to:

* The script **refuses** to restore into production or into the same
  URL it dumped from (preview-only).
* The restored data is real production rows — treat preview envs as
  sensitive.
* Use `--skip-migrations` only for a raw data refresh where schema
  changes are not desired.
* Maintainers can also run the **Seed Preview Postgres** GitHub
  Actions workflow with a configured `RAILWAY_TOKEN` secret.

Return here only if the production-replay path fails and you need
to fall back to default users + manual fixtures.

## Cause: preview is pointed at production (DO NOT DO THIS)

**Diagnosis.** `DATABASE_URL` on `neura-api` in a preview env
references the production Postgres. Confirm:

```bash
railway link --project neura --environment neura-pr-<N>
railway variables --service neura-api --kv \
  | awk -F= '/^DATABASE_URL=/{print $2}' \
  | grep -i 'production\|prod' || echo "OK — not pointed at prod"
```

If the URL contains `production` or `prod`-shaped substrings,
you've accidentally bypassed the preview Postgres model and
preview deploys are mutating production data.

**Recovery.**

1. **Quiesce the preview's `neura-api`.** Set replicas to 0.
2. **Re-point preview at preview Postgres** per
   [`railway-preview-postgres-seeding`][preview-seeding] §"Required
   shape":
   ```bash
   railway variables --service neura-api set \
     DATABASE_URL='postgresql+asyncpg://${{Postgres.PGUSER}}:${{Postgres.PGPASSWORD}}@${{Postgres.PGHOST}}:${{Postgres.PGPORT}}/${{Postgres.PGDATABASE}}?ssl=require' \
     DATABASE_DIALECT=postgres
   ```
3. **Audit production for mutations** during the time the misconfig
   was live. Route to [`production-rollback`][prod-rollback] "Data
   corruption / RLS bypass" flavor if customer data was touched.
4. **File a SEV-1 postmortem.** Add an entry to the bug journal
   tagged `preview-env`, `dataloss-risk`.

## Escalation

* **SEV-1 trigger**: preview was pointing at production Postgres.
  Page Abhirup, post in `#eng-incidents`. Postmortem within 7 days.
* **SEV-2 trigger**: production-replay seed runs against the wrong
  database (preview-A's data ended up in preview-B). Notify the
  preview-env owner; refresh preview-B from production.
* **Code ownership**: `scripts/seed_users.py` and
  `scripts/seed-agent-user.py` owned by `platform`.
* **Past incidents / linked work**: NEURA-562 — preview-env degraded
  boot — explains why preview Postgres is independent from
  production.

## Changelog

| Date | Author | Change |
|---|---|---|
| 2026-05-23 | docs-overhaul-runbook-author | Authored content during Phase 2 of docs overhaul. |

[seed-users-script]: ../../scripts/seed_users.py
[seed-agent-script]: ../../scripts/seed-agent-user.py
[agent-env-script]: ../../scripts/agent-env.sh
[preview-seeding]: railway-preview-postgres-seeding.md
[preview-envs]: railway-preview-envs.md
[prod-rollback]: production-rollback.md
