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
 * One chart per metric: a series per user (or the `ALL` rollup), aligned
 * on the union of bucket timestamps and zero-filled.
 */
export function timeseriesToChart(
  resp: ProductivityTimeseriesResponse | undefined,
  metric: string,
  labelFor: (userId: string) => string,
  rolling = 0,
): ChartDatum {
  const series = resp?.series.filter((s) => s.metric === metric) ?? [];
  if (series.length === 0) return { xLabels: [], series: [] };
  const buckets = new Set<string>();
  for (const s of series) for (const p of s.points) buckets.add(p.t);
  const xLabels = Array.from(buckets).sort();
  const out: ChartSeries[] = series.map((s) => {
    const byT = new Map(s.points.map((p) => [p.t, p.v ?? 0]));
    const values = xLabels.map((t) => byT.get(t) ?? 0);
    return {
      key: s.user_id,
      label: labelFor(s.user_id),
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
  for (const s of resp?.series ?? []) for (const p of s.points) buckets.add(p.t);
  const xLabels = Array.from(buckets).sort();
  if (xLabels.length === 0) return { xLabels: [], series: [] };
  const series = metrics.map(({ key, label }) => {
    const totals = new Map<string, number>();
    for (const s of resp?.series ?? []) {
      if (s.metric !== key) continue;
      for (const p of s.points) totals.set(p.t, (totals.get(p.t) ?? 0) + (p.v ?? 0));
    }
    return { key, label, values: xLabels.map((t) => totals.get(t) ?? 0) };
  });
  return { xLabels, series };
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
