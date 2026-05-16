-- =============================================================================
-- 008 — prototype shotgun: runs, variants, feedback
-- =============================================================================
-- Target DB: design-system Postgres.
--
-- Adds the data plane for the "shotgun" prototype-generation engine:
-- one user request produces N (default 5) image variants for a block,
-- the user votes / ranks / comments, and the system iterates.
--
-- Three changes:
--
--   1. ``prototype_runs`` — one row per shotgun invocation (a batch of
--      N variants). Tracks status, model, count, focus prompt, the
--      structured context snapshot used for generation, and optional
--      lineage to a parent run for "regenerate with this feedback"
--      iterations.
--
--   2. ``prototypes`` gains ``run_id`` + ``variant_index`` — each
--      generated variant points back at its run and carries its
--      position within the batch (0..count-1). Both columns are
--      nullable so existing prototype rows (sketches, screenshots,
--      Figma exports, …) remain valid.
--
--   3. ``prototype_feedback`` — one row per (prototype, user) capturing
--      the user's latest opinion (vote / rank / comment). UNIQUE on
--      (prototype_id, user_id) makes upsert trivial.
--
-- Design notes:
--   * ``prototype_runs.model`` is free-text rather than the existing
--     ``prototype_model`` enum so we can use OpenAI's ``gpt-image-1``
--     (and whatever comes next) without a destructive ALTER TYPE on
--     prod. The enum stays in place for legacy ``prototypes.model``.
--   * ``prompt_context`` is jsonb so we can snapshot the resolved
--     tokens / sub-components / parent block / prose at generation
--     time — useful both for debugging "why did the model produce
--     this?" and for replaying a run against a different model.
--   * ``count`` is bounded (1..12) to keep accidental "shotgun(1000)"
--     calls from melting the image API budget.
-- =============================================================================

BEGIN;

-- ---------------------------------------------------------------------------
-- 1. prototype_runs
-- ---------------------------------------------------------------------------

CREATE TABLE IF NOT EXISTS prototype_runs (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    target_kind block_kind NOT NULL,
    target_id uuid NOT NULL,
    model text NOT NULL,
    count integer NOT NULL DEFAULT 5 CHECK (count > 0 AND count <= 12),
    focus_prompt text,
    prompt_context jsonb,
    status text NOT NULL DEFAULT 'pending' CHECK (
        status IN ('pending', 'running', 'completed', 'failed', 'cancelled')
    ),
    parent_run_id uuid REFERENCES prototype_runs(id) ON DELETE SET NULL,
    error text,
    created_by text,
    created_at timestamptz NOT NULL DEFAULT now(),
    started_at timestamptz,
    completed_at timestamptz
);

CREATE INDEX IF NOT EXISTS prototype_runs_target_idx
    ON prototype_runs (target_kind, target_id, created_at DESC);

-- ---------------------------------------------------------------------------
-- 2. prototypes — link variants back to their run
-- ---------------------------------------------------------------------------

ALTER TABLE prototypes
    ADD COLUMN IF NOT EXISTS run_id uuid
        REFERENCES prototype_runs(id) ON DELETE SET NULL;

ALTER TABLE prototypes
    ADD COLUMN IF NOT EXISTS variant_index integer;

CREATE INDEX IF NOT EXISTS prototypes_run_idx
    ON prototypes (run_id, variant_index);

-- ---------------------------------------------------------------------------
-- 3. prototype_feedback
-- ---------------------------------------------------------------------------

CREATE TABLE IF NOT EXISTS prototype_feedback (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    prototype_id uuid NOT NULL REFERENCES prototypes(id) ON DELETE CASCADE,
    user_id text NOT NULL,
    vote text CHECK (vote IS NULL OR vote IN ('thumbs_up', 'thumbs_down')),
    rank integer,
    comment text,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (prototype_id, user_id)
);

CREATE INDEX IF NOT EXISTS prototype_feedback_user_idx
    ON prototype_feedback (user_id, created_at DESC);

COMMIT;
