-- =============================================================================
-- 009 — component_tokens: drag-to-bind component prop → design token
-- =============================================================================
-- Target DB: design-system Postgres.
--
-- The workbench Inspector lets a user drag a token (color / spacing /
-- typography / …) onto a component prop, binding the two. This table
-- is where those bindings live.
--
-- Shape:
--   * One row per (component_id, prop_name).
--   * Composite PK ``(component_id, prop_name)`` enforces "one token
--     per prop" at the schema level — drag-binding a second token to
--     the same prop UPSERTs onto the existing row.
--   * Both FKs cascade on delete so cleaning up a component or a token
--     auto-removes orphaned bindings.
--   * No ``status`` workflow — bindings are leaf metadata, not a
--     lifecycle-managed block.
--   * No FK on ``prop_name`` to ``components.props_schema``: prop
--     schemas are JSONB, not a separate table, and we don't want to
--     denormalise them into yet another junction.
-- =============================================================================

BEGIN;

CREATE TABLE IF NOT EXISTS component_tokens (
    component_id uuid NOT NULL
        REFERENCES components(id) ON DELETE CASCADE,
    token_id uuid NOT NULL
        REFERENCES design_tokens(id) ON DELETE CASCADE,
    prop_name text NOT NULL CHECK (length(prop_name) BETWEEN 1 AND 128),
    created_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (component_id, prop_name)
);

CREATE INDEX IF NOT EXISTS component_tokens_token_idx
    ON component_tokens (token_id);

COMMENT ON TABLE component_tokens IS
    'Drag-to-bind junction: a component prop → a design token. One token per prop.';

COMMIT;
