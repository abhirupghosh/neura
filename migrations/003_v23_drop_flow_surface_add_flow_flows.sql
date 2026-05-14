-- =============================================================================
-- 003 — Drop flows.surface, add flow_flows junction (design-system v2.3)
-- =============================================================================
-- Target DB: design-system Postgres (NOT neura's main MySQL).
--
-- Context: Pepper is a single-surface (web) product. The ``flows.surface``
-- column was Neura-specific (``extension`` | ``workshop`` | ``both``) and
-- does not generalize:
--   * Pepper has only one surface (web).
--   * Conceptually, "surface" is a property of the BLOCKS (pages / screens /
--     sections / components) — not the FLOW. A flow is a journey across
--     blocks, not a place.
--
-- Additionally, this migration introduces ``flow_flows``, the parent → child
-- junction for nested flows. A parent flow (an end-to-end journey with many
-- alt / failure branches) decomposes into child flows — one per named branch
-- — each with its own pages, screens, sections, and action_sequences. The
-- parent's "summation" action_sequence is COMPUTED by traversing child
-- flows in ``branch_label`` / ``position`` order; no flag column needed on
-- ``action_sequences``.
--
-- Adapted from the vienna ``003_drop_flow_surface_add_flow_flows.sql``.
-- =============================================================================

BEGIN;

-- -----------------------------------------------------------------------------
-- 1. Drop the flow_full materialized view (depends on flows.surface)
-- -----------------------------------------------------------------------------
DROP MATERIALIZED VIEW IF EXISTS flow_full;

-- -----------------------------------------------------------------------------
-- 2. Drop the surface column from flows
-- -----------------------------------------------------------------------------
ALTER TABLE flows DROP COLUMN IF EXISTS surface;

-- -----------------------------------------------------------------------------
-- 3. Drop the surface enum type (nothing else references it after step 2)
-- -----------------------------------------------------------------------------
DROP TYPE IF EXISTS surface;

-- -----------------------------------------------------------------------------
-- 4. Add flow_flows junction
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS flow_flows (
  id            UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  parent_id     UUID NOT NULL REFERENCES flows(id) ON DELETE CASCADE,
  child_id      UUID NOT NULL REFERENCES flows(id) ON DELETE RESTRICT,
  branch_label  TEXT,                       -- 'primary' / 'edit' / 'regenerate' /
                                            -- 'cancel' / 'failure:popup_blocked' /
                                            -- etc. NULL = primary spine.
  position      INT NOT NULL,               -- ordering among siblings under same
                                            -- (parent_id, branch_label)
  created_at    TIMESTAMPTZ DEFAULT NOW(),
  UNIQUE(parent_id, branch_label, position),
  CHECK (parent_id <> child_id)
);

CREATE INDEX IF NOT EXISTS flow_flows_parent_idx ON flow_flows (parent_id);
CREATE INDEX IF NOT EXISTS flow_flows_child_idx  ON flow_flows (child_id);

-- -----------------------------------------------------------------------------
-- 5. Recreate flow_full with child_flows aggregation
-- -----------------------------------------------------------------------------
CREATE MATERIALIZED VIEW flow_full AS
SELECT
  f.id, f.slug, f.name, f.user_persona,
  to_jsonb(f.*)                                                                                AS flow,
  (SELECT jsonb_agg(jsonb_build_object(
            'position',  fp.position,
            'is_entry',  fp.is_entry,
            'is_exit',   fp.is_exit,
            'page',      to_jsonb(p.*))
          ORDER BY fp.position)
     FROM flow_pages fp JOIN pages p ON p.id = fp.page_id
     WHERE fp.flow_id = f.id)                                                                  AS pages,
  (SELECT jsonb_agg(jsonb_build_object(
            'branch_label', ff.branch_label,
            'position',     ff.position,
            'child',        to_jsonb(c.*))
          ORDER BY ff.branch_label NULLS FIRST, ff.position)
     FROM flow_flows ff JOIN flows c ON c.id = ff.child_id
     WHERE ff.parent_id = f.id)                                                                AS child_flows,
  (SELECT jsonb_agg(to_jsonb(bs.*)) FROM block_states bs
     WHERE bs.owner_kind = 'flow' AND bs.owner_id = f.id)                                      AS states,
  (SELECT jsonb_agg(to_jsonb(pt.*) ORDER BY pt.is_live_rendition DESC, pt.created_at DESC)
     FROM prototypes pt
     WHERE pt.target_kind = 'flow' AND pt.target_id = f.id)                                    AS prototypes,
  (SELECT jsonb_agg(to_jsonb(r.*) ORDER BY r.created_at DESC) FROM revisions r
     WHERE r.target_kind = 'flow' AND r.target_id = f.id)                                      AS revisions
FROM flows f;

CREATE UNIQUE INDEX IF NOT EXISTS flow_full_id_idx ON flow_full (id);

COMMIT;
