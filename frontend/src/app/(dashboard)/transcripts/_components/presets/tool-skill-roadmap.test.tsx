/**
 * `computeGrowth` unit tests.
 *
 * The growth rail is the preset's entire analytical claim — which
 * tools are "worth investing more in" — and it was previously
 * unexercised. These tests pin the ordering, the half-over-half split
 * boundaries (including the asymmetric odd-length case) and the
 * zero-denominator sentinels, so a refactor of the arithmetic has to
 * be a deliberate decision rather than a silent one.
 *
 * Pure-function tests only: nothing here mounts the component.
 */

import { describe, expect, it } from "vitest";

import { seriesColor, type ChartSeries } from "@/components/charts/chart-shared";

import { computeGrowth } from "./tool-skill-roadmap";

function s(key: string, values: number[], color?: string): ChartSeries {
  return { key, label: key.toUpperCase(), values, ...(color ? { color } : {}) };
}

describe("computeGrowth ordering", () => {
  it("sorts by total DESC, not by growth", () => {
    // `small` is the fastest grower (0 -> 4) but the smallest total,
    // so it must land last.
    const rows = computeGrowth([
      s("small", [0, 0, 2, 2]),
      s("big", [50, 50, 40, 40]),
      s("mid", [10, 10, 10, 10]),
    ]);
    expect(rows.map((r) => r.key)).toEqual(["big", "mid", "small"]);
    expect(rows[0].total).toBe(180);
    // …and the last row is indeed the one with the highest growth.
    expect(rows[2].growthPct).toBe(100);
    expect(rows[0].growthPct).toBe(-20);
  });

  it("carries the series label through untouched", () => {
    const rows = computeGrowth([s("bash", [1, 2])]);
    expect(rows[0].label).toBe("BASH");
    expect(rows[0].key).toBe("bash");
  });

  it("returns an empty list for an empty series list", () => {
    expect(computeGrowth([])).toEqual([]);
  });
});

describe("computeGrowth with fewer than two buckets", () => {
  it("reports null growth and a zero total for no values", () => {
    const [row] = computeGrowth([s("none", [])]);
    expect(row.growthPct).toBeNull();
    expect(row.total).toBe(0);
  });

  it("reports null growth and the plain sum for a single value", () => {
    const [row] = computeGrowth([s("one", [5])]);
    expect(row.growthPct).toBeNull();
    expect(row.total).toBe(5);
  });
});

describe("computeGrowth split boundaries", () => {
  it("splits an even-length series down the middle", () => {
    // mid = 2 -> older [1,1] = 2, newer [2,2] = 4 -> +100%.
    const [row] = computeGrowth([s("even", [1, 1, 2, 2])]);
    expect(row.total).toBe(6);
    expect(row.growthPct).toBe(100);
  });

  it("gives the extra bucket of an odd-length series to the newer half", () => {
    // mid = floor(3/2) = 1 -> older [1] = 1, newer [2,3] = 5 -> +400%.
    // Asserted explicitly: the split is asymmetric, and that is exactly
    // the kind of detail a refactor breaks without any visible failure.
    const [row] = computeGrowth([s("odd", [1, 2, 3])]);
    expect(row.total).toBe(6);
    expect(row.growthPct).toBe(400);
  });

  it("reports negative growth when the newer half shrinks", () => {
    // older [4,4] = 8, newer [1,1] = 2 -> -75%.
    const [row] = computeGrowth([s("falling", [4, 4, 1, 1])]);
    expect(row.growthPct).toBe(-75);
  });

  it("reports flat growth when both halves match", () => {
    const [row] = computeGrowth([s("flat", [3, 3, 3, 3])]);
    expect(row.growthPct).toBe(0);
  });
});

describe("computeGrowth zero-denominator sentinels", () => {
  it("reports exactly 100 for a new entrant rather than Infinity", () => {
    const [row] = computeGrowth([s("new", [0, 0, 7, 9])]);
    expect(row.growthPct).toBe(100);
    expect(Number.isFinite(row.growthPct as number)).toBe(true);
  });

  it("reports 0 when both halves are zero", () => {
    const [row] = computeGrowth([s("silent", [0, 0, 0, 0])]);
    expect(row.growthPct).toBe(0);
    expect(row.total).toBe(0);
  });
});

describe("computeGrowth colour assignment", () => {
  it("palette-cycles on the pre-sort index", () => {
    // Input order is idx 0 = "small", idx 1 = "big"; sorting puts "big"
    // first but it keeps the colour it was given as the second input.
    const rows = computeGrowth([s("small", [1, 1]), s("big", [50, 50])]);
    expect(rows[0].key).toBe("big");
    expect(rows[0].color).toBe(seriesColor(1));
    expect(rows[1].color).toBe(seriesColor(0));
  });

  it("keeps an explicit colour after sorting moves the row", () => {
    const rows = computeGrowth([
      s("small", [1, 1]),
      s("big", [50, 50], "oklch(0.5 0.2 30)"),
    ]);
    expect(rows[0].key).toBe("big");
    expect(rows[0].color).toBe("oklch(0.5 0.2 30)");
  });
});
