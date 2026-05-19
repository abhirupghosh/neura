/**
 * NEURA-535 regression — the Inspector's right rail (360px on desktop)
 * must not propagate horizontal overflow up to the page body.
 *
 * Two prior PRs collided to cause this:
 *  - NEURA-533 (#137) tightened ``component-list.tsx`` with ``min-w-0``
 *    on the row + slug span, which surfaced the underlying weakness:
 *    the three grid columns themselves never had ``min-w-0`` set.
 *  - NEURA-534 (#138) introduced ``shotgun-stage/`` and beefed up the
 *    in-tab Shotgun grid (``lg:grid-cols-3``), whose variant cards
 *    have a ~180px ``min-content`` row (icon buttons + counts + the
 *    ``w-12`` rank input). Three of those in a 360px rail blew the
 *    rail wide, which cascaded out to the page body — the symptom
 *    on the user screenshot was the viewport scrolled to the right
 *    (so every label, breadcrumb, and component-list row was clipped
 *    from the LEFT).
 *
 * These tests are intentionally light: they don't render the live
 * components (which would require mocking the entire SWR + auth +
 * shotgun + toast stack); they assert that the relevant source files
 * contain the structural guard rails that prevent the regression.
 *
 * This protects against any future PR that strips the ``min-w-0``
 * back off any column or re-introduces ``lg:grid-cols-3`` inside the
 * 360px rail.
 */

import { readFileSync } from "node:fs";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";

import { describe, expect, it } from "vitest";

// Resolve paths against this test file's directory so the spec works
// regardless of the cwd vitest is invoked from. ``fileURLToPath`` is
// the robust way to convert ``import.meta.url`` to a POSIX path under
// happy-dom (whose ``new URL(...).pathname`` strips the leading
// ``/home/...`` segment).
const HERE = dirname(fileURLToPath(import.meta.url));

function read(rel: string): string {
  return readFileSync(resolve(HERE, rel), "utf8");
}

describe("NEURA-535 — Inspector layout overflow guard rails", () => {
  it("inspector-detail.tsx grid columns all carry min-w-0", () => {
    const src = read("../inspector-detail.tsx");

    // Locate the desktop grid block. Each <aside>/<section> grid item
    // must carry ``min-w-0`` so CSS grid is allowed to shrink the item
    // below its ``min-content`` width.
    const gridBlock = src.match(
      /lg:grid-cols-\[220px_minmax\(0,1fr\)_360px\][\s\S]*?<\/div>/,
    );
    expect(gridBlock, "desktop grid block not found").not.toBeNull();
    const block = gridBlock![0];

    // All three grid children should declare ``min-w-0``.
    const minWZeroOccurrences = (block.match(/min-w-0/g) ?? []).length;
    expect(minWZeroOccurrences).toBeGreaterThanOrEqual(3);

    // Specifically: the right-rail aside (the one with ``border-l``)
    // must include ``min-w-0`` — that's the rail that hosts the
    // 360px-bound DetailTabs surface.
    expect(block).toMatch(/border-l[\s\S]*?min-w-0|min-w-0[\s\S]*?border-l/);
  });

  it("inspector-detail.tsx root has overflow-x-hidden safety net", () => {
    const src = read("../inspector-detail.tsx");
    expect(src).toMatch(/-m-8[\s\S]*?overflow-x-hidden/);
  });

  it("detail-tabs.tsx tab body clips horizontal overflow at the rail boundary", () => {
    const src = read("../detail-tabs.tsx");

    // The wrapper around TabsContent must clip horizontal overflow so a
    // single wide tab (CodeMirror, ShotgunTab) cannot push the rail out.
    expect(src).toMatch(/overflow-x-hidden/);
    // Tab body should carry ``min-w-0`` so it participates in flex
    // shrinking.
    expect(src).toMatch(/min-w-0[^"]*flex-1[^"]*overflow-x-hidden/);
  });

  it("variant-grid.tsx stays single-column at narrow widths (NEURA-535 / NEURA-546)", () => {
    const src = read("../shotgun/variant-grid.tsx");
    // Strip comment blocks before pattern-matching so the assertion
    // doesn't trip on annotations inside doc comments.
    const codeOnly = src.replace(/\/\*[\s\S]*?\*\//g, "");
    // The aggressive ``lg:grid-cols-3`` (NEURA-534 affordance) forced
    // three ~180px-min-content cards into a 360px rail. The
    // side-by-side experience now lives on the full-canvas main-stage
    // route, and the right-rail tab uses Pinterest-style CSS columns
    // (NEURA-546) which start at ``columns-1`` and only widen at ``lg``+.
    expect(codeOnly).not.toMatch(/lg:grid-cols-3/);
    expect(codeOnly).not.toMatch(/lg:grid-cols-2/);
    // Either the legacy ``grid-cols-1`` or the new ``columns-1`` start
    // satisfies the single-column-at-base-width invariant.
    expect(codeOnly).toMatch(/grid-cols-1|columns-1/);
  });

  it("variant-card.tsx vote row uses flex-wrap so it can shrink", () => {
    const src = read("../shotgun/variant-card.tsx");
    // The voting row (thumbs-up + count + thumbs-down + count + rank
    // input + saving spinner) is the widest ``min-content`` row inside
    // a variant card. ``flex-wrap`` lets the rank label drop onto a
    // second line on narrow widths instead of forcing horizontal
    // overflow.
    expect(src).toMatch(/flex flex-wrap items-center gap-1/);
  });
});
