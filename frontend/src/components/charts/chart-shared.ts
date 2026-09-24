/**
 * Shared primitives for the custom SVG charts used by
 * `/transcripts/analytics` (NEURA-652).
 *
 * Why a small in-repo chart library instead of Recharts: the four
 * presets need stylistic continuity (concentric border radii on
 * stacked bars, ghost P50 overlays, nested Gantt rows, error markers
 * that scale + fade on hover) that Recharts makes hard to override
 * without ejecting into raw SVG anyway. Building the few primitives
 * we need directly keeps every visual lever in our hands and lets us
 * apply the project's `make-interfaces-feel-better` discipline
 * (tabular-nums on counters, optical-not-geometric label alignment,
 * shadows-over-borders on hover, no `transition: all`).
 *
 * The library is intentionally minimal — every chart is built from
 * the same `{xLabels, series[]}` shape with a deterministic palette
 * and a small set of layout constants.
 */

// ---------------------------------------------------------------------------
// Palette
// ---------------------------------------------------------------------------

/**
 * The chart palette is keyed off CSS variables so it inherits dark /
 * light mode. The order is the assignment order for series when no
 * explicit colour is passed.
 *
 * Picked for: 6 distinct hues that read in both modes, no pure red
 * outside the failure preset (we reserve red for "this is an error"
 * semantics), green not directly adjacent to teal (colourblind
 * separation).
 */
const SERIES_PALETTE = [
  "var(--chart-1, oklch(0.62 0.18 250))", // indigo
  "var(--chart-2, oklch(0.66 0.17 200))", // teal
  "var(--chart-3, oklch(0.72 0.16 145))", // green
  "var(--chart-4, oklch(0.72 0.18 80))", // amber
  "var(--chart-5, oklch(0.62 0.20 305))", // violet
  "var(--chart-6, oklch(0.66 0.16 35))", // coral
] as const;

/** Reserved for failure / error semantics in the failure-mining preset. */
export const ERROR_COLOR = "var(--chart-error, oklch(0.62 0.21 27))";

/**
 * "Ghost" overlay — used by the per-engineer-coaching preset to draw
 * the org P50 as a dashed line behind the user's series. Low contrast
 * on purpose: the live series should win the eye.
 */
export const GHOST_COLOR =
  "var(--chart-ghost, color-mix(in oklch, currentColor 35%, transparent))";

/**
 * Faint grid stroke. Matches the project's border tone in both modes
 * without us hard-coding hex values.
 */
export const GRID_STROKE = "var(--border)";

/** Foreground label / axis colour. */
export const LABEL_FILL = "var(--muted-foreground)";

export function seriesColor(index: number, override?: string): string {
  if (override) return override;
  return SERIES_PALETTE[index % SERIES_PALETTE.length];
}

// ---------------------------------------------------------------------------
// Layout constants
// ---------------------------------------------------------------------------

/**
 * Margin inside the SVG before any chart content. Picked so axis
 * labels never get cropped at the smallest 320px iPhone SE width.
 */
export const CHART_MARGIN = {
  top: 16,
  right: 16,
  bottom: 32,
  left: 48,
} as const;

/** Concentric corner radius for bars / cards inside the charts. */
export const BAR_RADIUS = 2;

// ---------------------------------------------------------------------------
// Shape contracts
// ---------------------------------------------------------------------------

export interface ChartSeries {
  /** Stable identity — used as React key + tooltip lookup. */
  key: string;
  /** Display label in the legend. */
  label: string;
  /** Optional explicit colour; otherwise palette-cycled. */
  color?: string;
  /**
   * Per-x-position values; length must equal `xLabels.length`. `NaN`
   * marks a missing point: the line chart draws a gap there.
   */
  values: number[];
  /**
   * If true, this series is a "ghost" overlay (P50 baseline) and is
   * drawn dashed + reduced opacity behind the live series.
   */
  ghost?: boolean;
}

export interface ChartDatum {
  xLabels: string[];
  series: ChartSeries[];
}

// ---------------------------------------------------------------------------
// Tick formatters
// ---------------------------------------------------------------------------

/**
 * Format an ISO timestamp into a short bucket label.
 *
 * Keeps the labels narrow enough to render on a 320px viewport
 * without overlap — 1-letter weekday abbreviations get the short
 * treatment, hours stay as `HH:00`.
 */
export function formatBucketLabel(iso: string, bucket: "hour" | "day" | "week"): string {
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso;
  if (bucket === "hour") {
    return `${String(d.getUTCHours()).padStart(2, "0")}:00`;
  }
  if (bucket === "week") {
    // e.g. "May 26" — same format as month grain for visual continuity
    return d.toLocaleDateString(undefined, {
      month: "short",
      day: "numeric",
      timeZone: "UTC",
    });
  }
  return d.toLocaleDateString(undefined, {
    month: "short",
    day: "numeric",
    timeZone: "UTC",
  });
}

/**
 * One decimal below 100, none at or above it — `1.5`, `12.3`, `999`.
 * Only used for the scaled (k / M / B) tiers; see `formatMetricLabel`
 * for why the threshold is there.
 */
function scaledDigits(v: number): string {
  return Math.abs(v) >= 100 ? String(Math.round(v)) : v.toFixed(1);
}

/**
 * Compact metric label — `1.2k`, `47`, `0`. Used on axis ticks and
 * the totals overlay. Always feeds into a `tabular-nums` span so
 * dynamic updates don't shift width.
 *
 * Width is what shapes the scaled tiers. The y-axis gutter is
 * `CHART_MARGIN.left` (48px), which holds about five glyphs at the
 * tick font size, and the SVG clips rather than overflows. Two rules
 * keep every label inside it:
 *
 *   1. A `B` tier at 1e9. Without it a billion formatted as
 *      `1000.0M` — seven glyphs — and rendered as `000.0M`, the
 *      leading digit sheared off, which reads as a plausible number
 *      three orders of magnitude wrong.
 *   2. Scaled tiers drop the decimal once the scaled value reaches
 *      100, so `999M` rather than `999.0M`. The decimal buys no
 *      meaningful precision at that size and costs two glyphs.
 *
 * `B` is deliberately the top tier: rule 2 already caps it at five
 * glyphs (1e12 reads `1000B`), so there is no `T` tier to maintain,
 * no promotion and no clamp. Nothing in telemetry — token counts
 * included — is plausibly above that.
 *
 * Behaviour below 1000 is unchanged: `0` verbatim, two decimals under
 * 1, one decimal to 10, a rounded integer to 1000.
 */
export function formatMetricLabel(n: number): string {
  if (n === 0) return "0";
  const abs = Math.abs(n);
  if (abs >= 1_000_000_000) return `${scaledDigits(n / 1_000_000_000)}B`;
  if (abs >= 1_000_000) return `${scaledDigits(n / 1_000_000)}M`;
  if (abs >= 1_000) return `${scaledDigits(n / 1_000)}k`;
  if (abs >= 10) return String(Math.round(n));
  // Single-decimal precision for small numbers (token rates, etc.) —
  // avoids the "0" vs "0.4" ambiguity that compact formatters often
  // collapse.
  return abs < 1 ? n.toFixed(2) : n.toFixed(1);
}

/**
 * Human-facing label for a telemetry user id.
 *
 * Telemetry rows carry an opaque `user_id` and nothing else — there
 * is no display-name source anywhere in the aggregate envelopes — so
 * a *labelled* short id is the honest ceiling for anyone who is not
 * the caller. Inventing a name is not on the table; printing the bare
 * hash (what every legend and list row used to do) reads as machine
 * debris rather than a person, and leaves the caller unable to find
 * themselves in their own chart.
 *
 * `ownUserId` is `undefined` while the capability probe is in flight.
 * That resolves to "not me", so a row can flip from `Teammate …` to
 * `You` once the probe lands — the safe direction, since the opposite
 * would briefly label a colleague's row as the caller's own.
 */
export function userLabel(userId: string, ownUserId: string | undefined): string {
  if (ownUserId && userId === ownUserId) return "You";
  return `Teammate ${userId.slice(0, 8)}…`;
}

// ---------------------------------------------------------------------------
// Scale + ticks
// ---------------------------------------------------------------------------

/**
 * Compute a "nice" max above `actualMax` that lines up with a small
 * set of round numbers. The chart axis sits at this value so the bars
 * never touch the top edge.
 */
export function niceMax(actualMax: number): number {
  if (actualMax <= 0) return 1;
  const magnitude = 10 ** Math.floor(Math.log10(actualMax));
  const rel = actualMax / magnitude;
  let stepped: number;
  if (rel <= 1) stepped = 1;
  else if (rel <= 2) stepped = 2;
  else if (rel <= 5) stepped = 5;
  else stepped = 10;
  return stepped * magnitude;
}

/**
 * Pick ~4 evenly-spaced tick values between 0 and `max`. Returns
 * inclusive of both endpoints.
 */
export function yTicks(max: number, count = 4): number[] {
  if (max <= 0) return [0];
  const step = max / count;
  return Array.from({ length: count + 1 }, (_, i) => Number((i * step).toFixed(2)));
}

// ---------------------------------------------------------------------------
// Aggregate-row helpers
// ---------------------------------------------------------------------------

import type { AggResponse } from "@/lib/api/telemetry-agg";

/**
 * Pivot an `AggResponse` into `{xLabels, series[]}` ready for a chart.
 *
 * - `xLabels` is the unique sorted list of buckets across all rows.
 * - `series` is one per unique `seriesKey(row.dimensions)` — its
 *   values are aligned to `xLabels` with zero-fill on missing
 *   buckets.
 *
 * `metricKeys` controls which metrics become series. When a single
 * metric is passed, the series labels come from `seriesKey`; when
 * multiple metrics are passed (e.g. `[hook_blocks, tool_errors]` on
 * the failures CAGG), the metric name is appended.
 */
export function pivotAggToChart<
  D extends Record<string, unknown>,
  M extends Record<string, number>,
>(
  resp: AggResponse<D, M> | undefined,
  metricKeys: (keyof M & string)[],
  seriesKey: (dims: D) => string,
  seriesLabel: (dims: D, metric?: string) => string = (d, m) =>
    m && metricKeys.length > 1 ? `${seriesKey(d)} (${m})` : seriesKey(d),
): ChartDatum {
  if (!resp || resp.rows.length === 0) {
    return { xLabels: [], series: [] };
  }

  // 1) Collect unique buckets and series keys.
  const bucketSet = new Set<string>();
  const seriesMap = new Map<
    string,
    { key: string; label: string; metric: keyof M & string; values: Map<string, number> }
  >();

  for (const row of resp.rows) {
    bucketSet.add(row.bucket);
    const dimKey = seriesKey(row.dimensions);
    for (const metric of metricKeys) {
      const compoundKey = metricKeys.length > 1 ? `${dimKey}::${metric}` : dimKey;
      let entry = seriesMap.get(compoundKey);
      if (!entry) {
        entry = {
          key: compoundKey,
          label: seriesLabel(row.dimensions, metric),
          metric,
          values: new Map(),
        };
        seriesMap.set(compoundKey, entry);
      }
      const v = (row.metrics as Record<string, number>)[metric] ?? 0;
      entry.values.set(row.bucket, (entry.values.get(row.bucket) ?? 0) + v);
    }
  }

  const xLabels = Array.from(bucketSet).sort();
  const series: ChartSeries[] = Array.from(seriesMap.values()).map((s) => ({
    key: s.key,
    label: s.label,
    values: xLabels.map((b) => s.values.get(b) ?? 0),
  }));

  // Sort series by total descending so the legend reads top to
  // bottom in importance order.
  series.sort((a, b) => {
    const ta = a.values.reduce((acc, v) => acc + v, 0);
    const tb = b.values.reduce((acc, v) => acc + v, 0);
    return tb - ta;
  });

  return { xLabels, series };
}

/**
 * Convenience: total a `series.values` quickly. Used for the legend
 * counters next to each series.
 */
export function seriesTotal(s: ChartSeries): number {
  // Non-finite values mark a missing point (a gap), not a zero.
  return s.values.reduce((acc, v) => (Number.isFinite(v) ? acc + v : acc), 0);
}

/**
 * Total across all series at a given x index — used to compute the
 * stack height in the stacked-bar chart.
 */
export function stackTotal(series: ChartSeries[], xIndex: number): number {
  return series.reduce((acc, s) => acc + (s.values[xIndex] ?? 0), 0);
}

/**
 * Show every Nth x label so labels never collide: at most 8, and no
 * closer than `minGap` px apart (a bucket label is ~45px at 11px type,
 * so a phone-width chart gets fewer labels than a desktop one).
 */
export function xLabelStride(count: number, innerWidth: number, minGap = 60): number {
  const fit = Math.max(1, Math.floor(innerWidth / minGap));
  return Math.max(1, Math.ceil(count / Math.min(8, fit)));
}

/** Point markers stop reading as markers past this many buckets. */
export const MAX_POINT_MARKERS = 120;
