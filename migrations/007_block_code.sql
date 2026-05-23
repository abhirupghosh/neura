-- =============================================================================
-- 007 — block_code: versioned source-of-truth code for blocks
-- =============================================================================
-- Target DB: design-system Postgres.
--
-- Stores the actual source code (React TSX, HTML, CSS, Tailwind, …) that
-- backs a block in the design system. The library is moving from
-- "Storybook reference + props_schema" toward "code is the source of
-- truth, everything else is metadata about that code". This table is
-- where that code lives.
--
-- Shape:
--   * One row per (target_kind, target_id, language, version).
--   * ``is_current`` marks the row the renderer/MCP should serve.
--   * History is preserved via ``parent_id`` (pointer to the prior
--     version) so we can diff/restore without a separate audit table.
--   * No FK on target_id — ``target_kind`` is polymorphic (component /
--     section / screen / page / …) and matches the rest of the schema
--     (cf. ``prototypes``, ``actions``, ``revisions``).
--
-- Partial unique index ensures at most one current row per
-- (block, language); inserting a new "current" version requires the
-- writer to flip the prior row's ``is_current`` to false in the same
-- transaction.
--
-- ``status`` reuses the standard ``block_status`` enum so the same
-- draft → proposed → approved → rejected → deprecated lifecycle that
-- governs other blocks applies to their code too.
-- =============================================================================

BEGIN;

CREATE TABLE IF NOT EXISTS block_code (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    target_kind block_kind NOT NULL,
    target_id uuid NOT NULL,
    language text NOT NULL CHECK (
        language IN ('react_tsx', 'html', 'css', 'tailwind')
    ),
    source text NOT NULL,
    version integer NOT NULL DEFAULT 1,
    is_current boolean NOT NULL DEFAULT false,
    status block_status NOT NULL DEFAULT 'draft',
    parent_id uuid REFERENCES block_code(id) ON DELETE SET NULL,
    created_by text,
    created_at timestamptz NOT NULL DEFAULT now()
);

CREATE UNIQUE INDEX IF NOT EXISTS block_code_current_unique
    ON block_code (target_kind, target_id, language)
    WHERE is_current;

CREATE INDEX IF NOT EXISTS block_code_target_idx
    ON block_code (target_kind, target_id);

COMMIT;
