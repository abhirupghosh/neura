/**
 * Pure helpers for the PR narrative (narrative-1, LIVE-CONTRACT A7.1): which
 * state the Overview shows, the Tour steps, the Code tab scope for one
 * behavior change, and a deterministic box-and-arrow layout for the diagram.
 *
 * Every narrative string is untrusted model output. Nothing here interprets
 * it; components render it as React text nodes only.
 */
import type {
  NarrativeBehaviorChange,
  NarrativeDiagram,
  NarrativeDiagramEdge,
  NarrativeDiagramNode,
  ReviewNarrative,
  ReviewPanelResponse,
} from "@/lib/api/reviews";

export function sha12(sha: string | null | undefined): string {
  return sha ? sha.slice(0, 12) : "";
}

/**
 * Minimal shape check: a document missing the fields the panels read is
 * treated as absent rather than crashing the Overview.
 */
export function isUsableNarrative(value: unknown): value is ReviewNarrative {
  if (!value || typeof value !== "object") return false;
  const n = value as Partial<ReviewNarrative>;
  return (
    typeof n.head_sha === "string" &&
    !!n.generator &&
    typeof n.generator === "object" &&
    Array.isArray(n.behavior_changes) &&
    n.behavior_changes.length > 0 &&
    !!n.risk &&
    Array.isArray(n.risk.rationale)
  );
}

export type NarrativeView =
  | {
      kind: "ready";
      narrative: ReviewNarrative;
      /** sha12 of the narrative's head when it is not the run's head, else null. */
      olderHead: string | null;
      /** A newer narrate job is running while this one stays visible. */
      refreshing: boolean;
    }
  | { kind: "pending" }
  | { kind: "unavailable" };

/**
 * What the Overview shows for the narrative. A narrative that exists is always
 * shown (labelled when it belongs to an older head); without one, a pending
 * job reads "Summary in progress" and anything else "Summary unavailable".
 * A missing `narrative_status` (older backend) reads as "unavailable".
 */
export function narrativeView(
  panel: Pick<ReviewPanelResponse, "narrative" | "narrative_status" | "run">
): NarrativeView {
  const status = panel.narrative_status ?? "unavailable";
  const narrative = panel.narrative;
  if (isUsableNarrative(narrative)) {
    const runHead = panel.run?.head_sha ?? null;
    const older = !!runHead && runHead.toLowerCase() !== narrative.head_sha.toLowerCase();
    return {
      kind: "ready",
      narrative,
      olderHead: older ? sha12(narrative.head_sha) : null,
      refreshing: status === "pending",
    };
  }
  return status === "pending" ? { kind: "pending" } : { kind: "unavailable" };
}

/** True when the summary saw less than the whole PR or validation dropped items. */
export function isPartial(narrative: ReviewNarrative): boolean {
  return narrative.status === "partial" || !!narrative.input?.truncated;
}

export interface TourStepView {
  index: number;
  change: NarrativeBehaviorChange | null;
  claims: string[];
  files: string[];
}

/** The Tour's ordered steps, each joined with its behavior change. */
export function tourSteps(narrative: ReviewNarrative | null | undefined): TourStepView[] {
  if (!narrative || !Array.isArray(narrative.tour)) return [];
  const byId = new Map(narrative.behavior_changes.map((c) => [c.id, c]));
  return narrative.tour.map((step, index) => ({
    index,
    change: byId.get(step.behavior_change_id) ?? null,
    claims: step.claims ?? [],
    files: step.files ?? [],
  }));
}

export function hasTour(panel: Pick<ReviewPanelResponse, "narrative">): boolean {
  return isUsableNarrative(panel.narrative) && tourSteps(panel.narrative).length > 0;
}

export interface ChangeScope {
  id: string;
  headline: string;
  paths: string[];
}

/** The Code tab scope for one behavior change: its files then its test files. */
export function changeScope(
  narrative: ReviewNarrative | null | undefined,
  changeId: string | null
): ChangeScope | null {
  if (!changeId || !isUsableNarrative(narrative)) return null;
  const change = narrative.behavior_changes.find((c) => c.id === changeId);
  if (!change) return null;
  const paths = [...new Set([...(change.files ?? []), ...(change.test_files ?? [])])];
  return { id: change.id, headline: change.headline, paths };
}

// ---------------------------------------------------------------------------
// Diagram layout
// ---------------------------------------------------------------------------

export const DIAGRAM = {
  nodeW: 184,
  nodeHeaderH: 56,
  chipH: 20,
  nodePadB: 4,
  colGap: 120,
  rowGap: 16,
  blockGap: 24,
  groupPadX: 14,
  groupPadTop: 28,
  groupPadBottom: 12,
  margin: 16,
} as const;

export interface PlacedBox {
  node: NarrativeDiagramNode;
  x: number;
  y: number;
  w: number;
  h: number;
}

export interface PlacedEdge {
  edge: NarrativeDiagramEdge;
  path: string;
  labelX: number;
  labelY: number;
}

export interface DiagramLayout {
  width: number;
  height: number;
  /** Group containers, outermost first. */
  groups: PlacedBox[];
  nodes: PlacedBox[];
  edges: PlacedEdge[];
}

function nodeHeight(node: NarrativeDiagramNode): number {
  return DIAGRAM.nodeHeaderH + (node.chips?.length ?? 0) * DIAGRAM.chipH + DIAGRAM.nodePadB;
}

/**
 * Lay the diagram out left to right by edge direction. Leaf nodes get a
 * column from the longest path that reaches them (bounded, so cycles end);
 * each group is a horizontal band holding its children, so group boxes never
 * overlap. Unknown parents read as top level; edges to unknown ids are dropped.
 */
export function layoutDiagram(diagram: NarrativeDiagram): DiagramLayout {
  const nodes = diagram.nodes ?? [];
  const byId = new Map<string, NarrativeDiagramNode>();
  for (const n of nodes) if (!byId.has(n.id)) byId.set(n.id, n);
  const unique = [...byId.values()];

  // A parent counts only when it is a group; nesting is capped at two levels.
  const parentOf = new Map<string, string | null>();
  for (const n of unique) {
    const p = n.parent ? byId.get(n.parent) : undefined;
    parentOf.set(n.id, p && p.kind === "group" && p.id !== n.id ? p.id : null);
  }
  for (const n of unique) {
    const p = parentOf.get(n.id);
    const gp = p ? parentOf.get(p) : null;
    if (p && gp && (gp === n.id || parentOf.get(gp))) parentOf.set(n.id, null);
  }
  const childrenOf = (id: string | null) => unique.filter((n) => parentOf.get(n.id) === id);
  const isContainer = (n: NarrativeDiagramNode) => n.kind === "group" && childrenOf(n.id).length > 0;
  const leaves = unique.filter((n) => !isContainer(n));

  const firstLeaf = (id: string, depth = 0): string | null => {
    const n = byId.get(id);
    if (!n || depth > 3) return null;
    if (!isContainer(n)) return n.id;
    for (const c of childrenOf(n.id)) {
      const leaf = firstLeaf(c.id, depth + 1);
      if (leaf) return leaf;
    }
    return null;
  };

  const edges = (diagram.edges ?? []).filter((e) => byId.has(e.from) && byId.has(e.to));
  const layer = new Map<string, number>(leaves.map((n) => [n.id, 0]));
  const cap = Math.max(leaves.length - 1, 0);
  for (let pass = 0; pass < leaves.length; pass += 1) {
    let changed = false;
    for (const e of edges) {
      const u = firstLeaf(e.from);
      const v = firstLeaf(e.to);
      if (!u || !v || u === v) continue;
      const next = Math.min((layer.get(u) ?? 0) + 1, cap);
      if (next > (layer.get(v) ?? 0)) {
        layer.set(v, next);
        changed = true;
      }
    }
    if (!changed) break;
  }
  // Compact: drop empty columns.
  const used = [...new Set(layer.values())].sort((a, b) => a - b);
  const col = new Map(used.map((l, i) => [l, i]));
  for (const [id, l] of layer) layer.set(id, col.get(l) ?? 0);

  const colX = (c: number) => DIAGRAM.margin + DIAGRAM.groupPadX * 2 + c * (DIAGRAM.nodeW + DIAGRAM.colGap);

  const leavesUnder = (id: string): NarrativeDiagramNode[] => {
    const n = byId.get(id)!;
    if (!isContainer(n)) return [n];
    return childrenOf(id).flatMap((c) => leavesUnder(c.id));
  };
  const minLayer = (ids: NarrativeDiagramNode[]) =>
    Math.min(...ids.map((n) => layer.get(n.id) ?? 0), Number.MAX_SAFE_INTEGER);

  const placedNodes: PlacedBox[] = [];
  const placedGroups: PlacedBox[] = [];

  // Places the children of `parent` from y; returns the height used.
  const placeChildren = (parent: string | null, y: number): number => {
    const kids = childrenOf(parent);
    const loose = kids.filter((k) => !isContainer(k));
    const blocks: { key: number; order: number; place: (y: number) => number }[] = [];
    if (loose.length > 0) {
      blocks.push({
        key: minLayer(loose),
        order: unique.indexOf(loose[0]),
        place: (top) => {
          const heights = new Map<number, number>();
          let tallest = 0;
          for (const n of loose) {
            const c = layer.get(n.id) ?? 0;
            const at = heights.get(c) ?? 0;
            const h = nodeHeight(n);
            placedNodes.push({ node: n, x: colX(c), y: top + at, w: DIAGRAM.nodeW, h });
            const filled = at + h + DIAGRAM.rowGap;
            heights.set(c, filled);
            tallest = Math.max(tallest, filled - DIAGRAM.rowGap);
          }
          return tallest;
        },
      });
    }
    for (const g of kids.filter(isContainer)) {
      const under = leavesUnder(g.id);
      blocks.push({
        key: minLayer(under),
        order: unique.indexOf(g),
        place: (top) => {
          const inner = placeChildren(g.id, top + DIAGRAM.groupPadTop);
          const h = DIAGRAM.groupPadTop + inner + DIAGRAM.groupPadBottom;
          const cols = under.map((n) => layer.get(n.id) ?? 0);
          const depth = parentOf.get(g.id) ? 1 : 0;
          const pad = DIAGRAM.groupPadX * (2 - depth);
          const x = colX(Math.min(...cols)) - pad;
          const w = colX(Math.max(...cols)) + DIAGRAM.nodeW + pad - x;
          placedGroups.push({ node: g, x, y: top, w, h });
          return h;
        },
      });
    }
    blocks.sort((a, b) => a.key - b.key || a.order - b.order);
    let cursor = y;
    blocks.forEach((b, i) => {
      if (i > 0) cursor += DIAGRAM.blockGap;
      cursor += b.place(cursor);
    });
    return cursor - y;
  };

  const usedH = placeChildren(null, DIAGRAM.margin);
  const columns = Math.max(used.length, 1);
  const width = colX(columns - 1) + DIAGRAM.nodeW + DIAGRAM.groupPadX * 2 + DIAGRAM.margin;
  const height = usedH + DIAGRAM.margin * 2;

  // Outer groups first so inner ones paint on top.
  placedGroups.sort((a, b) => (parentOf.get(a.node.id) ? 1 : 0) - (parentOf.get(b.node.id) ? 1 : 0));

  const boxes = new Map<string, PlacedBox>();
  for (const b of [...placedGroups, ...placedNodes]) boxes.set(b.node.id, b);
  const placedEdges: PlacedEdge[] = [];
  for (const edge of edges) {
    const a = boxes.get(edge.from);
    const b = boxes.get(edge.to);
    if (!a || !b || a === b) continue;
    placedEdges.push({ edge, ...edgePath(a, b) });
  }

  return { width, height, groups: placedGroups, nodes: placedNodes, edges: placedEdges };
}

function edgePath(a: PlacedBox, b: PlacedBox): { path: string; labelX: number; labelY: number } {
  let x1: number, y1: number, x2: number, y2: number;
  let horizontal = true;
  if (b.x >= a.x + a.w) {
    [x1, y1, x2, y2] = [a.x + a.w, a.y + a.h / 2, b.x, b.y + b.h / 2];
  } else if (b.x + b.w <= a.x) {
    [x1, y1, x2, y2] = [a.x, a.y + a.h / 2, b.x + b.w, b.y + b.h / 2];
  } else {
    horizontal = false;
    const down = b.y >= a.y;
    [x1, y1] = [a.x + a.w / 2, down ? a.y + a.h : a.y];
    [x2, y2] = [b.x + b.w / 2, down ? b.y : b.y + b.h];
  }
  const r = (v: number) => Math.round(v * 10) / 10;
  const path = horizontal
    ? `M ${r(x1)} ${r(y1)} C ${r((x1 + x2) / 2)} ${r(y1)}, ${r((x1 + x2) / 2)} ${r(y2)}, ${r(x2)} ${r(y2)}`
    : `M ${r(x1)} ${r(y1)} C ${r(x1)} ${r((y1 + y2) / 2)}, ${r(x2)} ${r((y1 + y2) / 2)}, ${r(x2)} ${r(y2)}`;
  return { path, labelX: r((x1 + x2) / 2), labelY: r((y1 + y2) / 2) };
}
