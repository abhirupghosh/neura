"use client";

/**
 * Custom SVG Gantt for the session-detail page (NEURA-652 commit G).
 *
 * The session timeline is a tree: top-level events (one row per event
 * type) plus nested rows whenever a subagent fans out into a child
 * session. We render that as a horizontal timeline where:
 *
 *   - Rows = event types, in chronological order of first appearance.
 *   - Nested subagent fan-outs are indented (one indent unit per
 *     depth level — capped at 4 to stay readable on narrow viewports).
 *   - Bars span the duration the event lived for. Tool-result pairs
 *     are colour-matched so a long shell call reads as a contiguous
 *     bar from the call to its result.
 *   - Errors are marked with a small filled red circle at the right
 *     edge of the offending bar. Hovering the circle shows the error
 *     text in a `<title>` tooltip.
 *
 * Inputs: the consumer fetches `useTelemetryEvents(sessionId)` for the
 * raw events (which carry `payload.parentUuid`, type, timing) and
 * passes the slice in. We deliberately decoupled the chart from the
 * SWR hook so a fixture-driven test/storybook can drive it.
 */

import { useMemo, useState } from "react";

import { cn } from "@/lib/utils";

import { ChartEmptyState } from "./chart-empty-state";
import { ERROR_COLOR, GRID_STROKE, LABEL_FILL, seriesColor } from "./chart-shared";
import {
  GANTT_MAX_DEPTH,
  buildGanttRows,
  getGanttRowTypeIndex,
  type GanttEventInput,
} from "./gantt-rows";
import { useResizeWidth } from "./use-resize-width";

// ---------------------------------------------------------------------------
// Public input shape
// ---------------------------------------------------------------------------

export type { GanttEventInput } from "./gantt-rows";

export interface GanttChartProps {
  /** Chronological event slice; `seq` is the canonical order. */
  events: GanttEventInput[];
  /** Pixel height per row. */
  rowHeight?: number;
  /** Optional click handler — fires the offending event id. */
  onErrorClick?: (eventId: string) => void;
  className?: string;
}

// ---------------------------------------------------------------------------
// Render
// ---------------------------------------------------------------------------

export function GanttChart({
  events,
  rowHeight = 22,
  onErrorClick,
  className,
}: GanttChartProps) {
  const { ref, width } = useResizeWidth();
  const [hovered, setHovered] = useState<string | null>(null);

  const { rows, minMs, maxMs, errorCount } = useMemo(
    () => buildGanttRows(events),
    [events],
  );

  if (rows.length === 0) {
    return (
      <ChartEmptyState
        variant="empty"
        message="This session has no events to time-line yet."
      />
    );
  }

  // Per-depth indent unit. The Tailwind text classes default to 14px
  // base so 12px feels right at depth 1.
  const indentUnit = 12;
  const labelGutter = 168 + GANTT_MAX_DEPTH * 4;
  const innerWidth = Math.max(0, width - labelGutter);
  const spanMs = maxMs - minMs || 1;
  const height = rows.length * rowHeight + 32;

  return (
    <div className={cn("w-full", className)}>
      <div ref={ref} className="relative w-full">
        <svg width={width} height={height} role="img" aria-label="Session timeline">
          {/* Background row stripes for readability. */}
          {rows.map((row, ri) => (
            <rect
              key={`bg-${row.id}`}
              x={0}
              y={ri * rowHeight}
              width={width}
              height={rowHeight}
              fill={ri % 2 === 0 ? "transparent" : "color-mix(in oklch, var(--muted) 50%, transparent)"}
            />
          ))}

          {/* Row labels. */}
          {rows.map((row, ri) => (
            <g key={`lbl-${row.id}`}>
              <text
                x={labelGutter - 8 - row.depth * indentUnit}
                y={ri * rowHeight + rowHeight / 2}
                textAnchor="end"
                dominantBaseline="middle"
                fontSize={11}
                fill={LABEL_FILL}
                style={{ WebkitFontSmoothing: "antialiased" }}
              >
                {row.depth > 0 ? `↳ ${row.label}` : row.label}
              </text>
            </g>
          ))}

          {/* Vertical separator between labels and bars. */}
          <line
            x1={labelGutter}
            x2={labelGutter}
            y1={0}
            y2={rows.length * rowHeight}
            stroke={GRID_STROKE}
          />

          {/* Bars + error markers. */}
          <g transform={`translate(${labelGutter},0)`}>
            {rows.map((row, ri) =>
              row.bars.map((bar, bi) => {
                const x = ((bar.startMs - minMs) / spanMs) * innerWidth;
                const w = Math.max(
                  2,
                  ((bar.endMs - bar.startMs) / spanMs) * innerWidth,
                );
                const y = ri * rowHeight + 4;
                const h = rowHeight - 8;
                const baseColor = bar.isError
                  ? ERROR_COLOR
                  : seriesColor(getGanttRowTypeIndex(row.id));
                const isHovered = hovered === bar.eventId;
                return (
                  <g
                    key={`bar-${row.id}-${bi}`}
                    onMouseEnter={() => setHovered(bar.eventId)}
                    onMouseLeave={() => setHovered(null)}
                    onClick={() => bar.isError && onErrorClick?.(bar.eventId)}
                    style={{
                      cursor: bar.isError && onErrorClick ? "pointer" : "default",
                    }}
                  >
                    <rect
                      x={x}
                      y={y}
                      width={w}
                      height={h}
                      rx={2}
                      ry={2}
                      fill={baseColor}
                      opacity={isHovered ? 1 : 0.85}
                      style={{
                        transitionProperty: "opacity",
                        transitionDuration: "120ms",
                        transitionTimingFunction: "cubic-bezier(0.2, 0, 0, 1)",
                      }}
                    >
                      <title>{bar.title}</title>
                    </rect>
                    {bar.isError ? (
                      <circle
                        cx={x + w}
                        cy={y + h / 2}
                        r={3.5}
                        fill={ERROR_COLOR}
                        stroke="var(--background)"
                        strokeWidth={1}
                      >
                        <title>{bar.title}</title>
                      </circle>
                    ) : null}
                  </g>
                );
              }),
            )}
          </g>

          {/* Time axis (start / end labels). */}
          <g transform={`translate(0,${rows.length * rowHeight + 20})`}>
            <text
              x={labelGutter}
              y={0}
              fontSize={10}
              fill={LABEL_FILL}
              style={{ fontVariantNumeric: "tabular-nums" }}
            >
              {new Date(minMs).toLocaleTimeString()}
            </text>
            <text
              x={width}
              y={0}
              textAnchor="end"
              fontSize={10}
              fill={LABEL_FILL}
              style={{ fontVariantNumeric: "tabular-nums" }}
            >
              {new Date(maxMs).toLocaleTimeString()}
            </text>
          </g>
        </svg>
      </div>

      <p
        className="mt-2 text-xs text-muted-foreground [text-wrap:pretty]"
        style={{ fontVariantNumeric: "tabular-nums" }}
      >
        {rows.length} rows · {events.length} events
        {errorCount > 0 ? ` · ${errorCount} errors` : ""}
      </p>
    </div>
  );
}
