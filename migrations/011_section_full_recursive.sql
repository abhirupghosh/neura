-- 011_section_full_recursive.sql
--
-- Make `section_full.nested_sections` recursive. Each entry in
-- `nested_sections` now carries its own `components` array AND its own
-- recursive `nested_sections` array — i.e. the full junction tree of every
-- descendant, not just the flat one-level list the old view returned.
--
-- Why. dss's runtime renderer (Next dev) reads `section_full.nested_sections`
-- to render nested sub-sections inline as layout wrappers (this replaces
-- the legacy codegen-time `shapeSection` transform — see migration 010
-- header and the dss-side plan). For that to work, each descendant
-- section needs its own components materialised at view time. The old
-- view fetched `(SELECT jsonb_agg(to_jsonb(child.*)) FROM sections child
-- WHERE child.parent_section_id = s.id)` — a SectionBase[], no components.
-- The new shape is a SectionFull[] tree.
--
-- Implementation. The recursion is expressed as a STABLE PL/pgSQL function
-- `section_tree_jsonb(uuid)`. The matview body calls it on every section
-- to produce the `nested_sections` payload. The same function is also
-- invoked by the ad-hoc query body in repositories.py (kept in sync via
-- this PR — see `_SECTION_FULL_SELECT` there).
--
-- The function is `STABLE` not `IMMUTABLE`: it reads from the DB. We
-- don't memoise the recursion — a section's depth is naturally bounded
-- (no DB cycles since parent_section_id is a self-FK with no path back),
-- and matview refresh cost dominates the per-section recursion cost.
--
-- Cycle safety. The function does NOT detect cycles. The schema's lack
-- of a cycle constraint means a malformed seed could in theory create
-- one (section A.parent = B, section B.parent = A). If that ever
-- happens, the function will recurse until Postgres' stack depth
-- exceeds `max_stack_depth` and the transaction aborts — that's louder
-- than silent infinite recursion, and the loud failure is the right
-- behaviour because the seed itself is invalid. The dss-side writer
-- validates "no cycles" before committing a parent_section_id change.
--
-- Re-runnable. Drops + recreates the matview and its index. The unique
-- index on (id) is required for REFRESH MATERIALIZED VIEW CONCURRENTLY.

BEGIN;

-- ---------------------------------------------------------------------------
-- 1. Recursive tree builder: section + components + recursive children.
-- ---------------------------------------------------------------------------

CREATE OR REPLACE FUNCTION section_tree_jsonb(p_section_id UUID)
RETURNS jsonb AS $$
  SELECT to_jsonb(s.*) || jsonb_build_object(
    'components',
    COALESCE((
      SELECT jsonb_agg(
               jsonb_build_object(
                 'id',             sc.id,
                 'position',       sc.position,
                 'slot_name',      sc.slot_name,
                 'props_override', sc.props_override,
                 'agent_notes',    sc.agent_notes,
                 'component',      to_jsonb(c.*)
               ) ORDER BY sc.position)
        FROM section_components sc
        JOIN components c ON c.id = sc.component_id
       WHERE sc.section_id = s.id
    ), '[]'::jsonb),
    'nested_sections',
    COALESCE((
      SELECT jsonb_agg(section_tree_jsonb(child.id) ORDER BY child.position)
        FROM sections child
       WHERE child.parent_section_id = s.id
    ), '[]'::jsonb)
  )
  FROM sections s
  WHERE s.id = p_section_id;
$$ LANGUAGE sql STABLE;

COMMENT ON FUNCTION section_tree_jsonb(UUID) IS
  'Recursive section tree as jsonb: returns the section row plus its '
  'components and nested_sections (each child itself a full tree). Used '
  'by section_full and by repositories.py _SECTION_FULL_SELECT to ensure '
  'the materialized view and the ad-hoc fresh-read query stay isomorphic.';

-- ---------------------------------------------------------------------------
-- 2. Rebuild section_full with recursive nested_sections.
-- ---------------------------------------------------------------------------

DROP MATERIALIZED VIEW IF EXISTS section_full;

CREATE MATERIALIZED VIEW section_full AS
SELECT
  s.id, s.slug, s.name, s.shell_area, s.status, s.version,
  to_jsonb(s.*) AS section,
  COALESCE((
    SELECT jsonb_agg(
             jsonb_build_object(
               'id',             sc.id,
               'position',       sc.position,
               'slot_name',      sc.slot_name,
               'props_override', sc.props_override,
               'agent_notes',    sc.agent_notes,
               'component',      to_jsonb(c.*)
             ) ORDER BY sc.position)
      FROM section_components sc
      JOIN components c ON c.id = sc.component_id
     WHERE sc.section_id = s.id
  ), '[]'::jsonb) AS components,
  COALESCE((
    SELECT jsonb_agg(section_tree_jsonb(child.id) ORDER BY child.position)
      FROM sections child
     WHERE child.parent_section_id = s.id
  ), '[]'::jsonb) AS nested_sections,
  (SELECT jsonb_agg(to_jsonb(bs.*)) FROM block_states bs
     WHERE bs.owner_kind = 'section' AND bs.owner_id = s.id) AS states,
  (SELECT jsonb_agg(to_jsonb(pt.*) ORDER BY pt.is_live_rendition DESC, pt.created_at DESC)
     FROM prototypes pt
     WHERE pt.target_kind = 'section' AND pt.target_id = s.id) AS prototypes,
  (SELECT jsonb_agg(to_jsonb(ac.*)) FROM actions ac
     WHERE ac.owner_kind = 'section' AND ac.owner_id = s.id) AS actions,
  (SELECT jsonb_agg(jsonb_build_object('binding', to_jsonb(ba.*), 'animation', to_jsonb(an.*)))
     FROM block_animations ba JOIN animations an ON an.id = ba.animation_id
     WHERE ba.owner_kind = 'section' AND ba.owner_id = s.id) AS animations,
  (SELECT jsonb_agg(to_jsonb(r.*) ORDER BY r.created_at DESC) FROM revisions r
     WHERE r.target_kind = 'section' AND r.target_id = s.id) AS revisions
FROM sections s;

CREATE UNIQUE INDEX section_full_id_idx ON section_full (id);
CREATE INDEX section_full_slug_idx ON section_full (slug);

COMMIT;
