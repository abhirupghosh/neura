"use client";

import { useCallback, useMemo, useState } from "react";
import { GraphCanvas } from "./GraphCanvas";
import { GraphFilters } from "./GraphFilters";
import { GraphLegend } from "./GraphLegend";
import { GraphStats } from "./GraphStats";
import { GraphNodePanel } from "./GraphNodePanel";
import { useGraphData } from "./data";
import {
  buildGraph,
  downstreamFrom,
  neighborsOf,
  upstreamFrom,
} from "./edges";
import {
  ROW_ORDER,
  STATUS_VALUES,
  type DesignStatus,
  type EntityKind,
  type GraphData,
} from "./types";

/**
 * Top-level Lens 5 component. Owns:
 *   - Filter state (visible kinds, visible statuses, search)
 *   - Selection / hover state
 *   - Memoized graph derivation + blast-radius computation
 *
 * All sub-components receive narrow props; they're presentational. This keeps
 * the lens tree easy to reason about and easy to e2e-test.
 */
export function GraphLens() {
  const { data, error, isLoading } = useGraphData();

  const [visibleKinds, setVisibleKinds] = useState<Set<EntityKind>>(
    () => new Set(ROW_ORDER)
  );
  const [visibleStatuses, setVisibleStatuses] = useState<Set<DesignStatus>>(
    () => new Set(STATUS_VALUES)
  );
  const [searchQuery, setSearchQuery] = useState("");
  const [hoveredId, setHoveredId] = useState<string | null>(null);
  const [selectedId, setSelectedId] = useState<string | null>(null);

  const toggleKind = useCallback((kind: EntityKind) => {
    setVisibleKinds((prev) => {
      const next = new Set(prev);
      if (next.has(kind)) {
        next.delete(kind);
      } else {
        next.add(kind);
      }
      return next;
    });
  }, []);

  const toggleStatus = useCallback((status: DesignStatus) => {
    setVisibleStatuses((prev) => {
      const next = new Set(prev);
      if (next.has(status)) {
        next.delete(status);
      } else {
        next.add(status);
      }
      return next;
    });
  }, []);

  // Derive the full graph (positions + edges). Status filtering is folded in
  // here so non-matching nodes are removed entirely (and edges between them
  // dropped from the rendered list).
  const graph: GraphData | null = useMemo(() => {
    if (!data) return null;
    const passes = (s: DesignStatus) => visibleStatuses.has(s);
    return buildGraph({
      components: data.components.filter((c) => passes(c.status)),
      sections: data.sections.filter((s) => passes(s.status)),
      sectionsFull: data.sectionsFull.filter((s) => passes(s.status)),
      screens: data.screens.filter((s) => passes(s.status)),
      pages: data.pages.filter((p) => passes(p.status)),
      flows: data.flows.filter((f) => passes(f.status)),
    });
  }, [data, visibleStatuses]);

  // Compute highlight sets only when a node is hovered or selected. This
  // avoids walking the edge list on every render.
  const upstream = useMemo(
    () => (graph && selectedId ? upstreamFrom(graph, selectedId) : null),
    [graph, selectedId]
  );
  const downstream = useMemo(
    () => (graph && selectedId ? downstreamFrom(graph, selectedId) : null),
    [graph, selectedId]
  );
  const hoverNeighbors = useMemo(() => {
    if (!graph || !hoveredId || hoveredId === selectedId) return null;
    return neighborsOf(graph, hoveredId);
  }, [graph, hoveredId, selectedId]);

  if (error && !data) {
    return (
      <div className="flex h-full items-center justify-center p-8 text-sm text-destructive">
        Failed to load design-system graph data.
      </div>
    );
  }

  if (!graph) {
    return (
      <div
        className="flex h-full items-center justify-center text-sm opacity-70"
        data-testid="graph-loading"
      >
        Loading graph…
      </div>
    );
  }

  return (
    <div className="relative h-full w-full" data-testid="graph-lens">
      <GraphCanvas
        graph={graph}
        hoveredId={hoveredId}
        selectedId={selectedId}
        onHover={setHoveredId}
        onSelect={setSelectedId}
        visibleKinds={visibleKinds}
        searchQuery={searchQuery}
        upstream={upstream}
        downstream={downstream}
        hoverNeighbors={hoverNeighbors}
      />
      <GraphLegend usedFallback={data?.usedFallback ?? false} />
      <GraphFilters
        visibleKinds={visibleKinds}
        onToggleKind={toggleKind}
        visibleStatuses={visibleStatuses}
        onToggleStatus={toggleStatus}
        searchQuery={searchQuery}
        onSearchChange={setSearchQuery}
      />
      <GraphStats graph={graph} />
      <GraphNodePanel
        graph={graph}
        nodeId={selectedId}
        onClose={() => setSelectedId(null)}
        upstreamCount={upstream?.nodes.size ?? 0}
        downstreamCount={downstream?.nodes.size ?? 0}
      />
      {isLoading && data && (
        <div
          className="pointer-events-none absolute right-4 top-1/2 -translate-y-1/2 rounded-full border bg-background/80 px-2 py-1 text-[11px] shadow-sm"
          aria-hidden
        >
          refreshing…
        </div>
      )}
    </div>
  );
}
