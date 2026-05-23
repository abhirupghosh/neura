-- 010_nested_section_positioning.sql
--
-- Make `sections.parent_section_id` first-class for layout composition by
-- giving sub-sections a position, slot_name, and config_override — the same
-- four fields that `section_components` and `screen_sections` already
-- carry. Sub-sections then sit in a single ordered stream with their
-- parent's component junctions: the renderer interleaves both lists by
-- position.
--
-- Why this exists. The DSS renderer used to apply layout grouping via a
-- codegen-time transform (`scripts/preview/section-shaping.ts`). That gave
-- Storybook the shaped DOM but left Next dev rendering the raw flat
-- junction list, because the runtime path never went through the
-- transform. Pushing the shape into the DB (sub-section per wrapper)
-- removes the codegen pass entirely and makes Storybook == Next dev by
-- construction. See dss `/Users/jordan/.claude/plans/system-instruction-
-- you-are-working-synchronous-pascal.md` for the cross-repo plan.
--
-- Position semantics. Within a parent section, the position space is
-- DISJOINT between `section_components.position` and `sections.position`
-- (when `parent_section_id = parent`). The renderer reads both, sorts by
-- position, and interleaves. A trigger backs the disjointness so we
-- catch collisions at write time instead of at render time.
--
-- Position must be NULL for top-level sections (parent_section_id IS
-- NULL) and NOT NULL for sub-sections — enforced by CHECK constraint.
--
-- Re-runnable. Uses ADD COLUMN IF NOT EXISTS, CREATE OR REPLACE FUNCTION,
-- and DROP TRIGGER IF EXISTS for idempotency.

BEGIN;

-- ---------------------------------------------------------------------------
-- 1. Add the three new columns on `sections`.
-- ---------------------------------------------------------------------------

ALTER TABLE sections
  ADD COLUMN IF NOT EXISTS position        INT,
  ADD COLUMN IF NOT EXISTS slot_name       TEXT,
  ADD COLUMN IF NOT EXISTS config_override JSONB;

COMMENT ON COLUMN sections.position IS
  'Order of this section within its parent (1..N, dense). Required when '
  'parent_section_id IS NOT NULL; must be NULL for top-level sections. '
  'Shares a position space with section_components.position for the same '
  'parent — enforced by the sections_disjoint_positions trigger.';

COMMENT ON COLUMN sections.slot_name IS
  'Optional named slot for the renderer (e.g. "email_pair", "sso_group"). '
  'Mirrors section_components.slot_name. Free-form, parent-scoped.';

COMMENT ON COLUMN sections.config_override IS
  'Per-junction config knobs the parent renderer reads (e.g. {hidden: true}). '
  'Mirrors screen_sections.config_override. Untyped JSONB on purpose — '
  'the schema for entries is owned by the renderer, not the DB.';

-- ---------------------------------------------------------------------------
-- 2. Constraints + unique index on (parent_section_id, position).
-- ---------------------------------------------------------------------------

ALTER TABLE sections
  DROP CONSTRAINT IF EXISTS sections_subsection_position_required;
ALTER TABLE sections
  ADD CONSTRAINT sections_subsection_position_required
  CHECK ((parent_section_id IS NULL) = (position IS NULL));

-- Unique position per parent: each (parent_section_id, position) at most
-- once. The partial index excludes top-level sections (parent IS NULL)
-- because those don't carry a position at all.
DROP INDEX IF EXISTS sections_parent_position_uniq;
CREATE UNIQUE INDEX sections_parent_position_uniq
  ON sections (parent_section_id, position)
  WHERE parent_section_id IS NOT NULL;

-- ---------------------------------------------------------------------------
-- 3. Disjoint position space — trigger.
-- ---------------------------------------------------------------------------
--
-- A single parent's children come from two tables (section_components +
-- sections). Their positions must not collide. Postgres can't express
-- that as a constraint (no cross-table UNIQUE), so we enforce it with a
-- DEFERRABLE trigger fired on both tables. Deferred because legitimate
-- reorder transactions briefly move rows through colliding positions
-- (the +1_000_000 scratch trick in SetChildrenWriter) — those resolve
-- before commit, and the trigger only fires at commit.

CREATE OR REPLACE FUNCTION assert_disjoint_child_positions(
  p_parent_id UUID,
  p_position INT
) RETURNS void AS $$
DECLARE
  collision INT;
BEGIN
  -- Look for any OTHER row (in either table) that shares this parent
  -- and position. We don't filter by the row's own id because the
  -- triggers fire AFTER INSERT/UPDATE and the row is already visible
  -- to the SELECT below — we instead detect the duplication by counting
  -- rows at that coordinate and rejecting > 1.
  SELECT count(*) INTO collision FROM (
    SELECT 1 FROM section_components
      WHERE section_id = p_parent_id AND position = p_position
    UNION ALL
    SELECT 1 FROM sections
      WHERE parent_section_id = p_parent_id AND position = p_position
  ) c;
  IF collision > 1 THEN
    RAISE EXCEPTION
      'position % collides between section_components and sub-sections '
      'under parent section %', p_position, p_parent_id
      USING ERRCODE = 'unique_violation';
  END IF;
END;
$$ LANGUAGE plpgsql;

-- Trigger on `sections`: when a sub-section is inserted/updated to point
-- at a parent + position, check for collision with section_components.
CREATE OR REPLACE FUNCTION sections_check_disjoint_positions()
RETURNS trigger AS $$
BEGIN
  IF NEW.parent_section_id IS NOT NULL AND NEW.position IS NOT NULL THEN
    PERFORM assert_disjoint_child_positions(NEW.parent_section_id, NEW.position);
  END IF;
  RETURN NEW;
END;
$$ LANGUAGE plpgsql;

DROP TRIGGER IF EXISTS sections_disjoint_positions ON sections;
CREATE CONSTRAINT TRIGGER sections_disjoint_positions
  AFTER INSERT OR UPDATE OF position, parent_section_id ON sections
  DEFERRABLE INITIALLY DEFERRED
  FOR EACH ROW EXECUTE FUNCTION sections_check_disjoint_positions();

-- Mirror trigger on `section_components`: when a component junction is
-- inserted/updated under a parent + position, check for collision with
-- sub-sections under that parent.
CREATE OR REPLACE FUNCTION section_components_check_disjoint_positions()
RETURNS trigger AS $$
BEGIN
  IF NEW.section_id IS NOT NULL AND NEW.position IS NOT NULL THEN
    PERFORM assert_disjoint_child_positions(NEW.section_id, NEW.position);
  END IF;
  RETURN NEW;
END;
$$ LANGUAGE plpgsql;

DROP TRIGGER IF EXISTS section_components_disjoint_positions ON section_components;
CREATE CONSTRAINT TRIGGER section_components_disjoint_positions
  AFTER INSERT OR UPDATE OF position, section_id ON section_components
  DEFERRABLE INITIALLY DEFERRED
  FOR EACH ROW EXECUTE FUNCTION section_components_check_disjoint_positions();

COMMIT;
