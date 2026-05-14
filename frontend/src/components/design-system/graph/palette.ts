import type { DesignStatus, EntityKind } from "./types";

/**
 * Centralized palette so the legend, node fills, side panel, and edge colors
 * stay coordinated. Colors are tuned for a dark surface (the graph canvas
 * uses `bg-background` so these read against either theme).
 */

export const KIND_FILL: Record<EntityKind, string> = {
  component: "#38bdf8", // sky-400
  section: "#a78bfa", // violet-400
  screen: "#f472b6", // pink-400
  page: "#fbbf24", // amber-400
  flow: "#34d399", // emerald-400
};

export const KIND_STROKE: Record<EntityKind, string> = {
  component: "#0ea5e9",
  section: "#7c3aed",
  screen: "#db2777",
  page: "#d97706",
  flow: "#059669",
};

export const KIND_LABEL_DETAILED: Record<EntityKind, string> = {
  component: "Component",
  section: "Section",
  screen: "Screen",
  page: "Page",
  flow: "Flow",
};

export const STATUS_COLOR: Record<DesignStatus, string> = {
  draft: "#94a3b8",
  proposed: "#eab308",
  approved: "#22c55e",
  rejected: "#f87171",
  deprecated: "#ef4444",
};

export const STATUS_LABEL: Record<DesignStatus, string> = {
  draft: "Draft",
  proposed: "Proposed",
  approved: "Approved",
  rejected: "Rejected",
  deprecated: "Deprecated",
};

export const EDGE_DEFAULT = "rgba(148, 163, 184, 0.35)";
export const EDGE_HIGHLIGHT_NEIGHBOR = "rgba(56, 189, 248, 0.95)";
export const EDGE_HIGHLIGHT_UPSTREAM = "rgba(244, 114, 182, 0.95)";
export const EDGE_HIGHLIGHT_DOWNSTREAM = "rgba(52, 211, 153, 0.95)";
export const EDGE_DIMMED = "rgba(148, 163, 184, 0.07)";

/**
 * Component categories don't have stable backend IDs yet, so we hash the
 * string to a 12-color palette. Deterministic and stable across reloads.
 */
const CATEGORY_PALETTE = [
  "#38bdf8",
  "#a78bfa",
  "#f472b6",
  "#fbbf24",
  "#34d399",
  "#fb7185",
  "#60a5fa",
  "#c084fc",
  "#facc15",
  "#4ade80",
  "#fb923c",
  "#22d3ee",
];

export function categoryColor(category: string | undefined): string {
  if (!category) return KIND_FILL.component;
  let hash = 0;
  for (let i = 0; i < category.length; i++) {
    hash = (hash * 31 + category.charCodeAt(i)) | 0;
  }
  const idx = Math.abs(hash) % CATEGORY_PALETTE.length;
  return CATEGORY_PALETTE[idx];
}
