"use client";

/**
 * Stacked bar chart, primary viz for "X over time, broken down by Y"
 * (the Tool/Skill investment and Failure mining presets).
 *
 * Implementation choices:
 *   - Custom SVG. We need concentric radii on the top stack segment,
 *     ghost overlay rendering, click-bar-to-filter behaviour, and
 *     dotted error markers, Recharts would force us into raw SVG
 *     for half of that anyway.
 *   - Width-responsive via a ResizeObserver on the host. Heights are
 *     fixed so vertical layout doesn't reflow on data changes.
 *   - Hover state is opacity-only on non-hovered series so the eye
 *     follows the focused colour without colour flashing.
 *   - Y-axis ticks use `tabular-nums` so the labels don't shift when
 *     the underlying numbers change.
 */

import { useMemo, useState } from "react";

import { ChartEmptyState } from "./chart-empty-state";
import {
  BAR_RADIUS,
  CHART_MARGIN,
  GRID_STROKE,
  LABEL_FILL,
  formatBucketLabel,
  formatMetricLabel,
  niceMax,
  seriesColor,
  seriesTotal,
  xLabelStride,
  stackTotal,
  yTicks,
  type ChartDatum,
  type ChartSeries,
} from "./chart-shared";
import { useResizeWidth } from "./use-resize-width";

export interface StackedBarChartProps {
  data: ChartDatum;
  bucket: "hour" | "day" | "week";
  height?: number;
  /** Hide per-series legend totals (meaningless for ratios and maxima). */
  hideTotals?: boolean;
  /**
   * Click handler, fires with `(xIndex, seriesKey)` for the segment.
   * Wired by the composer to filter the URL to that day + tool.
   */
  onBarClick?: (xIndex: number, seriesKey: string) => void;
  /** Click handler for a series in the legend (filter to that series). */
  onLegendClick?: (seriesKey: string) => void;
  /** Optional override for chart's stretching behaviour. */
  className?: string;
}

export function StackedBarChart({
  data,
  bucket,
  height = 280,
  hideTotals = false,
  onBarClick,
  onLegendClick,
  className,
}: StackedBarChartProps) {
  const { ref, width } = useResizeWidth();
  const [hoveredSeries, setHoveredSeries] = useState<string | null>(null);
  const [hoveredBar, setHoveredBar] = useState<{ x: number; s: string } | null>(null);

  const { xLabels, series } = data;
  const liveSeries = useMemo(() => series.filter((s) => !s.ghost), [series]);

  const max = useMemo(() => {
    let m = 0;
    for (let i = 0; i < xLabels.length; i++) {
      m = Math.max(m, stackTotal(liveSeries, i));
    }
    return niceMax(m);
  }, [xLabels, liveSeries]);

  if (xLabels.length === 0) {
    return <ChartEmptyState variant="empty" />;
  }

  const innerWidth = Math.max(0, width - CHART_MARGIN.left - CHART_MARGIN.right);
  const innerHeight = height - CHART_MARGIN.top - CHART_MARGIN.bottom;
  const bandWidth = xLabels.length > 0 ? innerWidth / xLabels.length : 0;
  // Bars take 72% of the band, centered, leaves enough air for
  // optical spacing even at narrow widths.
  const barWidth = Math.max(4, Math.min(40, bandWidth * 0.72));

  const ticks = yTicks(max);

  // Show at most ~8 x-labels even on 24h-by-hour windows; we still
  // render every bar.
  const xTickStride = xLabelStride(xLabels.length, innerWidth);

  return (
    <div className={className}>
      <div ref={ref} className="relative w-full">
        <svg
          width={width}
          height={height}
          role="img"
          aria-label="Stacked bar chart"
          // No transition: all, only opacity changes on hover.
          style={{ transitionProperty: "opacity" }}
        >
          {/* Y grid + ticks */}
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

          {/* Bars */}
          <g transform={`translate(${CHART_MARGIN.left},${CHART_MARGIN.top})`}>
            {xLabels.map((label, xi) => {
              const xCenter = bandWidth * (xi + 0.5);
              let cumulativeY = innerHeight;
              const stackTop = liveSeries.length - 1;
              return (
                <g key={label} transform={`translate(${xCenter - barWidth / 2},0)`}>
                  {liveSeries.map((s, si) => {
                    const v = s.values[xi] ?? 0;
                    if (v <= 0) return null;
                    const h = (v / max) * innerHeight;
                    const y = cumulativeY - h;
                    cumulativeY -= h;
                    const isTopSegment = si === stackTop;
                    const color = seriesColor(si, s.color);
                    const dim =
                      hoveredSeries !== null && hoveredSeries !== s.key
                        ? 0.35
                        : hoveredBar &&
                            (hoveredBar.x !== xi || hoveredBar.s !== s.key)
                          ? 0.6
                          : 1;
                    return (
                      <rect
                        key={s.key}
                        x={0}
                        y={y}
                        width={barWidth}
                        height={Math.max(1, h)}
                        fill={color}
                        opacity={dim}
                        // Only round the top of the stack, concentric
                        // radius matches the parent card's 8px inner
                        // corners.
                        rx={isTopSegment ? BAR_RADIUS : 0}
                        ry={isTopSegment ? BAR_RADIUS : 0}
                        style={{
                          // Cursor as click affordance, transition
                          // only on opacity (avoid transition: all).
                          cursor: onBarClick ? "pointer" : "default",
                          transitionProperty: "opacity",
                          transitionDuration: "120ms",
                          transitionTimingFunction:
                            "cubic-bezier(0.2, 0, 0, 1)",
                        }}
                        onMouseEnter={() => setHoveredBar({ x: xi, s: s.key })}
                        onMouseLeave={() => setHoveredBar(null)}
                        onClick={() => onBarClick?.(xi, s.key)}
                      >
                        <title>{`${s.label}, ${formatMetricLabel(v)}`}</title>
                      </rect>
                    );
                  })}
                </g>
              );
            })}
          </g>

          {/* X labels */}
          <g transform={`translate(${CHART_MARGIN.left},${height - CHART_MARGIN.bottom + 16})`}>
            {xLabels.map((label, xi) => {
              if (xi % xTickStride !== 0) return null;
              const xCenter = bandWidth * (xi + 0.5);
              return (
                <text
                  key={label}
                  x={xCenter}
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

      <Legend
        series={liveSeries}
        hovered={hoveredSeries}
        onHover={setHoveredSeries}
        onClick={onLegendClick}
        hideTotals={hideTotals}
      />
    </div>
  );
}

interface LegendProps {
  series: ChartSeries[];
  hovered: string | null;
  onHover: (key: string | null) => void;
  onClick?: (key: string) => void;
  hideTotals?: boolean;
}

function Legend({ series, hovered, onHover, onClick, hideTotals = false }: LegendProps) {
  if (series.length === 0) return null;
  return (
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
              onMouseEnter={() => onHover(s.key)}
              onMouseLeave={() => onHover(null)}
              onClick={() => onClick?.(s.key)}
              className={[
                "inline-flex items-center gap-2 rounded-md px-1.5 py-1",
                // 40x40 hit area via vertical padding + min-h utility
                //, keeps the legend dense visually but reachable on
                // touch.
                "min-h-9",
                onClick ? "cursor-pointer" : "cursor-default",
                "active:scale-[0.96]",
              ].join(" ")}
              style={{
                opacity: isActive ? 1 : 0.45,
                transitionProperty: "opacity, transform",
                transitionDuration: "150ms",
                transitionTimingFunction: "cubic-bezier(0.2, 0, 0, 1)",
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
  );
}
