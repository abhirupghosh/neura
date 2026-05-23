-- Production design_system schema snapshot (May 2026).
--
-- This file is the structural source of truth for
-- ``tests/design_system/test_repositories_schema_parity.py``. It is
-- deliberately minimal: enough columns + enum types to let every repo
-- SELECT exercise itself end-to-end against a real Postgres, and just
-- enough types/defaults to permit a single fixture INSERT per table.
--
-- When the live ``design_system`` schema changes, update this file AND
-- the column reference comment block at the top of
-- ``src/neura/design_system/repositories.py``. The parity suite will
-- then catch any model/repo column drift on the next test run.
--
-- We do NOT include indexes, materialized views, triggers, RLS policies,
-- or extension dependencies (pgvector, etc.) — the parity suite is
-- about column existence + the SELECT lists in the repos. The embedding
-- column is declared as ``bytea`` here so we don't need pgvector loaded
-- in the test container.

-- ---------------------------------------------------------------------
-- Enum types referenced by repos / models. Names match production.
-- ---------------------------------------------------------------------

CREATE TYPE block_status AS ENUM (
    'draft', 'proposed', 'approved', 'rejected', 'deprecated'
);

CREATE TYPE block_kind AS ENUM (
    'flow', 'page', 'screen', 'section', 'component',
    'token', 'animation', 'sequence'
);

CREATE TYPE component_category AS ENUM (
    'form', 'navigation', 'feedback', 'data_display', 'layout',
    'overlay', 'utility', 'typography', 'media', 'disclosure', 'action'
);

CREATE TYPE shell_area AS ENUM (
    'main', 'sidebar_left', 'sidebar_right', 'header', 'modal', 'footer_bar'
);

-- ``surface`` enum was dropped in design-system v2.3 (migration 003).
-- The ``flows`` table no longer carries a ``surface`` column; surface is a
-- block-level property (page / screen / section / component) rather than a
-- journey-level property. Do NOT re-add it here without a corresponding
-- migration that brings the type back.

CREATE TYPE token_family AS ENUM (
    'color', 'typography', 'spacing', 'radius', 'shadow', 'motion',
    'opacity', 'z_index', 'breakpoint', 'icon'
);

CREATE TYPE prototype_source AS ENUM (
    'llm_generated', 'sketch', 'rendered', 'figma', 'screenshot', 'video'
);

CREATE TYPE prototype_model AS ENUM (
    'claude_opus_4_7', 'dalle_3', 'figma_export', 'storybook_capture', 'other'
);

CREATE TYPE signal_kind AS ENUM ('signal_1', 'signal_2', 'signal_3');

CREATE TYPE action_kind AS ENUM (
    'click', 'submit', 'change', 'navigate', 'shortcut'
);

-- ---------------------------------------------------------------------
-- Hierarchy tables
-- ---------------------------------------------------------------------

CREATE TABLE components (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    slug text NOT NULL UNIQUE,
    name text NOT NULL,
    when_used text NOT NULL,
    how_behaves text NOT NULL,
    interactions text NOT NULL,
    information text NOT NULL,
    storybook_ref text,
    component_path text,
    props_schema jsonb,
    default_props jsonb,
    canonical_prototype_id uuid,
    category component_category,
    tags text[] DEFAULT '{}',
    embedding bytea,
    status block_status NOT NULL DEFAULT 'draft',
    version int NOT NULL DEFAULT 1,
    created_by text,
    created_at timestamptz DEFAULT now(),
    updated_at timestamptz DEFAULT now(),
    description text
);

CREATE TABLE sections (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    slug text NOT NULL UNIQUE,
    name text NOT NULL,
    parent_section_id uuid,
    -- Sub-section composition (migration 010). NULL on top-level sections;
    -- NOT NULL when parent_section_id IS NOT NULL (per CHECK constraint
    -- sections_subsection_position_required).
    position int,
    slot_name text,
    config_override jsonb,
    when_used text NOT NULL,
    how_behaves text NOT NULL,
    interactions text NOT NULL,
    information text NOT NULL,
    shell_area shell_area,
    layout_config jsonb,
    storybook_ref text,
    canonical_prototype_id uuid,
    embedding bytea,
    status block_status NOT NULL DEFAULT 'draft',
    version int NOT NULL DEFAULT 1,
    created_by text,
    created_at timestamptz DEFAULT now(),
    updated_at timestamptz DEFAULT now(),
    description text,
    CONSTRAINT sections_subsection_position_required
      CHECK ((parent_section_id IS NULL) = (position IS NULL))
);
CREATE UNIQUE INDEX sections_parent_position_uniq
  ON sections (parent_section_id, position)
  WHERE parent_section_id IS NOT NULL;

CREATE TABLE pages (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    slug text NOT NULL UNIQUE,
    name text NOT NULL,
    description text,
    route_path text,
    purpose text,
    when_used text NOT NULL,
    how_behaves text NOT NULL,
    interactions text NOT NULL,
    information text NOT NULL,
    canonical_prototype_id uuid,
    embedding bytea,
    status block_status NOT NULL DEFAULT 'draft',
    version int NOT NULL DEFAULT 1,
    created_by text,
    created_at timestamptz DEFAULT now(),
    updated_at timestamptz DEFAULT now()
);

CREATE TABLE screens (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    slug text NOT NULL UNIQUE,
    name text NOT NULL,
    description text,
    page_id uuid,
    position_in_screen text,
    is_default_screen boolean NOT NULL DEFAULT false,
    when_used text NOT NULL,
    how_behaves text NOT NULL,
    interactions text NOT NULL,
    information text NOT NULL,
    purpose text,
    storybook_ref text,
    canonical_prototype_id uuid,
    embedding bytea,
    status block_status NOT NULL DEFAULT 'draft',
    version int NOT NULL DEFAULT 1,
    created_by text,
    created_at timestamptz DEFAULT now(),
    updated_at timestamptz DEFAULT now()
);

-- ``flows`` has NO when_used / how_behaves / interactions / information /
-- feature_area. This is the table whose model needed to be narrowed.
-- v2.3 (migration 003) dropped the ``surface`` column. A flow is a journey
-- across blocks, not a place — surface is now a block-level property.
CREATE TABLE flows (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    slug text NOT NULL UNIQUE,
    name text NOT NULL,
    description text,
    user_persona text,
    success_criteria text,
    design_principles text,
    anti_patterns text,
    use_cases text[] DEFAULT '{}',
    actions_summary jsonb,
    canonical_prototype_id uuid,
    embedding bytea,
    status block_status NOT NULL DEFAULT 'draft',
    version int NOT NULL DEFAULT 1,
    created_by text,
    created_at timestamptz DEFAULT now(),
    updated_at timestamptz DEFAULT now()
);

-- ---------------------------------------------------------------------
-- Tokens (no status / version — append-only registry)
-- ---------------------------------------------------------------------

CREATE TABLE design_tokens (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    family token_family NOT NULL,
    name text NOT NULL,
    value jsonb NOT NULL,
    description text,
    usage_notes text,
    alias_of uuid,
    canonical_prototype_id uuid,
    embedding bytea,
    created_at timestamptz DEFAULT now(),
    updated_at timestamptz DEFAULT now(),
    UNIQUE (family, name)
);

-- ---------------------------------------------------------------------
-- Action sequences + steps
-- ---------------------------------------------------------------------

CREATE TABLE action_sequences (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    slug text NOT NULL UNIQUE,
    name text NOT NULL,
    description text NOT NULL,
    feature_area text,
    starts_on_kind block_kind,
    starts_on_id uuid,
    ends_on_kind block_kind,
    ends_on_id uuid,
    when_used text NOT NULL,
    user_goal text NOT NULL,
    preconditions text,
    expected_outcome text,
    emits_signals signal_kind[] DEFAULT '{}',
    canonical_prototype_id uuid,
    embedding bytea,
    status block_status NOT NULL DEFAULT 'draft',
    version int NOT NULL DEFAULT 1,
    created_by text,
    created_at timestamptz DEFAULT now(),
    updated_at timestamptz DEFAULT now()
);

CREATE TABLE sequence_steps (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    sequence_id uuid NOT NULL REFERENCES action_sequences(id),
    parent_step_id uuid,
    branch_label text,
    position int NOT NULL,
    action_id uuid,
    on_kind block_kind NOT NULL,
    on_id uuid NOT NULL,
    precondition_state_id uuid,
    postcondition_state_id uuid,
    branch_condition jsonb,
    emits_signal signal_kind,
    input_example jsonb,
    notes text,
    created_at timestamptz DEFAULT now()
);

-- ---------------------------------------------------------------------
-- Prototypes (polymorphic, used by canonical-image resolution)
-- ---------------------------------------------------------------------

CREATE TABLE prototypes (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    target_kind block_kind NOT NULL,
    target_id uuid NOT NULL,
    source prototype_source NOT NULL,
    image_url text NOT NULL,
    video_url text,
    thumbnail_url text,
    is_live_rendition boolean NOT NULL DEFAULT false,
    prompt text,
    model prototype_model,
    parent_id uuid,
    notes text,
    created_by text,
    created_at timestamptz DEFAULT now(),
    -- Migration 008: link variants back to their shotgun run.
    run_id uuid,
    variant_index integer
);

-- ---------------------------------------------------------------------
-- Block source code (migration 007). Versioned, append-only with an
-- ``is_current`` pointer per (target_kind, target_id, language).
-- ---------------------------------------------------------------------

CREATE TABLE block_code (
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

-- ---------------------------------------------------------------------
-- Prototype shotgun: runs + per-user feedback (migration 008).
-- ---------------------------------------------------------------------

CREATE TABLE prototype_runs (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    target_kind block_kind NOT NULL,
    target_id uuid NOT NULL,
    model text NOT NULL,
    count integer NOT NULL DEFAULT 5,
    focus_prompt text,
    prompt_context jsonb,
    status text NOT NULL DEFAULT 'pending',
    parent_run_id uuid,
    error text,
    created_by text,
    created_at timestamptz NOT NULL DEFAULT now(),
    started_at timestamptz,
    completed_at timestamptz
);

CREATE TABLE prototype_feedback (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    prototype_id uuid NOT NULL REFERENCES prototypes(id) ON DELETE CASCADE,
    user_id text NOT NULL,
    vote text,
    rank integer,
    comment text,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (prototype_id, user_id)
);

-- ---------------------------------------------------------------------
-- Junction tables (composition + ordering)
-- ---------------------------------------------------------------------

CREATE TABLE section_components (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    section_id uuid NOT NULL REFERENCES sections(id) ON DELETE CASCADE,
    component_id uuid NOT NULL REFERENCES components(id) ON DELETE RESTRICT,
    position int NOT NULL,
    slot_name text,
    props_override jsonb,
    agent_notes text,
    UNIQUE (section_id, position)
);

CREATE TABLE screen_sections (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    screen_id uuid NOT NULL REFERENCES screens(id) ON DELETE CASCADE,
    section_id uuid NOT NULL REFERENCES sections(id) ON DELETE RESTRICT,
    position int NOT NULL,
    shell_area shell_area,
    slot_name text,
    config_override jsonb,
    props_override jsonb,
    UNIQUE (screen_id, position)
);

CREATE TABLE flow_pages (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    flow_id uuid NOT NULL REFERENCES flows(id) ON DELETE CASCADE,
    page_id uuid NOT NULL REFERENCES pages(id) ON DELETE RESTRICT,
    position int NOT NULL,
    is_entry boolean NOT NULL DEFAULT false,
    is_exit boolean NOT NULL DEFAULT false,
    transitions jsonb,
    UNIQUE (flow_id, position)
);

-- ``flow_flows`` (v2.3, migration 003) — parent → child flow junction.
-- A parent flow decomposes into named child branches; each child is itself
-- a full flow (own pages / screens / sections / action_sequences). The
-- parent's "summation" action_sequence is computed by traversing children
-- in (branch_label, position) order; no flag column on action_sequences.
CREATE TABLE flow_flows (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    parent_id uuid NOT NULL REFERENCES flows(id) ON DELETE CASCADE,
    child_id uuid NOT NULL REFERENCES flows(id) ON DELETE RESTRICT,
    branch_label text,
    position int NOT NULL,
    created_at timestamptz DEFAULT now(),
    UNIQUE (parent_id, branch_label, position),
    CHECK (parent_id <> child_id)
);

-- ---------------------------------------------------------------------
-- component_tokens (drag-to-bind: component prop → design token)
-- Migration 009 — composite PK enforces one token per (component, prop).
-- ---------------------------------------------------------------------

CREATE TABLE component_tokens (
    component_id uuid NOT NULL REFERENCES components(id) ON DELETE CASCADE,
    token_id uuid NOT NULL REFERENCES design_tokens(id) ON DELETE CASCADE,
    prop_name text NOT NULL CHECK (length(prop_name) BETWEEN 1 AND 128),
    created_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (component_id, prop_name)
);

CREATE INDEX component_tokens_token_idx ON component_tokens (token_id);

-- ---------------------------------------------------------------------
-- Actions (named events sequence_steps reference; polymorphic owner)
-- ---------------------------------------------------------------------

CREATE TABLE actions (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    owner_kind block_kind NOT NULL,
    owner_id uuid NOT NULL,
    name text NOT NULL,
    kind action_kind NOT NULL,
    description text,
    event_name text,
    destination_screen uuid REFERENCES screens(id),
    destination_page uuid REFERENCES pages(id),
    payload_schema jsonb,
    created_at timestamptz DEFAULT now()
);

-- ---------------------------------------------------------------------
-- Revisions (audit trail; every MCP create writes one in-tx)
-- ---------------------------------------------------------------------

CREATE TABLE revisions (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    target_kind block_kind NOT NULL,
    target_id uuid NOT NULL,
    payload jsonb NOT NULL,
    parent_id uuid REFERENCES revisions(id),
    status block_status NOT NULL DEFAULT 'proposed',
    proposed_by text NOT NULL,
    decided_by text,
    decided_at timestamptz,
    rationale text,
    creation_strategy text,
    created_at timestamptz DEFAULT now()
);

-- ---------------------------------------------------------------------
-- Partial unique indexes on sequence_steps (mirrors design-system-schema
-- migration 005). These split the (sequence_id, parent_step_id, position)
-- uniqueness constraint into two partial indexes because Postgres treats
-- NULL as distinct in a regular UNIQUE — without partials a duplicate
-- (sequence_id, NULL, position) tuple would slip through.
--
--   * ``sequence_steps_uniq_root`` covers root-level steps where
--     ``parent_step_id IS NULL`` (siblings at the top of a sequence).
--   * ``sequence_steps_uniq_nested`` covers nested steps within any
--     given parent.
--
-- This is the DB-side backstop for ``SequenceStepWriter._check_step_density``;
-- the writer's pre-flight check still runs first for a friendly error
-- envelope, but if a race slips past it the UNIQUE constraint catches
-- it and the writer raises ``position_taken`` from the UniqueViolation.
-- ---------------------------------------------------------------------

CREATE UNIQUE INDEX IF NOT EXISTS sequence_steps_uniq_root
  ON sequence_steps (sequence_id, position)
  WHERE parent_step_id IS NULL;

CREATE UNIQUE INDEX IF NOT EXISTS sequence_steps_uniq_nested
  ON sequence_steps (sequence_id, parent_step_id, position)
  WHERE parent_step_id IS NOT NULL;

-- ---------------------------------------------------------------------
-- seed_runs (migration 010): idempotency audit for seed_block_graph.
-- ---------------------------------------------------------------------

CREATE TABLE IF NOT EXISTS seed_runs (
    idempotency_key text PRIMARY KEY,
    executed_at timestamptz NOT NULL DEFAULT now(),
    status text NOT NULL CHECK (status IN ('success', 'failed')),
    summary jsonb NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now()
);
