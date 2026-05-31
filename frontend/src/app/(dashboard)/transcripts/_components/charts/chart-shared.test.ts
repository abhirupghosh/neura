/**
 * Chart helper tests (NEURA-652).
 *
 * Covers the deterministic pure parts: `formatMetricLabel` (compact
 * number formatting), `niceMax` (tick-friendly y-axis upper bound),
 * `pivotAggToChart` (envelope -> chart-datum pivot).
 */

import { describe, expect, it } from "vitest";

import type { AggResponse } from "@/lib/api/telemetry-agg";

import {
  formatBucketLabel,
  formatMetricLabel,
  niceMax,
  pivotAggToChart,
  seriesColor,
  seriesTotal,
  stackTotal,
  yTicks,
} from "./chart-shared";

describe("formatMetricLabel", () => {
  it("returns 0 verbatim", () => {
    expect(formatMetricLabel(0)).toBe("0");
  });

  it("uses k suffix above 1000", () => {
    expect(formatMetricLabel(1500)).toBe("1.5k");
    expect(formatMetricLabel(12_300)).toBe("12.3k");
  });

  it("uses M suffix above 1_000_000", () => {
    expect(formatMetricLabel(2_500_000)).toBe("2.5M");
  });

  it("rounds 10-999 to whole numbers", () => {
    expect(formatMetricLabel(47)).toBe("47");
    expect(formatMetricLabel(999)).toBe("999");
  });

  it("preserves one decimal for small numbers", () => {
    expect(formatMetricLabel(0.5)).toBe("0.50");
    expect(formatMetricLabel(3.7)).toBe("3.7");
  });
});

describe("niceMax", () => {
  it("returns 1 for non-positive input", () => {
    expect(niceMax(0)).toBe(1);
    expect(niceMax(-5)).toBe(1);
  });

  it("rounds up to a tick-friendly bound", () => {
    expect(niceMax(7)).toBe(10);
    expect(niceMax(23)).toBe(50);
    expect(niceMax(127)).toBe(200);
    expect(niceMax(810)).toBe(1000);
  });
});

describe("yTicks", () => {
  it("produces an inclusive tick list of the requested count", () => {
    const ticks = yTicks(100, 4);
    expect(ticks).toEqual([0, 25, 50, 75, 100]);
  });

  it("degrades cleanly on 0 max", () => {
    expect(yTicks(0)).toEqual([0]);
  });
});

describe("seriesColor", () => {
  it("cycles through the palette", () => {
    const c0 = seriesColor(0);
    const c6 = seriesColor(6);
    expect(c0).toBe(c6);
  });

  it("respects an explicit override", () => {
    expect(seriesColor(0, "red")).toBe("red");
  });
});

describe("formatBucketLabel", () => {
  it("returns HH:00 for hour grain", () => {
    expect(formatBucketLabel("2026-05-31T14:00:00Z", "hour")).toBe("14:00");
  });

  it("returns Mon DD for day grain", () => {
    // Locale-formatted; just assert it contains the day number.
    expect(formatBucketLabel("2026-05-31T00:00:00Z", "day")).toContain("31");
  });

  it("survives an invalid date", () => {
    expect(formatBucketLabel("not-a-date", "day")).toBe("not-a-date");
  });
});

describe("seriesTotal + stackTotal", () => {
  it("totals a series", () => {
    expect(
      seriesTotal({
        key: "k",
        label: "l",
        values: [1, 2, 3, 4],
      }),
    ).toBe(10);
  });

  it("totals a stack across series at one x index", () => {
    const series = [
      { key: "a", label: "a", values: [1, 2, 3] },
      { key: "b", label: "b", values: [4, 5, 6] },
    ];
    expect(stackTotal(series, 0)).toBe(5);
    expect(stackTotal(series, 2)).toBe(9);
  });
});

describe("pivotAggToChart", () => {
  it("returns empty datum on an empty response", () => {
    const datum = pivotAggToChart(undefined, ["sessions"], () => "x");
    expect(datum.xLabels).toEqual([]);
    expect(datum.series).toEqual([]);
  });

  it("groups rows by series key and aligns to a shared x-axis", () => {
    const resp: AggResponse<
      { tool_name_canonical: string },
      { tool_calls: number; tool_errors: number }
    > = {
      bucket: "day",
      from: "2026-05-24T00:00:00Z",
      to: "2026-05-31T00:00:00Z",
      total_buckets: 2,
      total_dimensions: 2,
      rows: [
        {
          bucket: "2026-05-30T00:00:00Z",
          dimensions: { tool_name_canonical: "shell" },
          metrics: { tool_calls: 10, tool_errors: 1 },
        },
        {
          bucket: "2026-05-30T00:00:00Z",
          dimensions: { tool_name_canonical: "file_read" },
          metrics: { tool_calls: 4, tool_errors: 0 },
        },
        {
          bucket: "2026-05-31T00:00:00Z",
          dimensions: { tool_name_canonical: "shell" },
          metrics: { tool_calls: 7, tool_errors: 2 },
        },
      ],
    };
    const datum = pivotAggToChart(
      resp,
      ["tool_calls"],
      (d) => d.tool_name_canonical,
    );
    expect(datum.xLabels).toEqual([
      "2026-05-30T00:00:00Z",
      "2026-05-31T00:00:00Z",
    ]);
    // shell ranks above file_read on total.
    expect(datum.series[0].label).toBe("shell");
    expect(datum.series[0].values).toEqual([10, 7]);
    // file_read gets a zero-fill on the missing bucket.
    expect(datum.series[1].label).toBe("file_read");
    expect(datum.series[1].values).toEqual([4, 0]);
  });

  it("creates per-metric series when multiple metric keys are passed", () => {
    const resp: AggResponse<
      Record<string, unknown>,
      { hook_blocks: number; tool_errors: number }
    > = {
      bucket: "hour",
      from: "2026-05-31T00:00:00Z",
      to: "2026-05-31T03:00:00Z",
      total_buckets: 2,
      total_dimensions: 1,
      rows: [
        {
          bucket: "2026-05-31T01:00:00Z",
          dimensions: {},
          metrics: { hook_blocks: 1, tool_errors: 5 },
        },
        {
          bucket: "2026-05-31T02:00:00Z",
          dimensions: {},
          metrics: { hook_blocks: 2, tool_errors: 6 },
        },
      ],
    };
    const datum = pivotAggToChart(
      resp,
      ["hook_blocks", "tool_errors"],
      () => "all",
    );
    expect(datum.xLabels.length).toBe(2);
    // Two series — one per metric.
    expect(datum.series.map((s) => s.label).sort()).toEqual(
      ["all (hook_blocks)", "all (tool_errors)"].sort(),
    );
    // tool_errors ranks above hook_blocks by total — leads the sort.
    expect(datum.series[0].label).toContain("tool_errors");
  });
});
