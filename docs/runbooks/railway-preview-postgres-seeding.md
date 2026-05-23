---
doc_id: runbooks.railway-preview-postgres-seeding
title: "Runbook \u2014 Railway Preview Postgres Seeding"
section: runbooks
type: runbook
doc_kind: runbook
status: draft
sync_mode: manual
owners:
- team: platform
created_at: '2026-05-23'
last_updated: '2026-05-23'
last_reviewed_at: '2026-05-23'
review_due_at: '2026-06-23'
review_cadence: 90d
human_summary: Runbook for seeding a Railway preview-env Postgres from production via scripts/seed-preview-postgres-from-production.sh.
machine_summary: Runbook for seeding a Railway preview-env Postgres from production via scripts/seed-preview-postgres-from-production.sh.
source_of_truth: markdown_frontmatter
generated_from: null
audiences:
- engineer
- agent
- operator
systems:
- ops
- railway
- database
related_docs:
  implements: []
  depends_on: []
  governed_by: []
  verified_by: []
  supersedes: []
  superseded_by: []
  related_to: []
disclosure_group: procedure
source_paths:
  md: docs/runbooks/railway-preview-postgres-seeding.md
  html: docs/runbooks/railway-preview-postgres-seeding.html
metadata_quality:
  state: needs_human_review
  inferred_from:
  - docs-overhaul Phase 1 scaffold
  - audit findings in project 012 spec
  review_required_fields:
  - owners
  - systems
  - related_docs
  - human_summary
  - machine_summary
changelog:
- date: '2026-05-23'
  author: docs-overhaul-scaffolder
  change_type: metadata_backfill
  summary: Added frontmatter during Phase 1 of the documentation overhaul (project 012). Body content preserved from migration.
  content_changed: false
  reviewers: []
  related_pr: null
---

# Railway Preview Postgres Seeding

Preview API environments should use their own preview Postgres, then clone data
from production into that preview database. Do not point preview API services at
production `DATABASE_URL`: Neura runs Alembic on startup, so preview code can
mutate production schema or data.

## Required shape

Each preview environment needs:

1. A deployed `Postgres` service in the preview environment.
2. `DATABASE_PUBLIC_URL` available on both production `Postgres` and preview
   `Postgres`.
3. App services wired to the preview `Postgres` service, for example:

```text
DATABASE_URL=postgresql+asyncpg://${{Postgres.PGUSER}}:${{Postgres.PGPASSWORD}}@${{Postgres.PGHOST}}:${{Postgres.PGPORT}}/${{Postgres.PGDATABASE}}?ssl=require
DATABASE_DIALECT=postgres
```

## Clone production data into a preview

Run from an authenticated workstation:

```bash
scripts/seed-preview-postgres-from-production.sh \
  --preview-env neura-pr-123 \
  --dry-run

scripts/seed-preview-postgres-from-production.sh \
  --preview-env neura-pr-123 \
  --yes
```

The script reads production and preview `DATABASE_PUBLIC_URL` values through the
Railway CLI, dumps production with `pg_dump`, restores into the preview database
with `pg_restore --clean --if-exists`, then runs the current branch's Alembic
migrations against the preview database:

```bash
DATABASE_URL=<preview-public-url> DATABASE_DIALECT=postgres \
  uv run alembic -c src/neura/db/migrations/alembic.ini upgrade head
```

That means database-level changes in a PR should be represented as Alembic
migrations. They will be staged on top of the production snapshot in preview.
Use `--skip-migrations` only for a raw data refresh where schema changes are not
desired.

The script refuses to restore into production or into the same URL it dumped
from.

## GitHub manual workflow

Maintainers can run **Seed Preview Postgres** from GitHub Actions and provide the
preview environment name or id. The workflow requires the repository secret
`RAILWAY_TOKEN` to be configured with access to the Neura Railway project.

Use this after Railway has created the preview environment and deployed its
preview Postgres service. Re-run it whenever you want to refresh preview data
from production.

## Operational notes

- This replaces the preview database contents. It should only run against
  disposable preview databases.
- The copy includes production rows. Treat preview environments as sensitive.
- Schema and data migrations should be committed as Alembic migrations so the
  seed workflow can apply them after restoring the production snapshot.
- Existing preview deployments may need a restart after the restore if they keep
  long-lived database connections.
- If the script fails because the preview environment or `DATABASE_PUBLIC_URL`
  is missing, provision/deploy the preview `Postgres` service first.
