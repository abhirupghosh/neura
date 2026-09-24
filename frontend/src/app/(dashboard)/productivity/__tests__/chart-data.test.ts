import { describe, expect, it } from "vitest";

import type { BreakdownRow } from "@/lib/api/productivity";

import {
  axisBucket,
  breakdownToChart,
  lengthBucketLabel,
  wallClockKey,
  zeroFillMissing,
  metricsAsSeries,
  parseWeekdayHour,
  sumBreakdown,
  timeseriesToChart,
  weekdayHourGrid,
} from "../_components/chart-data";

const label = (id: string) => (id === "ALL" ? "Everyone" : id.toUpperCase());

describe("timeseriesToChart", () => {
  const resp = {
    grain: "day" as const,
    series: [
      { user_id: "a", metric: "m", points: [{ t: "2026-09-02", v: 2 }, { t: "2026-09-01", v: 1 }] },
      { user_id: "b", metric: "m", points: [{ t: "2026-09-03", v: 5 }] },
      { user_id: "a", metric: "other", points: [{ t: "2026-09-01", v: 9 }] },
    ],
  };

  it("aligns on the union of buckets, zero-fills, labels per person", () => {
    const c = timeseriesToChart(resp, "m", label);
    expect(c.xLabels).toEqual(["2026-09-01", "2026-09-02", "2026-09-03"]);
    expect(c.series).toEqual([
      { key: "a", label: "A", values: [1, 2, 0] },
      { key: "b", label: "B", values: [0, 0, 5] },
    ]);
  });

  it("applies the rolling mean and handles no data", () => {
    expect(timeseriesToChart(resp, "m", label, 3).series[0].values).toEqual([1, 1.5, 1]);
    expect(timeseriesToChart(undefined, "m", label)).toEqual({ xLabels: [], series: [] });
  });

  it("metricsAsSeries sums users per metric", () => {
    const c = metricsAsSeries(resp, [{ key: "m", label: "M" }]);
    expect(c.series[0].values).toEqual([1, 2, 5]);
  });
});

describe("breakdown helpers", () => {
  const rows: BreakdownRow[] = [
    { user_id: "a", key: "neura", metrics: { prompts: 3, agent_hours: null } },
    { user_id: "b", key: "neura", metrics: { prompts: 4 } },
    { user_id: "a", key: "skills", metrics: { prompts: 1 } },
  ];

  it("sums across users in first-seen order, skipping nulls", () => {
    expect(sumBreakdown(rows)).toEqual([
      { key: "neura", metrics: { prompts: 7 } },
      { key: "skills", metrics: { prompts: 1 } },
    ]);
  });

  it("breakdownToChart makes a categorical datum", () => {
    expect(breakdownToChart(sumBreakdown(rows), [{ key: "prompts", label: "P" }])).toEqual({
      xLabels: ["neura", "skills"],
      series: [{ key: "prompts", label: "P", values: [7, 1] }],
    });
  });

  it("parses weekday_hour keys (0/7 = Sunday) and builds the grid", () => {
    expect(parseWeekdayHour("1:09")).toEqual({ day: 1, hour: 9 });
    expect(parseWeekdayHour("7-23")).toEqual({ day: 0, hour: 23 });
    expect(parseWeekdayHour("Mon 9")).toBeNull();
    expect(parseWeekdayHour("1:24")).toBeNull();
    const g = weekdayHourGrid(
      [
        { user_id: "a", key: "1:09", metrics: { prompts: 2 } },
        { user_id: "b", key: "1:09", metrics: { prompts: 3 } },
      ],
      "prompts",
    );
    expect(g[1][9]).toBe(5);
    expect(g.flat().reduce((a, b) => a + b, 0)).toBe(5);
  });
});

describe("missing ratio points", () => {
  const resp = {
    grain: "day" as const,
    series: [
      {
        user_id: "a",
        metric: "r",
        points: [
          { t: "2026-09-01T00:00:00Z", v: 100 },
          { t: "2026-09-02T00:00:00Z", v: null as unknown as number },
          { t: "2026-09-03T00:00:00Z", v: 100 },
        ],
      },
    ],
  };

  it("keeps null as a gap instead of plotting 0", () => {
    const { series } = timeseriesToChart(resp, "r", label);
    expect(series[0].values[0]).toBe(100);
    expect(Number.isNaN(series[0].values[1])).toBe(true);
  });

  it("excludes gaps from rolling means", () => {
    const { series } = timeseriesToChart(resp, "r", label, 3);
    expect(series[0].values[2]).toBe(100);
    expect(Number.isNaN(series[0].values[1])).toBe(true);
  });

  it("metricsAsSeries: all-null bucket stays missing, partial nulls are skipped", () => {
    const two = {
      grain: "day" as const,
      series: [
        ...resp.series,
        { user_id: "b", metric: "r", points: [{ t: "2026-09-01T00:00:00Z", v: 5 }, { t: "2026-09-02T00:00:00Z", v: null as unknown as number }] },
      ],
    };
    const { series } = metricsAsSeries(two, [{ key: "r", label: "R" }]);
    expect(series[0].values[0]).toBe(105);
    expect(Number.isNaN(series[0].values[1])).toBe(true);
  });

  it("zeroFillMissing for stacked / filled charts", () => {
    expect(zeroFillMissing({ xLabels: ["x", "y"], series: [{ key: "k", label: "k", values: [1, Number.NaN] }] }).series[0].values).toEqual([1, 0]);
  });
});

describe("bucket labels", () => {
  it("drops the tz offset so labels show the local wall clock", () => {
    expect(wallClockKey("2026-09-20T00:00:00+05:30")).toBe("2026-09-20T00:00:00Z");
    expect(wallClockKey("2026-09-20T13:00:00-07:00")).toBe("2026-09-20T13:00:00Z");
    expect(wallClockKey("2026-09-20T13:00:00Z")).toBe("2026-09-20T13:00:00Z");
  });

  it("hourly axes over more than two days label by date", () => {
    expect(axisBucket("hour", 24)).toBe("hour");
    expect(axisBucket("hour", 720)).toBe("day");
    expect(axisBucket("week", 720)).toBe("week");
  });

  it("strips the sort prefix from length buckets", () => {
    expect(lengthBucketLabel("a. <20 chars")).toBe("<20");
    expect(lengthBucketLabel("f. 1.5k-5k")).toBe("1.5k-5k");
  });
});
