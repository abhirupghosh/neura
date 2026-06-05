"use client";

import {
  useCallback,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
} from "react";
import type { GraphData, GraphNode } from "./types";
import { ROW_ORDER, KIND_LABEL } from "./types";
import {
  EDGE_DEFAULT,
  EDGE_DIMMED,
  EDGE_HIGHLIGHT_DOWNSTREAM,
  EDGE_HIGHLIGHT_NEIGHBOR,
  EDGE_HIGHLIGHT_UPSTREAM,
  KIND_FILL,
  KIND_STROKE,
  STATUS_COLOR,
  categoryColor,
} from "./palette";

interface HighlightSets {
  nodes: Set<string>;
  edges: Set<string>;
}

interface Props {
  graph: GraphData;
  hoveredId: string | null;
  selectedId: string | null;
  onHover: (id: string | null) => void;
  onSelect: (id: string | null) => void;
  visibleKinds: Set<string>;
  searchQuery: string;
  upstream: HighlightSets | null;
  downstream: HighlightSets | null;
  hoverNeighbors: HighlightSets | null;
}

interface ViewBox {
  x: number;
  y: number;
  width: number;
  height: number;
}

function bezierPath(
  x1: number,
  y1: number,
  x2: number,
  y2: number
): string {
  // Cubic bezier between two ranks. The control points shift the curve so
  // long edges through the middle of the chart don't run as straight lines
  // (easier to read tightly clustered components row).
  const dy = y2 - y1;
  const cy1 = y1 + dy * 0.55;
  const cy2 = y2 - dy * 0.55;
  return `M ${x1} ${y1} C ${x1} ${cy1}, ${x2} ${cy2}, ${x2} ${y2}`;
}

const NODE_HEIGHT_COMPONENT = 36;
const NODE_WIDTH_COMPONENT = 84;
const NODE_HEIGHT_SECTION = 52;
const NODE_WIDTH_SECTION = 132;

function nodeBox(n: GraphNode) {
  if (n.kind === "component") {
    return {
      w: NODE_WIDTH_COMPONENT,
      h: NODE_HEIGHT_COMPONENT,
      r: 8,
    };
  }
  return {
    w: NODE_WIDTH_SECTION,
    h: NODE_HEIGHT_SECTION,
    r: 10,
  };
}

interface MatchResult {
  matches: boolean;
  hidden: boolean;
}

function matchNode(
  n: GraphNode,
  visibleKinds: Set<string>,
  searchQuery: string
): MatchResult {
  if (!visibleKinds.has(n.kind)) return { matches: false, hidden: true };
  if (!searchQuery) return { matches: false, hidden: false };
  const q = searchQuery.toLowerCase().trim();
  return {
    matches:
      n.slug.toLowerCase().includes(q) ||
      n.label.toLowerCase().includes(q) ||
      (n.category ?? "").toLowerCase().includes(q),
    hidden: false,
  };
}

export function GraphCanvas({
  graph,
  hoveredId,
  selectedId,
  onHover,
  onSelect,
  visibleKinds,
  searchQuery,
  upstream,
  downstream,
  hoverNeighbors,
}: Props) {
  const containerRef = useRef<HTMLDivElement | null>(null);
  const [viewport, setViewport] = useState<{ w: number; h: number }>({
    w: 1200,
    h: 800,
  });

  /**
   * Compute an initial viewBox that frames every node with a 5% margin and
   * matches the viewport aspect ratio. Without this, the SVG's
   * `preserveAspectRatio=meet` leaves enormous empty bands at the top/bottom
   * because the content is ~6× wider than tall.
   */
  const computeFit = useCallback(
    (vw: number, vh: number): ViewBox => {
      const pad = 0.04;
      const gw = graph.contentWidth;
      const gh = graph.contentHeight;
      if (vw <= 0 || vh <= 0) {
        return { x: 0, y: 0, width: gw, height: gh };
      }
      const aspectViewport = vw / vh;
      const aspectGraph = gw / gh;
      let width: number;
      let height: number;
      // NEURA-533 item 7: with 56 components in the bottom row the graph
      // is ~2.8× wider than tall. The old "fit everything into the
      // viewport" path scaled nodes down to ~14×6 pixels (the dashes
      // visible in the live audit). When the graph is meaningfully
      // wider than the viewport (aspect > 1.4× viewport's), we now
      // fit-to-HEIGHT instead — nodes render at their natural size
      // and the user pans horizontally. When the graph is taller than
      // the viewport, the old "fit width" path still applies.
      if (aspectGraph > aspectViewport * 1.4) {
        height = gh * (1 + pad * 2);
        width = height * aspectViewport;
      } else if (aspectGraph > aspectViewport) {
        // Mildly wider — keep the old behaviour so we don't introduce
        // unnecessary pan for already-readable graphs.
        width = gw * (1 + pad * 2);
        height = width / aspectViewport;
      } else {
        height = gh * (1 + pad * 2);
        width = height * aspectViewport;
      }
      return {
        x: gw / 2 - width / 2,
        y: gh / 2 - height / 2,
        width,
        height,
      };
    },
    [graph.contentWidth, graph.contentHeight]
  );

  // Pan/zoom state plus the graph dimensions the viewBox was last sized for.
  // Storing both in a single state object lets us detect dimension changes
  // during render (per React 19's "store information from previous renders"
  // guidance) without an effect or a ref, and without losing the user's
  // current pan/zoom on unrelated re-renders.
  const [zoomState, setZoomState] = useState<{
    viewBox: ViewBox;
    fittedFor: { w: number; h: number; vw: number; vh: number };
  }>(() => ({
    viewBox: {
      x: 0,
      y: 0,
      width: graph.contentWidth,
      height: graph.contentHeight,
    },
    fittedFor: { w: graph.contentWidth, h: graph.contentHeight, vw: 0, vh: 0 },
  }));
  const viewBox = zoomState.viewBox;
  if (
    zoomState.fittedFor.w !== graph.contentWidth ||
    zoomState.fittedFor.h !== graph.contentHeight ||
    (zoomState.fittedFor.vw === 0 && viewport.w > 0)
  ) {
    setZoomState({
      viewBox: computeFit(viewport.w, viewport.h),
      fittedFor: {
        w: graph.contentWidth,
        h: graph.contentHeight,
        vw: viewport.w,
        vh: viewport.h,
      },
    });
  }
  const setViewBox = useCallback(
    (updater: ViewBox | ((prev: ViewBox) => ViewBox)) => {
      setZoomState((prev) => ({
        ...prev,
        viewBox:
          typeof updater === "function"
            ? (updater as (p: ViewBox) => ViewBox)(prev.viewBox)
            : updater,
      }));
    },
    []
  );

  useLayoutEffect(() => {
    if (!containerRef.current) return;
    const el = containerRef.current;
    const observer = new ResizeObserver(() => {
      const rect = el.getBoundingClientRect();
      setViewport({ w: rect.width, h: rect.height });
    });
    observer.observe(el);
    const rect = el.getBoundingClientRect();
    setViewport({ w: rect.width, h: rect.height });
    return () => observer.disconnect();
  }, []);

  const zoomToFit = useCallback(() => {
    setViewBox(computeFit(viewport.w, viewport.h));
  }, [computeFit, viewport.w, viewport.h, setViewBox]);

  const zoomBy = useCallback(
    (factor: number, focusClientX?: number, focusClientY?: number) => {
      setViewBox((prev) => {
        const newWidth = Math.min(
          Math.max(prev.width / factor, 200),
          graph.contentWidth * 3
        );
        const newHeight = Math.min(
          Math.max(prev.height / factor, 150),
          graph.contentHeight * 3
        );
        if (!containerRef.current || focusClientX == null || focusClientY == null) {
          const cx = prev.x + prev.width / 2;
          const cy = prev.y + prev.height / 2;
          return {
            x: cx - newWidth / 2,
            y: cy - newHeight / 2,
            width: newWidth,
            height: newHeight,
          };
        }
        const rect = containerRef.current.getBoundingClientRect();
        const px = (focusClientX - rect.left) / rect.width;
        const py = (focusClientY - rect.top) / rect.height;
        const focusX = prev.x + prev.width * px;
        const focusY = prev.y + prev.height * py;
        return {
          x: focusX - newWidth * px,
          y: focusY - newHeight * py,
          width: newWidth,
          height: newHeight,
        };
      });
    },
    [graph.contentWidth, graph.contentHeight, setViewBox]
  );

  // Wheel = zoom; click-drag = pan.
  const onWheel = useCallback(
    (e: React.WheelEvent<SVGSVGElement>) => {
      e.preventDefault();
      const factor = e.deltaY < 0 ? 1.15 : 1 / 1.15;
      zoomBy(factor, e.clientX, e.clientY);
    },
    [zoomBy]
  );

  const dragRef = useRef<{ x: number; y: number; vb: ViewBox } | null>(null);
  const onMouseDown = (e: React.MouseEvent<SVGSVGElement>) => {
    // Only initiate pan when the user starts the drag on empty canvas, not
    // on a node — otherwise click-to-select stops working.
    if ((e.target as SVGElement).closest("[data-node-id]")) return;
    dragRef.current = { x: e.clientX, y: e.clientY, vb: viewBox };
  };
  const onMouseMove = (e: React.MouseEvent<SVGSVGElement>) => {
    if (!dragRef.current || !containerRef.current) return;
    const rect = containerRef.current.getBoundingClientRect();
    const scale = rect.width / dragRef.current.vb.width;
    const dx = (e.clientX - dragRef.current.x) / scale;
    const dy = (e.clientY - dragRef.current.y) / scale;
    setViewBox({
      x: dragRef.current.vb.x - dx,
      y: dragRef.current.vb.y - dy,
      width: dragRef.current.vb.width,
      height: dragRef.current.vb.height,
    });
  };
  const onMouseUp = () => {
    dragRef.current = null;
  };

  const hasActiveFocus = useMemo(
    () => Boolean(hoveredId || selectedId || searchQuery.trim()),
    [hoveredId, selectedId, searchQuery]
  );

  // Pre-compute the lookup so we don't do a linear scan per edge render.
  const nodesById = useMemo(() => {
    const m = new Map<string, GraphNode>();
    for (const n of graph.nodes) m.set(n.id, n);
    return m;
  }, [graph.nodes]);

  return (
    <div
      ref={containerRef}
      className="relative h-full w-full overflow-hidden bg-background"
      data-graph-canvas
    >
      <svg
        role="img"
        aria-label="Design system dependency graph"
        viewBox={`${viewBox.x} ${viewBox.y} ${viewBox.width} ${viewBox.height}`}
        width={viewport.w}
        height={viewport.h}
        onWheel={onWheel}
        onMouseDown={onMouseDown}
        onMouseMove={onMouseMove}
        onMouseUp={onMouseUp}
        onMouseLeave={onMouseUp}
        className="cursor-grab active:cursor-grabbing"
      >
        <GraphRowBackgrounds
          graph={graph}
          visibleKinds={visibleKinds}
        />

        <GraphEdgesLayer
          graph={graph}
          nodesById={nodesById}
          visibleKinds={visibleKinds}
          upstream={upstream}
          downstream={downstream}
          hoverNeighbors={hoverNeighbors}
          hasActiveFocus={hasActiveFocus}
        />

        <GraphNodesLayer
          graph={graph}
          visibleKinds={visibleKinds}
          searchQuery={searchQuery}
          hoveredId={hoveredId}
          selectedId={selectedId}
          upstream={upstream}
          downstream={downstream}
          hoverNeighbors={hoverNeighbors}
          hasActiveFocus={hasActiveFocus}
          onHover={onHover}
          onSelect={onSelect}
        />
      </svg>

      {/* Tooltip portal — driven externally for accessibility. We render
          inline so it follows the SVG transform and stays cheap. */}
      <NodeTooltip
        graph={graph}
        nodeId={hoveredId}
        viewBox={viewBox}
        viewport={viewport}
      />

      <ZoomControls zoomBy={zoomBy} zoomToFit={zoomToFit} />
    </div>
  );
}

function NodeTooltip({
  graph,
  nodeId,
  viewBox,
  viewport,
}: {
  graph: GraphData;
  nodeId: string | null;
  viewBox: ViewBox;
  viewport: { w: number; h: number };
}) {
  if (!nodeId) return null;
  const node = graph.nodes.find((n) => n.id === nodeId);
  if (!node) return null;
  // Convert SVG coords to screen coords using the active viewBox.
  const scaleX = viewport.w / viewBox.width;
  const scaleY = viewport.h / viewBox.height;
  const screenX = (node.x - viewBox.x) * scaleX;
  const screenY = (node.y - viewBox.y) * scaleY;
  const offsetY = node.kind === "component" ? 28 : 38;
  return (
    <div
      role="tooltip"
      data-testid={`graph-tooltip-${node.slug}`}
      className="pointer-events-none absolute z-20 -translate-x-1/2 rounded-md border bg-popover px-2.5 py-1.5 text-xs shadow-lg"
      style={{
        left: screenX,
        top: screenY - offsetY,
      }}
    >
      <div className="font-semibold">{node.label}</div>
      <div className="text-[10px] uppercase tracking-wide opacity-70">
        {node.kind} · {node.slug}
      </div>
      {node.category && (
        <div className="text-[10px] opacity-70">category: {node.category}</div>
      )}
      <div className="text-[10px] opacity-70">status: {node.status}</div>
    </div>
  );
}

// ---------------------------------------------------------------------------
// ZoomControls
// ---------------------------------------------------------------------------

function ZoomControls({
  zoomBy,
  zoomToFit,
}: {
  zoomBy: (factor: number, focusClientX?: number, focusClientY?: number) => void;
  zoomToFit: () => void;
}) {
  return (
    /* Zoom controls (bottom-left). Decoupled here so they live inside the
       canvas component and don't rely on a parent passing handlers. */
    <div
      className="absolute bottom-4 left-4 flex flex-col gap-1 rounded-lg border bg-background/90 p-1 shadow-sm backdrop-blur"
      data-testid="graph-zoom-controls"
    >
      <button
        type="button"
        aria-label="Zoom in"
        onClick={() => zoomBy(1.2)}
        className="rounded-md px-2 py-1 text-sm font-semibold hover:bg-accent"
      >
        +
      </button>
      <button
        type="button"
        aria-label="Zoom out"
        onClick={() => zoomBy(1 / 1.2)}
        className="rounded-md px-2 py-1 text-sm font-semibold hover:bg-accent"
      >
        −
      </button>
      <button
        type="button"
        aria-label="Zoom to fit"
        onClick={zoomToFit}
        className="rounded-md px-2 py-1 text-xs font-medium hover:bg-accent"
      >
        fit
      </button>
    </div>
  );
}

// ---------------------------------------------------------------------------
// GraphRowBackgrounds — row label + empty-state bands
// ---------------------------------------------------------------------------

function GraphRowBackgrounds({
  graph,
  visibleKinds,
}: {
  graph: GraphData;
  visibleKinds: Set<string>;
}) {
  return (
    <>
      {ROW_ORDER.map((kind) => {
        const y = graph.rowYByKind[kind];
        const isEmptyRow =
          !graph.nodes.some(
            (n) => n.kind === kind && visibleKinds.has(n.kind)
          ) && !visibleKinds.has(kind)
            ? false
            : graph.nodes.filter((n) => n.kind === kind).length === 0;
        return (
          <g key={`row-${kind}`} data-row={kind}>
            <rect
              x={0}
              y={y - graph.rowHeight / 2 + 10}
              width={graph.contentWidth}
              height={graph.rowHeight - 20}
              fill={isEmptyRow ? "var(--muted)" : "transparent"}
              fillOpacity={isEmptyRow ? 0.35 : 0}
              rx={12}
            />
            <text
              x={20}
              y={y - graph.rowHeight / 2 + 32}
              fontSize={12}
              fontWeight={700}
              letterSpacing={1.2}
              fill="currentColor"
              opacity={0.55}
              style={{ textTransform: "uppercase" }}
            >
              {KIND_LABEL[kind]}
            </text>
            {isEmptyRow && (
              <text
                x={graph.contentWidth / 2}
                y={y + 6}
                fontSize={14}
                fontStyle="italic"
                fill="currentColor"
                opacity={0.5}
                textAnchor="middle"
                data-empty-row={kind}
              >
                Awaiting first {KIND_LABEL[kind].toLowerCase().slice(0, -1)}
              </text>
            )}
          </g>
        );
      })}
    </>
  );
}

// ---------------------------------------------------------------------------
// GraphEdgesLayer — bezier paths between nodes
// ---------------------------------------------------------------------------

function GraphEdgesLayer({
  graph,
  nodesById,
  visibleKinds,
  upstream,
  downstream,
  hoverNeighbors,
  hasActiveFocus,
}: {
  graph: GraphData;
  nodesById: Map<string, GraphNode>;
  visibleKinds: Set<string>;
  upstream: HighlightSets | null;
  downstream: HighlightSets | null;
  hoverNeighbors: HighlightSets | null;
  hasActiveFocus: boolean;
}) {
  return (
    <g data-layer="edges" fill="none" strokeLinecap="round">
      {graph.edges.map((edge) => {
        const src = nodesById.get(edge.source);
        const tgt = nodesById.get(edge.target);
        if (!src || !tgt) return null;
        if (!visibleKinds.has(src.kind) || !visibleKinds.has(tgt.kind)) {
          return null;
        }
        const srcBox = nodeBox(src);
        const tgtBox = nodeBox(tgt);
        const startY = src.y + srcBox.h / 2;
        const endY = tgt.y - tgtBox.h / 2;

        let stroke = EDGE_DEFAULT;
        let strokeWidth = 1;
        let opacity = 0.9;
        if (upstream?.edges.has(edge.id)) {
          stroke = EDGE_HIGHLIGHT_UPSTREAM;
          strokeWidth = 2.4;
          opacity = 1;
        } else if (downstream?.edges.has(edge.id)) {
          stroke = EDGE_HIGHLIGHT_DOWNSTREAM;
          strokeWidth = 2.4;
          opacity = 1;
        } else if (hoverNeighbors?.edges.has(edge.id)) {
          stroke = EDGE_HIGHLIGHT_NEIGHBOR;
          strokeWidth = 2;
          opacity = 1;
        } else if (hasActiveFocus) {
          stroke = EDGE_DIMMED;
          strokeWidth = 1;
          opacity = 0.5;
        }
        return (
          <path
            key={edge.id}
            d={bezierPath(src.x, startY, tgt.x, endY)}
            stroke={stroke}
            strokeWidth={strokeWidth}
            opacity={opacity}
            data-edge-id={edge.id}
          />
        );
      })}
    </g>
  );
}

// ---------------------------------------------------------------------------
// GraphNodesLayer — individual node groups with hover/select/highlight
// ---------------------------------------------------------------------------

function GraphNodesLayer({
  graph,
  visibleKinds,
  searchQuery,
  hoveredId,
  selectedId,
  upstream,
  downstream,
  hoverNeighbors,
  hasActiveFocus,
  onHover,
  onSelect,
}: {
  graph: GraphData;
  visibleKinds: Set<string>;
  searchQuery: string;
  hoveredId: string | null;
  selectedId: string | null;
  upstream: HighlightSets | null;
  downstream: HighlightSets | null;
  hoverNeighbors: HighlightSets | null;
  hasActiveFocus: boolean;
  onHover: (id: string | null) => void;
  onSelect: (id: string | null) => void;
}) {
  return (
    <g data-layer="nodes">
      {graph.nodes.map((n) => {
        const { hidden, matches } = matchNode(n, visibleKinds, searchQuery);
        if (hidden) return null;
        const isHovered = hoveredId === n.id;
        const isSelected = selectedId === n.id;
        const inUpstream = upstream?.nodes.has(n.id);
        const inDownstream = downstream?.nodes.has(n.id);
        const inNeighbors = hoverNeighbors?.nodes.has(n.id);
        const isFocusTarget = isHovered || isSelected;
        const isHighlighted =
          isFocusTarget || inUpstream || inDownstream || inNeighbors || matches;
        const dimmed = hasActiveFocus && !isHighlighted;

        const box = nodeBox(n);
        const fill =
          n.kind === "component"
            ? categoryColor(n.category)
            : KIND_FILL[n.kind];
        const stroke = KIND_STROKE[n.kind];

        return (
          <g
            key={n.id}
            data-node-id={n.id}
            data-node-kind={n.kind}
            data-node-slug={n.slug}
            transform={`translate(${n.x - box.w / 2}, ${n.y - box.h / 2})`}
            opacity={dimmed ? 0.25 : 1}
            onMouseEnter={() => onHover(n.id)}
            onMouseLeave={() => onHover(null)}
            onClick={(e) => {
              e.stopPropagation();
              onSelect(n.id === selectedId ? null : n.id);
            }}
            style={{ cursor: "pointer" }}
          >
            <rect
              width={box.w}
              height={box.h}
              rx={box.r}
              fill={fill}
              fillOpacity={isHighlighted ? 0.95 : 0.75}
              stroke={isSelected ? "#fafafa" : stroke}
              strokeWidth={isSelected ? 2.5 : isHovered ? 2 : 1}
            />
            {/* Status dot in top-right corner */}
            <circle
              cx={box.w - 8}
              cy={8}
              r={3.5}
              fill={STATUS_COLOR[n.status]}
              stroke="#0f172a"
              strokeWidth={0.5}
            />
            <text
              x={box.w / 2}
              y={box.h / 2 + 4}
              fontSize={n.kind === "component" ? 11 : 13}
              fontWeight={600}
              textAnchor="middle"
              fill="#0f172a"
              style={{
                pointerEvents: "none",
                fontFamily:
                  "ui-sans-serif, system-ui, -apple-system, BlinkMacSystemFont",
              }}
            >
              {n.label.length > 14 && n.kind === "component"
                ? `${n.label.slice(0, 13)}…`
                : n.label.length > 18
                  ? `${n.label.slice(0, 17)}…`
                  : n.label}
            </text>
          </g>
        );
      })}
    </g>
  );
}
