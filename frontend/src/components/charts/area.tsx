"use client";

/**
 * Area chart, same data shape as the line chart but with a filled
 * area underneath. Used for "token consumption over time" on the
 * Team productivity preset where the magnitude matters more than the
 * per-point variation.
 *
 * Built as a thin wrapper over the line geometry, the polyline is
 * extended with two extra points (bottom-left, bottom-right) to
 * close the path, and filled with a 25% alpha of the series color.
 */

import { useMemo, useState } from "react";

import { ChartEmptyState } from "./chart-empty-state";
import {
  CHART_MARGIN,
  GRID_STROKE,
  LABEL_FILL,
  formatBucketLabel,
  formatMetricLabel,
  niceMax,
  seriesColor,
  seriesTotal,
  xLabelStride,
  yTicks,
  type ChartDatum,
  type ChartSeries,
} from "./chart-shared";
import { useResizeWidth } from "./use-resize-width";

export interface AreaChartProps {
  data: ChartDatum;
  bucket: "hour" | "day" | "week";
  height?: number;
  /** Hide per-series legend totals (meaningless for ratios and maxima). */
  hideTotals?: boolean;
  className?: string;
}

export function AreaChart({
  data,
  bucket,
  height = 240,
  hideTotals = false,
  className,
}: AreaChartProps) {
  const { ref, width } = useResizeWidth();
  const [hovered, setHovered] = useState<string | null>(null);

  const { xLabels, series } = data;

  const max = useMemo(() => {
    let m = 0;
    for (const s of series) {
      for (const v of s.values) m = Math.max(m, v);
    }
    return niceMax(m);
  }, [series]);

  if (xLabels.length === 0) {
    return <ChartEmptyState variant="empty" />;
  }

  const innerWidth = Math.max(0, width - CHART_MARGIN.left - CHART_MARGIN.right);
  const innerHeight = height - CHART_MARGIN.top - CHART_MARGIN.bottom;
  const step =
    xLabels.length > 1 ? innerWidth / (xLabels.length - 1) : innerWidth;
  const ticks = yTicks(max);
  const xTickStride = xLabelStride(xLabels.length, innerWidth);

  function areaPath(s: ChartSeries): string {
    const points = s.values.map((v, i) => {
      const x = step * i;
      const y = innerHeight - (v / max) * innerHeight;
      return `${x.toFixed(1)},${y.toFixed(1)}`;
    });
    if (points.length === 0) return "";
    const lastX = step * (s.values.length - 1);
    return `M ${points.join(" L ")} L ${lastX},${innerHeight} L 0,${innerHeight} Z`;
  }

  function linePath(s: ChartSeries): string {
    return s.values
      .map((v, i) => {
        const x = step * i;
        const y = innerHeight - (v / max) * innerHeight;
        return `${i === 0 ? "M" : "L"}${x.toFixed(1)},${y.toFixed(1)}`;
      })
      .join(" ");
  }

  return (
    <div className={className}>
      <div ref={ref} className="relative w-full">
        <svg width={width} height={height} role="img" aria-label="Area chart">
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

          <g transform={`translate(${CHART_MARGIN.left},${CHART_MARGIN.top})`}>
            {series.map((s, si) => {
              const color = seriesColor(si, s.color);
              const dim = hovered !== null && hovered !== s.key ? 0.25 : 1;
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
                  <path d={areaPath(s)} fill={color} fillOpacity={0.18} />
                  <path
                    d={linePath(s)}
                    fill="none"
                    stroke={color}
                    strokeWidth={2}
                    strokeLinecap="round"
                    strokeLinejoin="round"
                  />
                </g>
              );
            })}
          </g>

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
                className="inline-flex min-h-9 items-center gap-2 rounded-md px-1.5 py-1"
                style={{
                  opacity: isActive ? 1 : 0.45,
                  transitionProperty: "opacity",
                  transitionDuration: "150ms",
                  transitionTimingFunction: "cubic-bezier(0.2, 0, 0, 1)",
                  cursor: "default",
                }}
              >
                <span
                  aria-hidden
                  className="inline-block size-2.5 rounded-[2px]"
                  style={{ backgroundColor: color }}
                />
                <span className="text-foreground/80">{s.label}</span>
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
