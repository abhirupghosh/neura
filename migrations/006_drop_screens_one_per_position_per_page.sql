-- =============================================================================
-- 006 — Drop the ``screens_one_per_position_per_page`` unique index
-- =============================================================================
-- Target DB: design-system Postgres.
--
-- Schema context: ``position_in_screen`` is a layout-region enum
-- (main / navbar / sidebars / header_bar / footer_bar / modal / overlay /
-- drawer / bottom_sheet). The original v2 design enforced one screen per
-- region per page via UNIQUE (page_id, position_in_screen).
--
-- v2.3 design intent (per ``schema_v2.md`` §position_in_screen and vienna's
-- flows_schema_mapping_pepper.html):
--
--   "Linear wizard ordering is no longer the model — action_sequences govern
--    which screen comes after which."
--
-- Wizard pages legitimately need multiple screens in the same layout region
-- (five onboarding steps all rendering in 'main'); progression is governed
-- by ``action_sequences``, not by a column constraint. Keeping the unique
-- index blocks the canonical onboarding flow from being seeded.
--
-- Dropping the constraint:
--   * The non-unique ``screens_position_idx`` on (page_id, position_in_screen)
--     stays — query performance is unchanged.
--   * The ``screens_one_default_per_page`` partial unique index (one default
--     screen per page) is independent and stays.
--   * Consumers that previously assumed at-most-one-screen-per-region must
--     now disambiguate via action_sequences (which is the documented model).
-- =============================================================================

BEGIN;

DROP INDEX IF EXISTS screens_one_per_position_per_page;

COMMIT;
