"use client";

import { Badge } from "@/components/ui/badge";
import { ROW_ORDER, KIND_LABEL } from "./types";
import {
  EDGE_DEFAULT,
  EDGE_HIGHLIGHT_DOWNSTREAM,
  EDGE_HIGHLIGHT_UPSTREAM,
  KIND_FILL,
} from "./palette";

interface Props {
  usedFallback: boolean;
}

/**
 * Top-left overlay legend. Lists each row's color swatch and the three edge
 * states the user will encounter when interacting with the graph. We deliberately
 * keep this static (no live counts) so it doesn't fight with the bottom-right
 * stats card for cognitive load.
 */
export function GraphLegend({ usedFallback }: Props) {
  return (
    <div
      data-testid="graph-legend"
      className="absolute left-4 top-4 z-10 max-w-xs space-y-3 rounded-lg border bg-background/90 p-3 text-xs shadow-sm backdrop-blur"
    >
      <div className="flex items-center justify-between gap-2">
        <div className="font-semibold uppercase tracking-wide opacity-70">
          Entity types
        </div>
        {usedFallback && (
          <Badge variant="outline" className="text-[10px]">
            demo data
          </Badge>
        )}
      </div>
      <ul className="space-y-1.5">
        {ROW_ORDER.slice()
          .reverse()
          .map((kind) => (
            <li key={kind} className="flex items-center gap-2">
              <span
                className="inline-block h-3 w-5 rounded"
                style={{ backgroundColor: KIND_FILL[kind] }}
                aria-hidden
              />
              <span className="text-foreground/80">{KIND_LABEL[kind]}</span>
            </li>
          ))}
      </ul>
      <div className="space-y-1.5 border-t pt-2">
        <div className="font-semibold uppercase tracking-wide opacity-70">
          Edges
        </div>
        <LegendEdgeRow color={EDGE_DEFAULT} label="dependency" />
        <LegendEdgeRow color={EDGE_HIGHLIGHT_UPSTREAM} label="upstream (blast radius)" />
        <LegendEdgeRow color={EDGE_HIGHLIGHT_DOWNSTREAM} label="downstream (impact)" />
      </div>
    </div>
  );
}

function LegendEdgeRow({ color, label }: { color: string; label: string }) {
  return (
    <div className="flex items-center gap-2 text-foreground/80">
      <svg width="28" height="6" aria-hidden>
        <line x1="0" y1="3" x2="28" y2="3" stroke={color} strokeWidth="2.4" />
      </svg>
      <span>{label}</span>
    </div>
  );
}
