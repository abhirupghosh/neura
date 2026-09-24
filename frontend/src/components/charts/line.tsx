"use client";

/**
 * Line chart with optional "ghost" overlay, used by the Team
 * productivity preset for "sessions / day" and by the Per-engineer
 * coaching preset where the per-user line floats above a dashed
 * org-P50 baseline.
 *
 * Visual choices:
 *   - Series rendered as smooth polylines with a 2px stroke.
 *   - Dotted markers at every bucket (radius 2) for readability on
 *     short windows.
 *   - Ghost series rendered first with dashed stroke + reduced
 *     opacity so the live series visually wins.
 *   - Y-axis labels use tabular-nums to avoid layout shift when the
 *     metric range changes between fetches.
 */

import { useMemo, useState } from "react";

import { ChartEmptyState } from "./chart-empty-state";
import {
  CHART_MARGIN,
  GHOST_COLOR,
  GRID_STROKE,
  LABEL_FILL,
  formatBucketLabel,
  formatMetricLabel,
  niceMax,
  seriesColor,
  seriesTotal,
  xLabelStride,
  MAX_POINT_MARKERS,
  yTicks,
  type ChartDatum,
  type ChartSeries,
} from "./chart-shared";
import { useResizeWidth } from "./use-resize-width";

export interface LineChartProps {
  data: ChartDatum;
  bucket: "hour" | "day" | "week";
  height?: number;
  /** Hide per-series legend totals (meaningless for ratios and maxima). */
  hideTotals?: boolean;
  className?: string;
  /** Optional click handler for the legend. */
  onLegendClick?: (key: string) => void;
}

export function LineChart({
  data,
  bucket,
  height = 280,
  hideTotals = false,
  className,
  onLegendClick,
}: LineChartProps) {
  const { ref, width } = useResizeWidth();
  const [hovered, setHovered] = useState<string | null>(null);

  const { xLabels, series } = data;
  const { ghostSeries, liveSeries } = useMemo(() => {
    const split: { ghostSeries: ChartSeries[]; liveSeries: ChartSeries[] } = {
      ghostSeries: [],
      liveSeries: [],
    };
    for (const item of series) {
      if (item.ghost) split.ghostSeries.push(item);
      else split.liveSeries.push(item);
    }
    return split;
  }, [series]);

  const max = useMemo(() => {
    let m = 0;
    for (const s of series) {
      for (const v of s.values) if (Number.isFinite(v)) m = Math.max(m, v);
    }
    return niceMax(m);
  }, [series]);

  // No buckets at all → no data in this window.
  if (xLabels.length === 0) {
    return <ChartEmptyState variant="empty" />;
  }

  // Buckets exist but every series totals zero (e.g. a window with no
  // sessions recorded). Rendering an axis + dotted gridlines with no
  // visible series is misleading — show an explicit empty state instead.
  const hasData = series.some((s) => s.values.some((v) => v > 0));
  if (!hasData) {
    return <ChartEmptyState variant="empty" />;
  }

  const innerWidth = Math.max(0, width - CHART_MARGIN.left - CHART_MARGIN.right);
  const innerHeight = height - CHART_MARGIN.top - CHART_MARGIN.bottom;
  const step =
    xLabels.length > 1 ? innerWidth / (xLabels.length - 1) : innerWidth;

  const ticks = yTicks(max);
  const xTickStride = xLabelStride(xLabels.length, innerWidth);

  function pointPath(s: ChartSeries): string {
    // Missing (non-finite) points break the line instead of dropping to 0.
    let pen = false;
    const parts: string[] = [];
    s.values.forEach((v, i) => {
      if (!Number.isFinite(v)) {
        pen = false;
        return;
      }
      const x = step * i;
      const y = innerHeight - (v / max) * innerHeight;
      parts.push(`${pen ? "L" : "M"}${x.toFixed(1)},${y.toFixed(1)}`);
      pen = true;
    });
    return parts.join(" ");
  }

  return (
    <div className={className}>
      <div ref={ref} className="relative w-full">
        <svg width={width} height={height} role="img" aria-label="Line chart">
          <g transform={`translate(${CHART_MARGIN.left},${CHART_MARGIN.top})`}>
            {ticks.map((t) => {
              const y = innerHeight - (t / max) * innerHeight;
              return (
                <g key={t}>
                  <line
                    x1={0}
                    x2={innerWidth}
                    y1={y}
                    y2={y}
                    stroke={GRID_STROKE}
                    strokeDasharray={t === 0 ? "0" : "2 4"}
                  />
                  <text
                    x={-8}
                    y={y}
                    textAnchor="end"
                    dominantBaseline="middle"
                    fontSize={11}
                    fill={LABEL_FILL}
                    style={{ fontVariantNumeric: "tabular-nums" }}
                  >
                    {formatMetricLabel(t)}
                  </text>
                </g>
              );
            })}
          </g>

          {/* Ghost series first (behind live ones). */}
          <g transform={`translate(${CHART_MARGIN.left},${CHART_MARGIN.top})`}>
            {ghostSeries.map((s) => (
                <path
                  key={s.key}
                  d={pointPath(s)}
                  fill="none"
                  stroke={s.color ?? GHOST_COLOR}
                  strokeWidth={1.5}
                  strokeDasharray="4 4"
                  opacity={0.7}
                />
              ))}
          </g>

          {/* Live series on top. */}
          <g transform={`translate(${CHART_MARGIN.left},${CHART_MARGIN.top})`}>
            {liveSeries.map((s, si) => {
                const color = seriesColor(si, s.color);
                const dim = hovered !== null && hovered !== s.key ? 0.35 : 1;
                return (
                  <g
                    key={s.key}
                    opacity={dim}
                    style={{
                      transitionProperty: "opacity",
                      transitionDuration: "150ms",
                      transitionTimingFunction: "cubic-bezier(0.2, 0, 0, 1)",
                    }}
                  >
                    <path
                      d={pointPath(s)}
                      fill="none"
                      stroke={color}
                      strokeWidth={2}
                      strokeLinecap="round"
                      strokeLinejoin="round"
                    />
                    {s.values.map((v, i) => {
                      // Markers only while they read as markers; always for an
                      // isolated point, which would otherwise be invisible.
                      if (!Number.isFinite(v)) return null;
                      const isolated =
                        !Number.isFinite(s.values[i - 1] ?? NaN) &&
                        !Number.isFinite(s.values[i + 1] ?? NaN);
                      if (s.values.length > MAX_POINT_MARKERS && !isolated) return null;
                      const x = step * i;
                      const y = innerHeight - (v / max) * innerHeight;
                      return (
                        <circle
                          key={`${s.key}-${i}`}
                          cx={x}
                          cy={y}
                          r={2}
                          fill={color}
                        />
                      );
                    })}
                  </g>
                );
              })}
          </g>

          {/* X labels */}
          <g
            transform={`translate(${CHART_MARGIN.left},${height - CHART_MARGIN.bottom + 16})`}
          >
            {xLabels.map((label, xi) => {
              if (xi % xTickStride !== 0) return null;
              const x = step * xi;
              return (
                <text
                  key={label}
                  x={x}
                  y={0}
                  textAnchor="middle"
                  fontSize={11}
                  fill={LABEL_FILL}
                  style={{ fontVariantNumeric: "tabular-nums" }}
                >
                  {formatBucketLabel(label, bucket)}
                </text>
              );
            })}
          </g>
        </svg>
      </div>

      <ul
        className="mt-4 flex flex-wrap gap-x-4 gap-y-2 text-xs"
        aria-label="Chart legend"
      >
        {series.map((s, i) => {
          const color = seriesColor(i, s.color);
          const isActive = hovered === null || hovered === s.key;
          return (
            <li key={s.key}>
              <button
                type="button"
                onMouseEnter={() => setHovered(s.key)}
                onMouseLeave={() => setHovered(null)}
                onClick={() => onLegendClick?.(s.key)}
                className="inline-flex min-h-9 items-center gap-2 rounded-md px-1.5 py-1 active:scale-[0.96]"
                style={{
                  opacity: isActive ? 1 : 0.45,
                  transitionProperty: "opacity, transform",
                  transitionDuration: "150ms",
                  transitionTimingFunction: "cubic-bezier(0.2, 0, 0, 1)",
                  cursor: onLegendClick ? "pointer" : "default",
                }}
              >
                <span
                  aria-hidden
                  className="inline-block h-0.5 w-4 rounded-full"
                  style={{
                    backgroundColor: color,
                    backgroundImage: s.ghost
                      ? `repeating-linear-gradient(90deg, ${color} 0 4px, transparent 4px 8px)`
                      : undefined,
                  }}
                />
                <span className="text-foreground/80">
                  {s.label}
                  {s.ghost ? " (P50)" : ""}
                </span>
                <span
                  className="text-muted-foreground"
                  style={{ fontVariantNumeric: "tabular-nums" }}
                >
                  {hideTotals ? null : formatMetricLabel(seriesTotal(s))}
                </span>
              </button>
            </li>
          );
        })}
      </ul>
    </div>
  );
}
