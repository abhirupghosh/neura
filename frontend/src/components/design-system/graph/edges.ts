/**
 * Sugiyama-style hierarchical layout for the design-system graph.
 *
 * - One row per `EntityKind`, ordered top-to-bottom: flow → page → screen →
 *   section → component.
 * - Within each row, nodes are sorted deterministically by slug and laid out
 *   on an evenly-spaced grid.
 * - Edges are drawn from higher rank to lower rank (section → component).
 *
 * Layout is intentionally cheap and dependency-free so we don't have to pull
 * in a heavy graph library for ≤100 nodes.
 */
import type {
  Component,
  Flow,
  GraphData,
  GraphEdge,
  GraphNode,
  Page,
  Screen,
  Section,
  SectionFull,
} from "./types";
import { ROW_ORDER } from "./types";

export interface LayoutInput {
  components: Component[];
  sections: Section[];
  sectionsFull: SectionFull[];
  screens: Screen[];
  pages: Page[];
  flows: Flow[];
}

export interface LayoutOptions {
  rowHeight?: number;
  topPadding?: number;
  sidePadding?: number;
  minNodeGap?: number;
  componentNodeWidth?: number;
  sectionNodeWidth?: number;
  emptyRowMinNodes?: number;
}

const DEFAULTS: Required<LayoutOptions> = {
  // Rows are tall enough to make the empty placeholders feel substantial
  // and to keep the section→component bezier curves readable. Combined with
  // a generous topPadding, the laid-out graph approaches a 3:1 width:height
  // ratio at the production count (56 components), which still fits any
  // reasonable viewport once the canvas applies aspect-ratio correction.
  rowHeight: 320,
  topPadding: 160,
  sidePadding: 60,
  minNodeGap: 16,
  componentNodeWidth: 84,
  sectionNodeWidth: 132,
  emptyRowMinNodes: 8,
};

export function buildGraph(
  input: LayoutInput,
  opts: LayoutOptions = {}
): GraphData {
  const o = { ...DEFAULTS, ...opts };

  // Sort each row deterministically by slug so the layout is stable across
  // re-renders. This also keeps screenshots reproducible for e2e.
  const sortedComponents = [...input.components].sort((a, b) =>
    a.slug.localeCompare(b.slug)
  );
  const sortedSections = [...input.sections].sort((a, b) =>
    a.slug.localeCompare(b.slug)
  );
  const sortedScreens = [...input.screens].sort((a, b) =>
    a.slug.localeCompare(b.slug)
  );
  const sortedPages = [...input.pages].sort((a, b) =>
    a.slug.localeCompare(b.slug)
  );
  const sortedFlows = [...input.flows].sort((a, b) => a.slug.localeCompare(b.slug));

  // Compute the widest row so every other row aligns to the same width. The
  // components row dominates today (56 vs. 20 sections) but this stays
  // correct as screens/pages/flows fill in.
  const widestCount = Math.max(
    sortedComponents.length,
    sortedSections.length,
    sortedScreens.length,
    sortedPages.length,
    sortedFlows.length,
    o.emptyRowMinNodes
  );

  const contentWidth =
    o.sidePadding * 2 +
    widestCount * o.componentNodeWidth +
    (widestCount - 1) * o.minNodeGap;

  const rowYByKind: Record<string, number> = {};
  ROW_ORDER.forEach((kind, idx) => {
    rowYByKind[kind] = o.topPadding + idx * o.rowHeight;
  });

  const contentHeight = o.topPadding + ROW_ORDER.length * o.rowHeight;

  function placeRow<T extends { slug: string }>(
    items: T[],
    kind: keyof typeof rowYByKind,
    nodeWidth: number,
    toNode: (item: T, idx: number) => Omit<GraphNode, "x" | "y" | "column">
  ): GraphNode[] {
    const count = items.length;
    if (count === 0) return [];
    const totalNodeWidth = count * nodeWidth + (count - 1) * o.minNodeGap;
    const startX = (contentWidth - totalNodeWidth) / 2 + nodeWidth / 2;
    return items.map((item, i) => {
      const partial = toNode(item, i);
      return {
        ...partial,
        column: i,
        x: startX + i * (nodeWidth + o.minNodeGap),
        y: rowYByKind[kind],
      };
    });
  }

  const componentNodes = placeRow(
    sortedComponents,
    "component",
    o.componentNodeWidth,
    (c) => ({
      id: `component:${c.slug}`,
      slug: c.slug,
      kind: "component",
      label: c.slug,
      status: c.status,
      category: c.category,
      description: c.description ?? null,
    })
  );

  const sectionNodes = placeRow(
    sortedSections,
    "section",
    o.sectionNodeWidth,
    (s) => ({
      id: `section:${s.slug}`,
      slug: s.slug,
      kind: "section",
      label: s.name,
      status: s.status,
      description: s.description ?? null,
    })
  );

  const screenNodes = placeRow(
    sortedScreens,
    "screen",
    o.sectionNodeWidth,
    (s) => ({
      id: `screen:${s.slug}`,
      slug: s.slug,
      kind: "screen",
      label: s.name,
      status: s.status,
    })
  );

  const pageNodes = placeRow(sortedPages, "page", o.sectionNodeWidth, (p) => ({
    id: `page:${p.slug}`,
    slug: p.slug,
    kind: "page",
    label: p.name,
    status: p.status,
  }));

  const flowNodes = placeRow(sortedFlows, "flow", o.sectionNodeWidth, (f) => ({
    id: `flow:${f.slug}`,
    slug: f.slug,
    kind: "flow",
    label: f.name,
    status: f.status,
  }));

  const nodes: GraphNode[] = [
    ...flowNodes,
    ...pageNodes,
    ...screenNodes,
    ...sectionNodes,
    ...componentNodes,
  ];

  const nodeIds = new Set(nodes.map((n) => n.id));

  const edges: GraphEdge[] = [];

  // Section → Component edges from the materialized full view.
  for (const sectionFull of input.sectionsFull) {
    const sourceId = `section:${sectionFull.slug}`;
    if (!nodeIds.has(sourceId)) continue;
    for (const comp of sectionFull.components ?? []) {
      const targetId = `component:${comp.slug}`;
      if (!nodeIds.has(targetId)) continue;
      edges.push({
        id: `${sourceId}->${targetId}`,
        source: sourceId,
        target: targetId,
        direction: "down",
      });
    }
  }

  // Screen → Section edges (empty today but wired for forward-compat).
  for (const screen of input.screens) {
    const sourceId = `screen:${screen.slug}`;
    for (const sectionSlug of screen.section_slugs ?? []) {
      const targetId = `section:${sectionSlug}`;
      if (!nodeIds.has(targetId)) continue;
      edges.push({
        id: `${sourceId}->${targetId}`,
        source: sourceId,
        target: targetId,
        direction: "down",
      });
    }
  }

  // Page → Screen.
  for (const page of input.pages) {
    const sourceId = `page:${page.slug}`;
    for (const screenSlug of page.screen_slugs ?? []) {
      const targetId = `screen:${screenSlug}`;
      if (!nodeIds.has(targetId)) continue;
      edges.push({
        id: `${sourceId}->${targetId}`,
        source: sourceId,
        target: targetId,
        direction: "down",
      });
    }
  }

  // Flow → Page.
  for (const flow of input.flows) {
    const sourceId = `flow:${flow.slug}`;
    for (const pageSlug of flow.page_slugs ?? []) {
      const targetId = `page:${pageSlug}`;
      if (!nodeIds.has(targetId)) continue;
      edges.push({
        id: `${sourceId}->${targetId}`,
        source: sourceId,
        target: targetId,
        direction: "down",
      });
    }
  }

  return {
    nodes,
    edges,
    rowYByKind: rowYByKind as GraphData["rowYByKind"],
    rowHeight: o.rowHeight,
    contentWidth,
    contentHeight,
  };
}

/**
 * Walk the edge list upstream from a focus node (i.e. find every node that
 * eventually depends on this one). For a component, this answers "what's the
 * blast radius if I change this component?".
 */
export function upstreamFrom(
  graph: GraphData,
  nodeId: string
): { nodes: Set<string>; edges: Set<string> } {
  const nodes = new Set<string>([nodeId]);
  const edges = new Set<string>();
  const reverseIndex = new Map<string, GraphEdge[]>();
  for (const e of graph.edges) {
    if (!reverseIndex.has(e.target)) reverseIndex.set(e.target, []);
    reverseIndex.get(e.target)!.push(e);
  }
  const frontier = [nodeId];
  while (frontier.length > 0) {
    const cur = frontier.pop()!;
    for (const edge of reverseIndex.get(cur) ?? []) {
      edges.add(edge.id);
      if (!nodes.has(edge.source)) {
        nodes.add(edge.source);
        frontier.push(edge.source);
      }
    }
  }
  return { nodes, edges };
}

/**
 * Walk downstream — for a section, finds every component it composes (and
 * for higher entities, the full descent through the hierarchy).
 */
export function downstreamFrom(
  graph: GraphData,
  nodeId: string
): { nodes: Set<string>; edges: Set<string> } {
  const nodes = new Set<string>([nodeId]);
  const edges = new Set<string>();
  const forwardIndex = new Map<string, GraphEdge[]>();
  for (const e of graph.edges) {
    if (!forwardIndex.has(e.source)) forwardIndex.set(e.source, []);
    forwardIndex.get(e.source)!.push(e);
  }
  const frontier = [nodeId];
  while (frontier.length > 0) {
    const cur = frontier.pop()!;
    for (const edge of forwardIndex.get(cur) ?? []) {
      edges.add(edge.id);
      if (!nodes.has(edge.target)) {
        nodes.add(edge.target);
        frontier.push(edge.target);
      }
    }
  }
  return { nodes, edges };
}

/**
 * Neighbors (one hop in either direction) for hover state.
 */
export function neighborsOf(
  graph: GraphData,
  nodeId: string
): { nodes: Set<string>; edges: Set<string> } {
  const nodes = new Set<string>([nodeId]);
  const edges = new Set<string>();
  for (const e of graph.edges) {
    if (e.source === nodeId || e.target === nodeId) {
      edges.add(e.id);
      nodes.add(e.source);
      nodes.add(e.target);
    }
  }
  return { nodes, edges };
}
