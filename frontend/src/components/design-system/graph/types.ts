/**
 * Local-to-Lens-5 type contract for graph data.
 *
 * `DesignStatus` re-exports the foundation `BlockStatus` so the graph's
 * status filter compares against the same literal set the backend emits.
 * Earlier iterations had a divergent local enum that silently dropped
 * every node whose live `status` didn't happen to match the local guess.
 */

import type { BlockStatus } from "@/lib/design-system/types";

export type EntityKind = "component" | "section" | "screen" | "page" | "flow";

export type DesignStatus = BlockStatus;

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
  "draft",
  "proposed",
  "approved",
  "rejected",
  "deprecated",
];
