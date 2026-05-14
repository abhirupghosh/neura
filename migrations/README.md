# `migrations/` — raw SQL for the design-system Postgres

This directory holds **manual SQL migrations** for the **design-system**
Postgres cluster (the database that backs `src/neura/design_system/` and
is exposed via the public `POST /mcp/design-system` MCP server). Neura's
*main* MySQL has its own Alembic-managed migrations under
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
production cluster — there is no auto-runner. The agent that drafts a
migration does NOT apply it. After review:

```bash
psql "$DESIGN_SYSTEM_DATABASE_URL" -f migrations/00X_*.sql
```

## Keeping the fixture in sync

`tests/fixtures/design_system_prod_schema.sql` is a *minimised* mirror
of the live schema and is the source of truth for the schema-parity
test suite (`tests/design_system/test_repositories_schema_parity.py`
and `tests/design_system/test_writers_schema_parity.py`). **Every time
you ship a migration, edit the fixture in the same PR** so the parity
suite stays honest.
