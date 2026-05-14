// Table-internal types. Foundation row/status shapes live in
// `@/lib/design-system/types`. This file only owns concepts the foundation
// does not model — the per-tab `EntityKind` enum used to drive routing
// inside the Table lens, plus the token-family options bar.

import type { TokenFamily } from "@/lib/design-system/types";

export type EntityKind =
  | "components"
  | "sections"
  | "screens"
  | "pages"
  | "flows"
  | "tokens"
  | "sequences";

// Display options for the token family bar. The id matches the foundation
// `TokenFamily` literal union exactly (so it can be passed to
// `useTokensByFamily` unchanged), the label is the human-readable string.
export const TOKEN_FAMILIES: { id: TokenFamily; label: string }[] = [
  { id: "color", label: "Color" },
  { id: "typography", label: "Typography" },
  { id: "spacing", label: "Spacing" },
  { id: "radius", label: "Radius" },
  { id: "shadow", label: "Shadow" },
  { id: "motion", label: "Motion" },
  { id: "opacity", label: "Opacity" },
  { id: "z_index", label: "Z-Index" },
  { id: "breakpoint", label: "Breakpoint" },
  { id: "icon", label: "Icon" },
];
