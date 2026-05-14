"use client";

import type { GraphData, EntityKind } from "./types";
import { ROW_ORDER, KIND_LABEL } from "./types";
import { KIND_FILL } from "./palette";

interface Props {
  graph: GraphData;
}

/**
 * Bottom-right summary card. Calls out the per-row counts so the user
 * can see at-a-glance how full each rank is. Empty rows are still shown
 * (with a `0`) so the staged backfill story stays visible.
 */
export function GraphStats({ graph }: Props) {
  const counts: Record<EntityKind, number> = {
    component: 0,
    section: 0,
    screen: 0,
    page: 0,
    flow: 0,
  };
  for (const n of graph.nodes) counts[n.kind] += 1;
  const edgeCount = graph.edges.length;

  return (
    <div
      data-testid="graph-stats"
      className="absolute bottom-4 right-4 z-10 rounded-lg border bg-background/90 p-3 text-xs shadow-sm backdrop-blur"
    >
      <div className="mb-1.5 font-semibold uppercase tracking-wide opacity-70">
        Graph stats
      </div>
      <ul className="space-y-1">
        {ROW_ORDER.slice()
          .reverse()
          .map((kind) => (
            <li key={kind} className="flex items-center justify-between gap-4">
              <span className="flex items-center gap-1.5">
                <span
                  className="inline-block size-2 rounded-full"
                  style={{ backgroundColor: KIND_FILL[kind] }}
                  aria-hidden
                />
                {KIND_LABEL[kind]}
              </span>
              <span className="font-mono tabular-nums" data-stat-kind={kind}>
                {counts[kind]}
              </span>
            </li>
          ))}
        <li className="flex items-center justify-between gap-4 border-t pt-1.5 opacity-80">
          <span>Edges</span>
          <span className="font-mono tabular-nums" data-stat-kind="edges">
            {edgeCount}
          </span>
        </li>
      </ul>
    </div>
  );
}
