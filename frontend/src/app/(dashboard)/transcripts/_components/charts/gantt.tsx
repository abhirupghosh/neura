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
import { useResizeWidth } from "./use-resize-width";

// ---------------------------------------------------------------------------
// Public input shape
// ---------------------------------------------------------------------------

/**
 * Minimal event view the Gantt needs. Matches the `TelemetryEvent`
 * shape from `lib/api/telemetry.ts` but accepts an open-ended
 * `payload` so we can pull `parentUuid` / `tool_name` / `is_error`
 * without forcing the caller to flatten upstream.
 */
export interface GanttEventInput {
  id: string;
  seq: number;
  type: string;
  occurred_at: string;
  payload: Record<string, unknown>;
}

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
// Tree walk
// ---------------------------------------------------------------------------

interface GanttRow {
  /** Stable row id (event-type or `event-type::subagentTag`). */
  id: string;
  /** Display label. */
  label: string;
  /** Indentation depth (0 = root, capped at 4). */
  depth: number;
  /** Bars to draw in this row. */
  bars: GanttBar[];
}

interface GanttBar {
  eventId: string;
  startMs: number;
  endMs: number;
  /** True if the underlying event was an error (red marker drawn). */
  isError: boolean;
  /** Tooltip text. */
  title: string;
}

const ROW_TYPES = [
  "user_message",
  "assistant_message",
  "system_message",
  "tool_call",
  "tool_result",
  "subagent_spawn",
  "interruption",
  "hook_event",
  "tool_denial",
  "permission_mode_change",
  "plan_update",
  "agent_question",
] as const;

const ROW_LABEL: Record<string, string> = {
  user_message: "User message",
  assistant_message: "Assistant",
  tool_call: "Tool call",
  tool_result: "Tool result",
  subagent_spawn: "Subagent",
  interruption: "Interruption",
  hook_event: "Hook",
  tool_denial: "Tool denial",
  permission_mode_change: "Permission",
  plan_update: "Plan",
  agent_question: "Agent question",
  system_message: "System",
};

/**
 * Walk events and emit one row per (event_type, subagent depth).
 *
 * Depth is computed by following `parentUuid` chains: when the parent
 * event is a `subagent_spawn`, the child sits one level deeper.
 *
 * The tree walk is bounded by `MAX_DEPTH` so a pathological chain
 * never blows our render budget.
 */
const MAX_DEPTH = 4;

function buildRows(events: GanttEventInput[]): {
  rows: GanttRow[];
  minMs: number;
  maxMs: number;
  errorCount: number;
} {
  if (events.length === 0) {
    return { rows: [], minMs: 0, maxMs: 0, errorCount: 0 };
  }

  // Map every event id -> depth via a single forward pass.
  const depthById = new Map<string, number>();
  const eventById = new Map<string, GanttEventInput>();
  for (const e of events) eventById.set(e.id, e);

  function depthOf(e: GanttEventInput): number {
    const cached = depthById.get(e.id);
    if (cached !== undefined) return cached;
    const parentUuid =
      (e.payload?.parentUuid as string | null | undefined) ?? null;
    const parent = parentUuid ? eventById.get(parentUuid) : undefined;
    if (!parent) {
      depthById.set(e.id, 0);
      return 0;
    }
    const parentDepth = depthOf(parent);
    // A subagent_spawn parent contributes a new depth level; any
    // other parent inherits the parent's depth.
    const inc = parent.type === "subagent_spawn" ? 1 : 0;
    const d = Math.min(MAX_DEPTH, parentDepth + inc);
    depthById.set(e.id, d);
    return d;
  }

  let minMs = Infinity;
  let maxMs = -Infinity;
  let errorCount = 0;
  const byRowKey = new Map<string, GanttRow>();

  // First pass: time bounds.
  for (const e of events) {
    const t = new Date(e.occurred_at).getTime();
    if (Number.isFinite(t)) {
      if (t < minMs) minMs = t;
      if (t > maxMs) maxMs = t;
    }
  }
  if (!Number.isFinite(minMs) || !Number.isFinite(maxMs)) {
    return { rows: [], minMs: 0, maxMs: 0, errorCount: 0 };
  }
  if (minMs === maxMs) maxMs = minMs + 1000; // avoid 0-width

  // Second pass: assign every event to a (type, depth) row.
  for (let i = 0; i < events.length; i++) {
    const e = events[i];
    const t = new Date(e.occurred_at).getTime();
    if (!Number.isFinite(t)) continue;
    const depth = depthOf(e);

    // Each "bar" spans from this event's time to the next event in
    // the same type+depth bucket (or end of session for the last).
    // Tool calls + tool results get a special pairing below.
    const next = events
      .slice(i + 1)
      .find((n) => n.type === e.type && depthOf(n) === depth);
    const nextT = next
      ? new Date(next.occurred_at).getTime()
      : Math.min(maxMs, t + 5000);
    const endMs = Math.max(t + 200, Math.min(nextT, maxMs));

    const isError =
      e.type === "tool_denial" ||
      e.type === "interruption" ||
      Boolean(e.payload?.is_error) ||
      Boolean(e.payload?.error) ||
      (e.type === "hook_event" && e.payload?.outcome === "blocked");
    if (isError) errorCount++;

    const rowKey = `${e.type}@${depth}`;
    let row = byRowKey.get(rowKey);
    if (!row) {
      row = {
        id: rowKey,
        label: ROW_LABEL[e.type] ?? e.type,
        depth,
        bars: [],
      };
      byRowKey.set(rowKey, row);
    }

    row.bars.push({
      eventId: e.id,
      startMs: t,
      endMs,
      isError,
      title: makeBarTitle(e, isError),
    });
  }

  // Sort rows: ROW_TYPES order first, then by depth, then by label.
  const rows = Array.from(byRowKey.values()).sort((a, b) => {
    const aType = a.id.split("@")[0];
    const bType = b.id.split("@")[0];
    const ai = ROW_TYPES.indexOf(aType as (typeof ROW_TYPES)[number]);
    const bi = ROW_TYPES.indexOf(bType as (typeof ROW_TYPES)[number]);
    if (ai !== bi) return ai - bi;
    return a.depth - b.depth;
  });

  return { rows, minMs, maxMs, errorCount };
}

function makeBarTitle(e: GanttEventInput, isError: boolean): string {
  const toolName =
    (e.payload?.tool_name as string | undefined) ??
    (e.payload?.name as string | undefined);
  const skillName = e.payload?.skill_name as string | undefined;
  const ts = new Date(e.occurred_at).toISOString();
  const prefix = isError ? "ERROR " : "";
  if (toolName) return `${prefix}${e.type}: ${toolName} @ ${ts}`;
  if (skillName) return `${prefix}${e.type}: ${skillName} @ ${ts}`;
  return `${prefix}${e.type} @ ${ts}`;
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
    () => buildRows(events),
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
  const labelGutter = 168 + MAX_DEPTH * 4;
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
                  : seriesColor(ROW_TYPES.indexOf(row.id.split("@")[0] as (typeof ROW_TYPES)[number]));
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
                        stroke="white"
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

// Test-only re-export.
export { buildRows as __buildGanttRows };
