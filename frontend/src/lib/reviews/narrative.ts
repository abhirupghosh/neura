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

const isStr = (v: unknown): v is string => typeof v === "string";
const isObj = (v: unknown): v is Record<string, unknown> => !!v && typeof v === "object" && !Array.isArray(v);
const strs = (v: unknown): string[] => (Array.isArray(v) ? v.filter(isStr) : []);
const num = (v: unknown): number => (typeof v === "number" && Number.isFinite(v) ? v : 0);

function cleanChange(v: unknown): NarrativeBehaviorChange | null {
  if (!isObj(v) || !isStr(v.id) || !isStr(v.headline) || !v.headline) return null;
  if (!isStr(v.previous) || !isStr(v.updated) || !isStr(v.risk)) return null;
  const files = strs(v.files);
  if (files.length === 0) return null;
  return {
    id: v.id,
    headline: v.headline,
    previous: v.previous,
    updated: v.updated,
    risk: v.risk as NarrativeBehaviorChange["risk"],
    files,
    test_files: Array.isArray(v.test_files) ? strs(v.test_files) : null,
  };
}

function cleanStep(v: unknown): ReviewNarrative["tour"][number] | null {
  if (!isObj(v) || !isStr(v.behavior_change_id)) return null;
  const claims = strs(v.claims);
  return claims.length > 0 ? { behavior_change_id: v.behavior_change_id, claims, files: strs(v.files) } : null;
}

const isOptStr = (v: unknown) => v === undefined || v === null || isStr(v);

/** The diagram, or null unless every node and edge is well formed. */
function cleanDiagram(v: unknown): NarrativeDiagram | null {
  if (!isObj(v) || !Array.isArray(v.nodes) || !Array.isArray(v.edges) || v.nodes.length === 0) return null;
  const nodes: NarrativeDiagramNode[] = [];
  for (const n of v.nodes) {
    if (!isObj(n) || !isStr(n.id) || !isStr(n.label) || !isStr(n.kind) || typeof n.focus !== "boolean") return null;
    if (!Array.isArray(n.chips) || !n.chips.every(isStr) || !isOptStr(n.parent)) return null;
    nodes.push({ id: n.id, label: n.label, kind: n.kind, focus: n.focus, chips: [...n.chips], parent: (n.parent as string | null) ?? null });
  }
  const edges: NarrativeDiagramEdge[] = [];
  for (const e of v.edges) {
    if (!isObj(e) || !isStr(e.from) || !isStr(e.to) || !isOptStr(e.label)) return null;
    edges.push({ from: e.from, to: e.to, label: (e.label as string | null) ?? null });
  }
  return { nodes, edges };
}

function buildNarrative(value: unknown): ReviewNarrative | null {
  if (!isObj(value) || !isStr(value.head_sha) || !isObj(value.generator) || !isObj(value.risk)) return null;
  const changes = Array.isArray(value.behavior_changes)
    ? value.behavior_changes.map(cleanChange).filter((c): c is NarrativeBehaviorChange => c !== null)
    : [];
  const rationale = strs(value.risk.rationale);
  if (changes.length === 0 || rationale.length === 0 || !isStr(value.risk.level)) return null;
  const g = value.generator;
  const input = isObj(value.input) ? value.input : {};
  const tour = Array.isArray(value.tour)
    ? value.tour.map(cleanStep).filter((t): t is ReviewNarrative["tour"][number] => t !== null)
    : [];
  return {
    schema_version: isStr(value.schema_version) ? value.schema_version : "narrative-1",
    run_id: isStr(value.run_id) ? value.run_id : "",
    head_sha: value.head_sha,
    generator: {
      agent: isStr(g.agent) ? g.agent : "",
      model: isStr(g.model) && g.model ? g.model : "unknown model",
      effort: isStr(g.effort) ? g.effort : "",
      prompt_version: isStr(g.prompt_version) ? g.prompt_version : "",
    },
    status: value.status === "partial" ? "partial" : "completed",
    input: {
      files_total: num(input.files_total),
      files_in_input: num(input.files_in_input),
      changed_lines_total: num(input.changed_lines_total),
      changed_lines_in_input: num(input.changed_lines_in_input),
      truncated: input.truncated === true,
      finding_fingerprints: strs(input.finding_fingerprints),
    },
    validation_notes: Array.isArray(value.validation_notes) ? strs(value.validation_notes) : null,
    behavior_changes: changes,
    risk: { level: value.risk.level as ReviewNarrative["risk"]["level"], rationale },
    tour,
    diagram: cleanDiagram(value.diagram),
  };
}

const cleaned = new WeakMap<object, ReviewNarrative | null>();

/**
 * The narrative with every field the panels read checked: malformed items are
 * dropped, a malformed diagram becomes null, and a document left without a
 * behavior change or a risk rationale is unusable (null). Never throws.
 * Cached per input object so the result is stable across renders.
 */
export function sanitizeNarrative(value: unknown): ReviewNarrative | null {
  if (!value || typeof value !== "object") return null;
  if (cleaned.has(value)) return cleaned.get(value) ?? null;
  let out: ReviewNarrative | null;
  try {
    out = buildNarrative(value);
  } catch {
    // A document that throws while being read (a hostile getter, a proxy) is unusable.
    out = null;
  }
  cleaned.set(value, out);
  if (out) cleaned.set(out, out);
  return out;
}

export function isUsableNarrative(value: unknown): boolean {
  return sanitizeNarrative(value) !== null;
}

/** Identity of a narrative document, carried with a Code tab scope (`?nrun=`). */
export function narrativeKey(narrative: ReviewNarrative): string {
  return narrative.run_id || narrative.head_sha;
}

export type NarrativeView =
  | {
      kind: "ready";
      narrative: ReviewNarrative;
      /** sha12 of the narrative's head when it is not the PR's current head, else null. */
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
  panel: Pick<ReviewPanelResponse, "narrative" | "narrative_status" | "run"> &
    Partial<Pick<ReviewPanelResponse, "pr">>
): NarrativeView {
  const status = panel.narrative_status ?? "unavailable";
  const narrative = sanitizeNarrative(panel.narrative);
  if (narrative) {
    // Compared with the PR's current head (as the Code tab does), so a push past the narrated
    // commit is labelled even while the latest review still describes that commit too.
    const head = panel.pr?.head_sha ?? panel.run?.head_sha ?? null;
    const older = isStr(head) && head.toLowerCase() !== narrative.head_sha.toLowerCase();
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
export function tourSteps(value: unknown): TourStepView[] {
  const narrative = sanitizeNarrative(value);
  if (!narrative) return [];
  const byId = new Map(narrative.behavior_changes.map((c) => [c.id, c]));
  return narrative.tour.map((step, index) => ({
    index,
    change: byId.get(step.behavior_change_id) ?? null,
    claims: step.claims,
    files: step.files,
  }));
}

/** Never throws: a narrative that cannot be read has no tour. */
export function hasTour(panel: Pick<ReviewPanelResponse, "narrative">): boolean {
  try {
    return tourSteps(panel.narrative).length > 0;
  } catch {
    return false;
  }
}

export interface ChangeScope {
  id: string;
  headline: string;
  paths: string[];
}

/** The Code tab scope for one behavior change: its files then its test files. */
export function changeScope(value: unknown, changeId: string | null): ChangeScope | null {
  const narrative = sanitizeNarrative(value);
  if (!changeId || !narrative) return null;
  const change = narrative.behavior_changes.find((c) => c.id === changeId);
  if (!change) return null;
  const paths = [...new Set([...change.files, ...(change.test_files ?? [])])];
  return { id: change.id, headline: change.headline, paths };
}

/**
 * The scope a `?change=&nrun=` URL asks for. Behavior change ids are
 * positional, so a scope made for another narrative (it was replaced while
 * the panel polled) is cleared rather than re-bound to a different change.
 */
export function resolveScope(
  value: unknown,
  changeId: string | null,
  nrun: string | null
): { scope: ChangeScope | null; cleared: boolean } {
  if (!changeId) return { scope: null, cleared: false };
  const narrative = sanitizeNarrative(value);
  if (!narrative || nrun !== narrativeKey(narrative)) return { scope: null, cleared: true };
  const scope = changeScope(narrative, changeId);
  return scope ? { scope, cleared: false } : { scope: null, cleared: true };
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
