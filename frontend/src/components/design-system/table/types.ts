// Types for the Table lens. Mirrors the design-system-schema foundation contract
// just closely enough for the read-only grid. Owned by the Table lens.

export type EntityKind =
  | "components"
  | "sections"
  | "screens"
  | "pages"
  | "flows"
  | "tokens"
  | "sequences";

export type ComponentStatus =
  | "draft"
  | "in_review"
  | "approved"
  | "deprecated";

export interface ComponentRow {
  id: string;
  slug: string;
  name: string;
  category: string;
  status: ComponentStatus;
  version: string;
  tags: string[];
  canonical_prototype_id: string | null;
  canonical_thumbnail_url: string | null;
  updated_at: string;
  created_by: string;
}

export interface SectionRow {
  id: string;
  slug: string;
  name: string;
  shell_area: string;
  parent_section_id: string | null;
  status: ComponentStatus;
  version: string;
  updated_at: string;
  created_by: string;
}

export interface ScreenRow {
  id: string;
  slug: string;
  name: string;
  status: ComponentStatus;
  updated_at: string;
  created_by: string;
}

export type PageRow = ScreenRow;
export type FlowRow = ScreenRow;
export type SequenceRow = ScreenRow;

export type TokenFamily =
  | "color"
  | "typography"
  | "spacing"
  | "radius"
  | "shadow"
  | "motion"
  | "border"
  | "opacity"
  | "z_index"
  | "breakpoint";

export interface TokenRow {
  id: string;
  family: TokenFamily;
  slug: string;
  name: string;
  value: string;
  status: ComponentStatus;
  updated_at: string;
  created_by: string;
}

export const TOKEN_FAMILIES: { id: TokenFamily; label: string }[] = [
  { id: "color", label: "Color" },
  { id: "typography", label: "Typography" },
  { id: "spacing", label: "Spacing" },
  { id: "radius", label: "Radius" },
  { id: "shadow", label: "Shadow" },
  { id: "motion", label: "Motion" },
  { id: "border", label: "Border" },
  { id: "opacity", label: "Opacity" },
  { id: "z_index", label: "Z-Index" },
  { id: "breakpoint", label: "Breakpoint" },
];
