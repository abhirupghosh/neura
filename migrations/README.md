# `migrations/` — raw SQL for the design-system Postgres

This directory holds **manual SQL migrations** for the **design-system**
Postgres database (the database that backs `src/neura/design_system/` and
is exposed via the public `POST /mcp/design-system` MCP server). In
production, that database is named `design_system` and lives on the same
Railway `Postgres` service/instance as the Neura project. It is selected by
`DESIGN_SYSTEM_DATABASE_URL`, not the main app `DATABASE_URL`. Neura's *main*
Postgres database has its own Alembic-managed migrations under
`src/neura/db/migrations/` — those are unrelated to this directory.

The pattern was inherited from the original `vienna` workspace, which
shipped raw numbered SQL files rather than an ORM-driven migration tool.
We keep that convention here so the two repos stay diff-able.

## Conventions

- **Filename:** `NNN_short_description.sql`, three-digit zero-padded.
- **Numbering:** Strictly monotonic. The current high-water mark is
  whatever number you see in the directory listing — do not gap-skip.
- **Transactions:** Wrap each file in `BEGIN; ... COMMIT;` unless the
  statement is genuinely DDL that cannot run inside a transaction (e.g.
  `ALTER TYPE ... ADD VALUE` on pre-Postgres-12 clusters, or `CREATE
  INDEX CONCURRENTLY`). When skipping the transaction, document why in
  a leading comment.
- **Idempotency:** Use `IF EXISTS` / `IF NOT EXISTS` everywhere so the
  files can be re-run safely. Materialised views still need a `DROP
  MATERIALIZED VIEW IF EXISTS` before `CREATE MATERIALIZED VIEW`.
- **No backfills here:** Schema only. Data migrations live in
  application code (writers or one-off scripts).

## Applying

Migrations are applied **manually** by a human operator against the
production `design_system` database — there is no auto-runner. The agent that
drafts a migration does NOT apply it. After review:

```bash
psql "$DESIGN_SYSTEM_DATABASE_URL" -f migrations/00X_*.sql
```

If connecting through `railway connect Postgres`, Railway may open the default
database first. Switch to the design-system database before inspecting or
applying these migrations:

```sql
\c design_system
```

## Keeping the fixture in sync

`tests/fixtures/design_system_prod_schema.sql` is a *minimised* mirror
of the live schema and is the source of truth for the schema-parity
test suite (`tests/design_system/test_repositories_schema_parity.py`
and `tests/design_system/test_writers_schema_parity.py`). **Every time
you ship a migration, edit the fixture in the same PR** so the parity
suite stays honest.

## Seed history (Pepper hero flows, 2026-05-15)

Migrations 003–006 plus PR #100 (writer rename `sequence_signal` →
`signal_kind`) unblocked the full Pepper hero-flows seed against prod:

- 25 flows / 22 flow_flows / 6 pages / 13 screens / 64 sections /
  40 screen_sections / 248 section_components / 23 action_sequences
  (incl. 1 smoke probe) / 65 sequence_steps / 66 actions
  (incl. 1 smoke probe) / 65 design_tokens
- All draft; promotion to `approved` remains a human UI action.

The seed scripts (`seed.py`, `seed_compositions.py`, `seed_tokens.py`)
live in workspace scratch at `.context/seed-pepper-flows/` and are
gitignored on purpose — they are one-shot bootstrap tooling, not
ongoing infrastructure. If you ever need to re-bootstrap a fresh
design-system Postgres, regenerate them from `pepper-seed.json`
(extracted from vienna's `flows_schema_mapping_pepper.html` via
`extract.mjs`) plus `frontend/src/app/globals.css :root` (for token
values). Animations and additional token families (typography,
spacing, motion, etc.) remain unseeded — they need design input rather
than mechanical extraction.
