/**
 * Per-family metadata for the Tokens lens.
 *
 * The Tokens lens is a *schema-first* view today — `design_tokens` is
 * empty in production so the lens must teach the designer what each
 * family carries before any row lands. This file is the single source of
 * truth for the 10 families' icons, copy, and the JSON value shapes the
 * backend will store in `design_tokens.value`.
 *
 * Shapes here mirror §1.1 of `design_system_schema_v2.md` (the canonical
 * spec). When that doc changes, update this file too — `schema-docs.json`
 * stays in lockstep via the build-time parser.
 */

import type { LucideIcon } from "lucide-react";
import {
  BoxSelect,
  CornerDownRight,
  Eye,
  Image as ImageIcon,
  Layers,
  MonitorSmartphone,
  Move,
  Palette,
  Type,
  Zap,
} from "lucide-react";

import type { TokenFamily } from "@/lib/design-system/types";

export interface FamilyMeta {
  family: TokenFamily;
  /** Display label rendered in the rail and headers. */
  label: string;
  /** Lucide icon used everywhere the family appears. */
  icon: LucideIcon;
  /** One-sentence designer-facing description. */
  blurb: string;
  /** Longer prose pulled forward from the schema doc body. */
  longBlurb: string;
  /**
   * Stringified JSON shape (pretty-printed). Rendered in a code block on
   * the family header so designers can see the expected `value` schema
   * even before any row exists.
   */
  jsonShape: string;
  /**
   * Field-level callouts. Each becomes a row in the "JSON value shape"
   * legend with an info-icon tooltip that surfaces the description.
   */
  fields: Array<{
    key: string;
    type: string;
    description: string;
  }>;
  /** Example token name to hint naming conventions. */
  exampleName: string;
}

export const FAMILIES: FamilyMeta[] = [
  {
    family: "color",
    label: "Color",
    icon: Palette,
    blurb: "Brand palette, semantic colors, and neutrals.",
    longBlurb:
      "Brand palette, semantic colors (success/warning/danger), neutrals. Each row stores perceptual coordinates and a hex fallback so renderers stay consistent across surfaces.",
    jsonShape: `{
  "l": 0.62,
  "c": 0.21,
  "h": 295,
  "a": 1.0,
  "hex_fallback": "#7C3AED"
}`,
    fields: [
      { key: "l", type: "number 0..1", description: "Perceptual lightness (OKLCH L)." },
      { key: "c", type: "number ≥ 0", description: "Chroma (saturation distance from grey)." },
      { key: "h", type: "number 0..360", description: "Hue angle in degrees." },
      { key: "a", type: "number 0..1", description: "Alpha (1 = fully opaque)." },
      {
        key: "hex_fallback",
        type: "#RRGGBB",
        description: "Sibling sRGB value for renderers that don't grok OKLCH.",
      },
    ],
    exampleName: "primary-600",
  },
  {
    family: "typography",
    label: "Typography",
    icon: Type,
    blurb: "Heading, body, and caption styles bundled per token.",
    longBlurb:
      "One token per named text style — heading, body, caption. Family, weight, size, line height, and letter spacing travel together so consumers never mix-and-match axes ad-hoc.",
    jsonShape: `{
  "family": "Inter",
  "weight": 600,
  "size_px": 24,
  "line_height": 1.5,
  "letter_spacing": "0.01em"
}`,
    fields: [
      { key: "family", type: "string", description: "CSS font-family stack root (e.g. 'Inter')." },
      { key: "weight", type: "integer 100..900", description: "Font weight axis value." },
      { key: "size_px", type: "integer", description: "Pixel size — source of truth." },
      { key: "line_height", type: "number", description: "Unitless multiplier (1.5 = 150%)." },
      { key: "letter_spacing", type: "CSS length", description: "Tracking (em or px)." },
    ],
    exampleName: "heading-1",
  },
  {
    family: "spacing",
    label: "Spacing",
    icon: Move,
    blurb: "Paddings, margins, and gap primitives.",
    longBlurb:
      "Standardized spatial atoms used for paddings, margins, and gaps. Prefer the `rem` value at the consumer; the `px` value is source of truth for designers.",
    jsonShape: `{
  "px": 16,
  "rem": 1.0
}`,
    fields: [
      { key: "px", type: "integer", description: "Pixel value — source of truth." },
      { key: "rem", type: "number", description: "rem-converted value at 16px root." },
    ],
    exampleName: "space-4",
  },
  {
    family: "radius",
    label: "Radius",
    icon: CornerDownRight,
    blurb: "Corner rounding scale (xs · sm · md · lg · full).",
    longBlurb:
      "Corner rounding atoms. Keep the scale short — xs/sm/md/lg/full covers the entire UI surface. A separate `pill` or `full` token is conventional for radius >= 9999.",
    jsonShape: `{
  "px": 8
}`,
    fields: [
      { key: "px", type: "integer", description: "Corner radius in pixels." },
    ],
    exampleName: "radius-md",
  },
  {
    family: "shadow",
    label: "Shadow",
    icon: BoxSelect,
    blurb: "Elevation tiers — single shadow or multi-layer stacks.",
    longBlurb:
      "Elevation primitives. A single token is one box-shadow row. Multi-layer shadows store a JSON array of these rows in `value` — renderers concatenate them with commas.",
    jsonShape: `{
  "x": 0,
  "y": 4,
  "blur": 12,
  "spread": -2,
  "color": "#0f172a26",
  "inset": false
}`,
    fields: [
      { key: "x", type: "integer", description: "Horizontal offset in pixels." },
      { key: "y", type: "integer", description: "Vertical offset in pixels." },
      { key: "blur", type: "integer", description: "Blur radius in pixels." },
      { key: "spread", type: "integer", description: "Spread radius (can be negative)." },
      { key: "color", type: "#hex+alpha", description: "Color including alpha channel." },
      { key: "inset", type: "boolean", description: "Renders inside the box when true." },
    ],
    exampleName: "shadow-md",
  },
  {
    family: "motion",
    label: "Motion",
    icon: Zap,
    blurb: "Duration + easing primitives consumed by animations.",
    longBlurb:
      "Timing primitives — duration + easing pairs the animation library composes against. Keep durations on a 50ms grid so motion remains predictable across surfaces.",
    jsonShape: `{
  "duration_ms": 200,
  "easing": "cubic-bezier(0.4, 0, 0.2, 1)"
}`,
    fields: [
      { key: "duration_ms", type: "integer", description: "Duration in milliseconds." },
      {
        key: "easing",
        type: "CSS easing",
        description: "ease-in, ease-out, cubic-bezier(...) or 'spring'.",
      },
    ],
    exampleName: "motion-fast",
  },
  {
    family: "opacity",
    label: "Opacity",
    icon: Eye,
    blurb: "Standardized fade levels — disabled, scrim, overlay.",
    longBlurb:
      "Standardized fade levels — disabled state, scrim overlays, hover veils. Anchor each named token to a semantic role rather than a raw value.",
    jsonShape: `{
  "value": 0.5
}`,
    fields: [
      { key: "value", type: "number 0..1", description: "Alpha multiplier (0 = invisible)." },
    ],
    exampleName: "opacity-disabled",
  },
  {
    family: "z_index",
    label: "Z-index",
    icon: Layers,
    blurb: "Stacking layers on a short ordered scale.",
    longBlurb:
      "Stacking layer atoms. Keep the scale short — base, dropdown, overlay, modal, toast — so the cascade stays predictable. Avoid raw z-index values at the consumer.",
    jsonShape: `{
  "value": 1000
}`,
    fields: [
      { key: "value", type: "integer", description: "CSS z-index value." },
    ],
    exampleName: "z-modal",
  },
  {
    family: "breakpoint",
    label: "Breakpoint",
    icon: MonitorSmartphone,
    blurb: "Responsive thresholds — mobile, tablet, desktop, wide.",
    longBlurb:
      "Responsive thresholds. Each token names a viewport band so layout primitives don't hard-code pixel values. `min_px` is inclusive, `max_px` is exclusive (or null for the topmost band).",
    jsonShape: `{
  "min_px": 768,
  "max_px": 1024
}`,
    fields: [
      { key: "min_px", type: "integer", description: "Lower bound, inclusive." },
      { key: "max_px", type: "integer | null", description: "Upper bound, exclusive (null = open)." },
    ],
    exampleName: "bp-tablet",
  },
  {
    family: "icon",
    label: "Icon",
    icon: ImageIcon,
    blurb: "Named iconography with intent-tagged source URLs.",
    longBlurb:
      "Named icons resolved at render time. The `source_url` is the canonical asset; `fallback_url` carries a PNG/SVG for environments that can't render Lottie. Document each icon's intent in `usage_notes`.",
    jsonShape: `{
  "type": "svg",
  "source_url": "https://…/icon-info.svg",
  "fallback_url": "https://…/icon-info.png",
  "size_px": 16
}`,
    fields: [
      { key: "type", type: "svg | png | lottie", description: "Asset format." },
      { key: "source_url", type: "URL", description: "Canonical asset URL." },
      { key: "fallback_url", type: "URL?", description: "Optional renderer fallback." },
      { key: "size_px", type: "integer?", description: "Nominal render size; optional." },
    ],
    exampleName: "icon-info",
  },
];

export const FAMILY_BY_KEY: Record<string, FamilyMeta> = Object.fromEntries(
  FAMILIES.map((f) => [f.family, f]),
);

export function getFamilyMeta(family: string | null | undefined): FamilyMeta {
  if (!family) return FAMILIES[0];
  return FAMILY_BY_KEY[family] ?? FAMILIES[0];
}

export const DEFAULT_FAMILY: TokenFamily = "color";
