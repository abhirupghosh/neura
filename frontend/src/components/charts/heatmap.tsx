"use client";

/**
 * Heatmap — 24-hour-by-day-of-week grid used by the Failure mining
 * preset to surface error clustering (e.g. "every Mon 14:00 we get
 * shell_nonzero_exit spikes").
 *
 * Buckets `hour`-grain rows into a 7x24 grid keyed off the UTC
 * `bucket` timestamp. Cells are coloured along an `OKLCH` ramp from
 * the project's muted background to the failure red — the eye picks
 * the hot cells out immediately.
 *
 * Implementation notes:
 *   - SVG grid with concentric 2px corner radius on each cell so the
 *     grid reads as a continuous surface, not a pixel art block.
 *   - Day-of-week labels rendered as 1-letter abbreviations at the
 *     smallest 320px viewport; widening unlocks 3-letter labels.
 *   - Pure aggregation function — totals are summed over all metrics
 *     passed by the caller (`metricKeys`).
 */

import { useMemo, useState } from "react";

import type { AggResponse } from "@/lib/api/telemetry-agg";

import { ChartEmptyState } from "./chart-empty-state";
import { LABEL_FILL } from "./chart-shared";
import { useResizeWidth } from "./use-resize-width";

const DAYS_FULL = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"];
const DAYS_SHORT = ["S", "M", "T", "W", "T", "F", "S"];

export interface HeatmapProps<
  D extends Record<string, unknown>,
  M extends Record<string, number>,
> {
  data: AggResponse<D, M> | undefined;
  metricKeys: (keyof M & string)[];
  /**
   * Precomputed 7x24 grid (row 0 = Sunday, column = hour). When set it
   * replaces the bucket-derived grid, for callers whose API already
   * returns weekday x hour cells (e.g. the productivity breakdown).
   */
  grid?: number[][];
  /** OKLCH hue of the ramp. Defaults to the failure red (27). */
  hue?: number;
  /**
   * Neutral grey ramp (chroma 0). Use for activity density, where a brand
   * hue would read as a status color.
   */
  neutral?: boolean;
  /**
   * Optional title shown above the grid. Renders with
   * `text-wrap: balance` so even short titles don't orphan.
   */
  title?: string;
  className?: string;
}

export function Heatmap<
  D extends Record<string, unknown>,
  M extends Record<string, number>,
>({ data, metricKeys, grid: gridOverride, hue = 27, neutral = false, title, className }: HeatmapProps<D, M>) {
  const { ref, width } = useResizeWidth();
  const [hovered, setHovered] = useState<{ day: number; hour: number } | null>(null);

  const grid = useMemo(() => {
    if (gridOverride) {
      let max = 0;
      for (const row of gridOverride) for (const v of row) if (v > max) max = v;
      return { g: gridOverride, max };
    }
    // 7 days x 24 hours
    const g: number[][] = Array.from({ length: 7 }, () => new Array(24).fill(0));
    if (!data) return { g, max: 0 };
    for (const row of data.rows) {
      const d = new Date(row.bucket);
      if (Number.isNaN(d.getTime())) continue;
      const day = d.getUTCDay();
      const hour = d.getUTCHours();
      let v = 0;
      for (const k of metricKeys) {
        v += (row.metrics as Record<string, number>)[k] ?? 0;
      }
      g[day][hour] += v;
    }
    let max = 0;
    for (const row of g) for (const v of row) if (v > max) max = v;
    return { g, max };
  }, [data, metricKeys, gridOverride]);

  if (gridOverride ? grid.max === 0 : !data || data.rows.length === 0) {
    return <ChartEmptyState variant="empty" />;
  }

  const showShortLabels = width < 480;
  const dayLabels = showShortLabels ? DAYS_SHORT : DAYS_FULL;
  const labelGutter = showShortLabels ? 16 : 36;
  const innerWidth = Math.max(0, width - labelGutter);
  const cellWidth = innerWidth / 24;
  const cellHeight = 18;
  const height = cellHeight * 7 + 24; // bottom hour labels
  const cellGap = 1;

  function colorFor(v: number): string {
    if (v <= 0) return "var(--muted)";
    const t = grid.max === 0 ? 0 : Math.sqrt(v / grid.max); // sqrt softens the bottom
    // Lightness 0.96 -> 0.55. The default ramp adds chroma toward the
    // failure red (hue 27). A neutral ramp stays grey.
    const L = (0.96 - 0.41 * t).toFixed(3);
    if (neutral) return `oklch(${L} 0 0)`;
    const C = (0.02 + 0.19 * t).toFixed(3);
    return `oklch(${L} ${C} ${hue})`;
  }

  return (
    <div className={className}>
      {title ? (
        <h4
          className="mb-3 text-sm font-medium [text-wrap:balance]"
          style={{ WebkitFontSmoothing: "antialiased" }}
        >
          {title}
        </h4>
      ) : null}
      <div ref={ref} className="relative w-full">
        <svg width={width} height={height} role="img" aria-label="Heatmap">
          {/* Day labels (left gutter). */}
          <g>
            {dayLabels.map((d, i) => (
              <text
                key={`${d}-${i}`}
                x={labelGutter - 4}
                y={i * cellHeight + cellHeight / 2}
                textAnchor="end"
                dominantBaseline="middle"
                fontSize={11}
                fill={LABEL_FILL}
              >
                {d}
              </text>
            ))}
          </g>

          {/* Cells. */}
          <g transform={`translate(${labelGutter},0)`}>
            {grid.g.map((row, di) =>
              row.map((v, hi) => {
                const x = hi * cellWidth;
                const y = di * cellHeight;
                const isHovered =
                  hovered !== null && hovered.day === di && hovered.hour === hi;
                return (
                  <rect
                    key={`${di}-${hi}`}
                    x={x + cellGap / 2}
                    y={y + cellGap / 2}
                    width={Math.max(0, cellWidth - cellGap)}
                    height={cellHeight - cellGap}
                    rx={2}
                    ry={2}
                    fill={colorFor(v)}
                    opacity={isHovered ? 1 : 0.95}
                    style={{
                      transitionProperty: "opacity",
                      transitionDuration: "120ms",
                      transitionTimingFunction: "cubic-bezier(0.2, 0, 0, 1)",
                      cursor: "default",
                    }}
                    onMouseEnter={() => setHovered({ day: di, hour: hi })}
                    onMouseLeave={() => setHovered(null)}
                  >
                    <title>
                      {`${DAYS_FULL[di]} ${String(hi).padStart(2, "0")}:00 — ${v}`}
                    </title>
                  </rect>
                );
              }),
            )}
          </g>

          {/* Bottom hour labels — every 4 hours so we never overlap on
              the smallest viewport. */}
          <g transform={`translate(${labelGutter},${7 * cellHeight + 14})`}>
            {[0, 4, 8, 12, 16, 20].map((h) => (
              <text
                key={h}
                x={h * cellWidth}
                y={0}
                fontSize={10}
                fill={LABEL_FILL}
                style={{ fontVariantNumeric: "tabular-nums" }}
              >
                {`${String(h).padStart(2, "0")}h`}
              </text>
            ))}
          </g>
        </svg>
      </div>
    </div>
  );
}
