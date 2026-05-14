-- =============================================================================
-- 005 — Add ``slot_name`` and ``props_override`` to ``screen_sections``
-- =============================================================================
-- Target DB: design-system Postgres (NOT neura's main MySQL).
--
-- Context: surfaced by the Pepper hero-flows MCP seed run on 2026-05-14
-- (see ``.context/seed-pepper-flows/README.md`` gap #1). Every single
-- ``add_screen_section`` call against production returned 500 internal_error.
--
-- Investigation:
--   * The writer SQL in ``src/neura/design_system/writers.py`` (around line
--     773 in ``ScreenSectionWriter``) inserts both ``slot_name`` and
--     ``props_override``.
--   * The committed test fixture (``tests/fixtures/design_system_prod_schema.sql``,
--     ``screen_sections`` table definition) declares both columns.
--   * The writer parity test
--     ``tests/design_system/test_writers_schema_parity.py::TestScreenSectionWriter``
--     PASSES against that fixture (verified locally with Postgres 16 +
--     pytest-postgresql on 2026-05-14).
--   * Therefore the writer SQL and the fixture agree; the live production
--     ``screen_sections`` table must be missing these two columns. This
--     migration is what brings prod into parity with the fixture.
--
-- Both columns are nullable so existing rows are unaffected; the writer
-- already passes NULL for ``slot_name`` and ``NULL`` / serialised JSON for
-- ``props_override`` when the caller omits them.
-- =============================================================================

BEGIN;

ALTER TABLE screen_sections
    ADD COLUMN IF NOT EXISTS slot_name      TEXT;

ALTER TABLE screen_sections
    ADD COLUMN IF NOT EXISTS props_override JSONB;

COMMIT;
