-- =============================================================================
-- 010 — seed_runs: idempotency audit for seed_block_graph (NEURA-561)
-- =============================================================================
-- Target DB: design-system Postgres.
--
-- Adds a single audit table that backs the ``idempotency_key`` short-
-- circuit on the ``seed_block_graph`` MCP tool. Each call that supplies
-- an idempotency_key writes a row here at the end of its transaction:
--
--   * ``status='success'`` for runs that finished without raising. A
--     subsequent call with the same key returns the recorded ``summary``
--     unchanged without touching the schema.
--   * ``status='failed'`` for runs that raised. The next call is allowed
--     to retry (the writer rewrites the row in place via ON CONFLICT).
--
-- ``summary jsonb`` carries the full {tokens, components, …, dry_run,
-- idempotency_key} response the writer would have returned, so the
-- short-circuit can hand the original caller's shape back verbatim.

CREATE TABLE IF NOT EXISTS seed_runs (
    idempotency_key text PRIMARY KEY,
    executed_at timestamptz NOT NULL DEFAULT now(),
    status text NOT NULL CHECK (status IN ('success', 'failed')),
    summary jsonb NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now()
);

-- Lookups always go through ``idempotency_key`` (PK); no secondary index
-- needed today.
