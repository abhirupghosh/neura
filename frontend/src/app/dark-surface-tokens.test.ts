/**
 * The hand-written dark values for `--surface-*`, and the reason they exist.
 *
 * `globals.css` overrides `--surface-{warning,success,info,error}` (and their
 * `-border`/`-foreground` pairs) inside `.dark`. That is an APP-WIDE change —
 * `status-badge`, the pr-checks pills, the GitHub issue/PR lists, the Notion
 * cards, the sales timeline and the chat message bubbles all read these
 * tokens — made from inside one workstream, so it needs something pinning it
 * that is not a screenshot of the surface that prompted it.
 *
 * Two things are asserted, and the second is the one that matters:
 *
 *   1. the override really is dark (a status strip on a near-black page must
 *      not be the brightest thing on screen);
 *   2. the generated `neura-tokens.css` still repeats its LIGHT values
 *      inside `.dark`, which is the ONLY justification for overriding it here.
 *
 * (2) is deliberately a tripwire. The generated file is rebuilt from the
 * design-system database and imported BEFORE `globals.css`, so once the
 * design system ships real dark values this override would silently keep
 * winning and the design system would quietly lose control of four token
 * families. When that day comes this test fails, and the fix is to delete the
 * `.dark` block in `globals.css` — not to relax the assertion.
 */

import { readFileSync } from "node:fs";
import path from "node:path";

import { describe, expect, it } from "vitest";

const APP_DIR = path.join(process.cwd(), "src", "app");
const GLOBALS = readFileSync(path.join(APP_DIR, "globals.css"), "utf8");
const GENERATED = readFileSync(path.join(APP_DIR, "neura-tokens.css"), "utf8");

const FAMILIES = ["warning", "success", "info", "error"] as const;

/**
 * Every custom property a file's `.dark` blocks end up declaring.
 *
 * Folded in source order with later declarations winning, which is what the
 * cascade does between same-specificity rules — a file can carry several
 * `.dark` blocks, and reading only one of them would assert about a rule that
 * something below it overrides.
 */
function darkTokens(css: string): Map<string, string> {
  const blocks = Array.from(css.matchAll(/^\.dark\s*\{([^}]*)\}/gm));
  if (blocks.length === 0) throw new Error("no `.dark` block found");
  const declarations = new Map<string, string>();
  for (const block of blocks) {
    for (const line of block[1].split(";")) {
      const match = /^\s*(--[\w-]+)\s*:\s*(.+?)\s*$/.exec(line);
      if (match) declarations.set(match[1], match[2]);
    }
  }
  return declarations;
}

/** The `L` of an `oklch(L C H)` literal, 0 (black) to 1 (white). */
function lightness(value: string): number {
  const match = /^oklch\(\s*([\d.]+)/.exec(value);
  if (!match) throw new Error(`not an oklch literal: ${value}`);
  return Number(match[1]);
}

describe("dark-mode status surfaces", () => {
  const override = darkTokens(GLOBALS);
  const generated = darkTokens(GENERATED);

  it.each(FAMILIES)("paints --surface-%s dark, not light", (family) => {
    const background = override.get(`--surface-${family}`);
    expect(background, `globals.css does not define --surface-${family} for .dark`).toBeDefined();
    // Comfortably below the midpoint: a tinted panel, not a lit one.
    expect(lightness(background!)).toBeLessThan(0.4);
  });

  it.each(FAMILIES)("keeps --surface-%s-foreground legible against it", (family) => {
    const background = lightness(override.get(`--surface-${family}`)!);
    const foreground = lightness(override.get(`--surface-${family}-foreground`)!);
    // Not a contrast-ratio calculation — a direction check. The foreground
    // has to be the light one, by a wide margin.
    expect(foreground - background).toBeGreaterThan(0.5);
  });

  it.each(FAMILIES)(
    "still has a reason to override --surface-%s at all",
    (family) => {
      /*
       * The tripwire. `neura-tokens.css` currently repeats its light
       * values inside `.dark`; the moment it stops, this override is stale
       * and must be deleted rather than left to outrank the design system.
       */
      const stillLight = generated.get(`--surface-${family}`);
      expect(
        stillLight,
        `neura-tokens.css no longer defines --surface-${family} for .dark — ` +
          "drop the hand-written `.dark` block in globals.css",
      ).toBeDefined();
      expect(
        lightness(stillLight!),
        `neura-tokens.css now ships a real dark --surface-${family} — ` +
          "drop the hand-written `.dark` block in globals.css",
      ).toBeGreaterThan(0.8);
    },
  );
});
