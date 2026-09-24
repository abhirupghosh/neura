/**
 * Pure adapters from productivity API payloads to the shared chart kit's
 * `{xLabels, series[]}` shape (`@/components/charts/chart-shared`).
 */

import type { ChartDatum, ChartSeries } from "@/components/charts/chart-shared";
import type {
  BreakdownRow,
  ProductivityTimeseriesResponse,
} from "@/lib/api/productivity";
import { rollingMean } from "@/lib/productivity-filters";

/**
 * Chart buckets carry the *wall-clock* time of the bucket start in the
 * selected tz. The API sends `t` with the tz offset (`…T00:00:00+05:30`);
 * the shared chart kit formats labels in UTC, so parsing that as an
 * instant would label an IST day bucket with the previous date. Dropping
 * the offset and pinning `Z` makes the kit print the local date/hour.
 */
export function wallClockKey(t: string): string {
  const m = /^(\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(?::\d{2})?)/.exec(t);
  return m ? `${m[1].length === 16 ? `${m[1]}:00` : m[1]}Z` : t;
}

/**
 * Categorical series colours (`--chart-person-*` in globals.css): clay,
 * teal, sage, slate-blue, kraft, plum. The app's `--chart-1..5` are a grey
 * ramp, which cannot tell three people apart.
 */
export const CATEGORICAL_SLOTS = 6;
export function categoricalColor(index: number): string {
  return `var(--chart-person-${(index % CATEGORICAL_SLOTS) + 1})`;
}

/** The org-total series stays neutral so it never reads as a person. */
export const ORG_TOTAL_COLOR = "var(--muted-foreground)";

/** A missing (null / non-finite) API value; plotted as a gap. */
const MISSING = Number.NaN;

function num(v: number | null | undefined): number {
  return typeof v === "number" && Number.isFinite(v) ? v : MISSING;
}

/**
 * Axis label grain. Hourly buckets over more than two days label by date:
 * "14:00" repeated across a month says nothing about *when*.
 */
export function axisBucket(
  grain: "hour" | "day" | "week",
  bucketCount: number,
): "hour" | "day" | "week" {
  return grain === "hour" && bucketCount > 48 ? "day" : grain;
}

/** NaN → 0, for charts that stack or fill (they cannot draw a gap). */
export function zeroFillMissing(data: ChartDatum): ChartDatum {
  return {
    ...data,
    series: data.series.map((s) => ({
      ...s,
      values: s.values.map((v) => (Number.isFinite(v) ? v : 0)),
    })),
  };
}

/**
 * One chart per metric: a series per user (or the `ALL` rollup), aligned
 * on the union of bucket timestamps and zero-filled.
 */
export function timeseriesToChart(
  resp: ProductivityTimeseriesResponse | undefined,
  metric: string,
  labelFor: (userId: string) => string,
  rolling = 0,
  colorFor?: (userId: string) => string | undefined,
): ChartDatum {
  const series = resp?.series.filter((s) => s.metric === metric) ?? [];
  if (series.length === 0) return { xLabels: [], series: [] };
  const buckets = new Set<string>();
  for (const s of series) for (const p of s.points) buckets.add(wallClockKey(p.t));
  const xLabels = Array.from(buckets).sort();
  const out: ChartSeries[] = series.map((s) => {
    // Absent buckets are zero (the contract zero-fills counts); an explicit
    // `null` is a ratio with no denominator and stays missing.
    const byT = new Map(s.points.map((p) => [wallClockKey(p.t), num(p.v)]));
    const values = xLabels.map((t) => byT.get(t) ?? 0);
    return {
      key: s.user_id,
      label: labelFor(s.user_id),
      color: colorFor?.(s.user_id),
      values: rolling > 1 ? rollingMean(values, rolling) : values,
    };
  });
  return { xLabels, series: out };
}

/** Several metrics for one scope as series of one chart (metric = series). */
export function metricsAsSeries(
  resp: ProductivityTimeseriesResponse | undefined,
  metrics: { key: string; label: string }[],
): ChartDatum {
  const buckets = new Set<string>();
  for (const s of resp?.series ?? []) for (const p of s.points) buckets.add(wallClockKey(p.t));
  const xLabels = Array.from(buckets).sort();
  if (xLabels.length === 0) return { xLabels: [], series: [] };
  const series = metrics.map(({ key, label }) => {
    // A bucket where every contribution is null stays missing.
    const totals = new Map<string, number>();
    for (const s of resp?.series ?? []) {
      if (s.metric !== key) continue;
      for (const p of s.points) {
        const t = wallClockKey(p.t);
        const v = num(p.v);
        const prev = totals.get(t);
        if (!Number.isFinite(v)) {
          if (prev === undefined) totals.set(t, MISSING);
        } else {
          totals.set(t, prev === undefined || !Number.isFinite(prev) ? v : prev + v);
        }
      }
    }
    return { key, label, values: xLabels.map((t) => totals.get(t) ?? 0) };
  });
  return {
    xLabels,
    series: series.map((x, i) => ({ ...x, color: categoricalColor(i) })),
  };
}

export interface BreakdownTotal {
  key: string;
  metrics: Record<string, number>;
}

/**
 * Sum breakdown rows across users per key. Keeps first-seen key order
 * (the backend's order), which matters for ordinal dims like length buckets.
 * Only additive metrics should be read from the result.
 */
export function sumBreakdown(rows: BreakdownRow[] | undefined): BreakdownTotal[] {
  const map = new Map<string, Record<string, number>>();
  for (const r of rows ?? []) {
    const acc = map.get(r.key) ?? {};
    for (const [m, v] of Object.entries(r.metrics)) {
      if (typeof v === "number" && Number.isFinite(v)) acc[m] = (acc[m] ?? 0) + v;
    }
    map.set(r.key, acc);
  }
  return Array.from(map, ([key, metrics]) => ({ key, metrics }));
}

/** Categorical bar datum: x = keys, one series per metric. */
export function breakdownToChart(
  totals: BreakdownTotal[],
  metrics: { key: string; label: string }[],
): ChartDatum {
  return {
    xLabels: totals.map((t) => t.key),
    series: metrics.map(({ key, label }) => ({
      key,
      label,
      values: totals.map((t) => t.metrics[key] ?? 0),
    })),
  };
}

/**
 * Parse a `weekday_hour` breakdown key. Contract v1 leaves the format
 * open; we accept `"<dow>:<hour>"` / `"<dow>-<hour>"` / `"<dow>_<hour>"`
 * with dow 0-6 = Sunday-Saturday (Postgres `EXTRACT(DOW)`), and treat
 * 7 as Sunday (ISO). Returns null for anything else.
 */
export function parseWeekdayHour(key: string): { day: number; hour: number } | null {
  const m = /^(\d)\D(\d{1,2})$/.exec(key.trim());
  if (!m) return null;
  const day = Number(m[1]) % 7;
  const hour = Number(m[2]);
  if (hour < 0 || hour > 23) return null;
  return { day, hour };
}

/** 7x24 grid (row 0 = Sunday) of `metric` summed across users. */
export function weekdayHourGrid(rows: BreakdownRow[] | undefined, metric: string): number[][] {
  const grid = Array.from({ length: 7 }, () => new Array<number>(24).fill(0));
  for (const r of rows ?? []) {
    const cell = parseWeekdayHour(r.key);
    const v = r.metrics[metric];
    if (!cell || typeof v !== "number" || !Number.isFinite(v)) continue;
    grid[cell.day][cell.hour] += v;
  }
  return grid;
}

/**
 * Length-bucket keys arrive sort-prefixed (`"a. <20 chars"`, `"b. 20-79"`);
 * the prefix is for ordering, not for reading.
 */
export function lengthBucketLabel(key: string): string {
  return key.replace(/^[a-z]\.\s*/, "").replace(/\s*chars$/, "");
}
