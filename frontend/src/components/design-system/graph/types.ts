/**
 * Local-to-Lens-5 type contract for graph data.
 *
 * Mirrors the shape that the foundation `src/lib/design-system/*` agents are
 * delivering. We keep an isolated copy here so the graph lens does not
 * directly import from that out-of-scope folder. Once the shared lib lands,
 * its types are expected to be a structural superset of these.
 */

export type EntityKind = "component" | "section" | "screen" | "page" | "flow";

export type DesignStatus = "draft" | "in-review" | "ready" | "deprecated";

export interface Component {
  slug: string;
  name: string;
  category: string;
  status: DesignStatus;
  description?: string | null;
}

export interface Section {
  slug: string;
  name: string;
  status: DesignStatus;
  description?: string | null;
  component_slugs?: string[];
}

export interface Screen {
  slug: string;
  name: string;
  status: DesignStatus;
  section_slugs?: string[];
}

export interface Page {
  slug: string;
  name: string;
  status: DesignStatus;
  screen_slugs?: string[];
}

export interface Flow {
  slug: string;
  name: string;
  status: DesignStatus;
  page_slugs?: string[];
}

export interface SectionFull extends Section {
  components: Component[];
}

export interface GraphNode {
  id: string;
  slug: string;
  kind: EntityKind;
  label: string;
  status: DesignStatus;
  category?: string;
  description?: string | null;
  /** layout column index inside the node's row */
  column: number;
  /** rendered px center */
  x: number;
  y: number;
}

export interface GraphEdge {
  id: string;
  source: string;
  target: string;
  /** "down" arrows go from higher rank to lower rank (e.g. section → component). */
  direction: "down";
}

export interface GraphData {
  nodes: GraphNode[];
  edges: GraphEdge[];
  rowYByKind: Record<EntityKind, number>;
  rowHeight: number;
  contentWidth: number;
  contentHeight: number;
}

export const ENTITY_KINDS: EntityKind[] = [
  "component",
  "section",
  "screen",
  "page",
  "flow",
];

/** Rendered top-to-bottom (Flows on top, Components at the bottom). */
export const ROW_ORDER: EntityKind[] = ["flow", "page", "screen", "section", "component"];

export const KIND_LABEL: Record<EntityKind, string> = {
  component: "Components",
  section: "Sections",
  screen: "Screens",
  page: "Pages",
  flow: "Flows",
};

export const STATUS_VALUES: DesignStatus[] = [
  "ready",
  "in-review",
  "draft",
  "deprecated",
];
