"use client"

import * as React from "react"

import { cn } from "@/lib/utils"

const LABEL_CLASSES =
  "flex items-center gap-2 font-mono text-label text-text-secondary select-none group-data-[disabled=true]:pointer-events-none group-data-[disabled=true]:opacity-50 peer-disabled:cursor-not-allowed peer-disabled:opacity-50"

// The layout + disabled-state half of LABEL_CLASSES, WITHOUT its
// `font-mono text-label text-text-secondary` typography — used when a `tone`
// overrides the default label/legend typography (so `font-mono` doesn't linger).
const LABEL_LAYOUT =
  "flex items-center gap-2 select-none group-data-[disabled=true]:pointer-events-none group-data-[disabled=true]:opacity-50 peer-disabled:cursor-not-allowed peer-disabled:opacity-50"

// When `as` is a heading / span we drop the label-specific
// `font-mono text-label text-text-secondary` defaults so a consumer's
// className (e.g. `text-h3 text-text-primary`) wins unambiguously. We still
// keep `flex items-center gap-2 select-none` so the icon-+-text layout
// primitive that callers rely on doesn't regress.
const NON_LABEL_BASE = "flex items-center gap-2 select-none"
const HEADING_BASES: Record<"h1" | "h2" | "h3", string> = {
  h1: "text-h3",
  h2: "text-h4",
  h3: "text-h5",
}

// Optional `tone` typography recipes. Both roles use tokens already registered
// in the src/lib/utils.ts twMerge font-size group (`text-label`, `text-caption`)
// — no new `--text-*` token is minted here.
//  - "heading":  the mono section-heading recipe (intended with `as="h2"/"h3"`),
//                replacing the per-`as` HEADING_BASES size.
//  - "overline": the canonical uppercase overline (WITH font-medium).
const TONE_CLASSES: Record<"heading" | "overline", string> = {
  heading: "font-mono text-label text-text-primary",
  overline: "text-caption font-medium uppercase tracking-wide text-text-tertiary",
}

type LabelAs = "label" | "legend" | "h1" | "h2" | "h3" | "span"
type LabelTone = "heading" | "overline"

type LabelProps = React.HTMLAttributes<HTMLElement> & {
  /**
   * Renders as the named element. `"legend"` swaps to a `<legend>` (drops
   * `htmlFor`). `"h1" | "h2" | "h3" | "span"` swap to that element AND drop
   * the label-specific default typography so the caller's className wins.
   * Defaults to `"label"` (legacy behaviour preserved verbatim).
   */
  as?: LabelAs
  /**
   * Optional typography role. Omitted → the per-`as` default typography is used
   * (all existing callers unchanged). `"heading"` (intended with `as="h2"/"h3"`)
   * renders the mono section-heading recipe instead of the HEADING_BASES size;
   * `"overline"` renders the canonical uppercase overline. A caller's own
   * `className` still wins over the tone recipe.
   */
  tone?: LabelTone
  /** Forwarded to the underlying `<label>` only. Ignored when `as` is not `"label"`. */
  htmlFor?: string
}

function Label({ className, as = "label", tone, htmlFor, ...rest }: LabelProps) {
  const toneClasses = tone ? TONE_CLASSES[tone] : undefined
  // For label/legend, a tone swaps the mono-label typography for the tone recipe
  // (via LABEL_LAYOUT, which omits `font-mono text-label text-text-secondary`).
  const labelBase = toneClasses ? cn(LABEL_LAYOUT, toneClasses) : LABEL_CLASSES

  if (as === "label") {
    return (
      <label
        data-slot="label"
        htmlFor={htmlFor}
        className={cn(labelBase, className)}
        {...(rest as React.LabelHTMLAttributes<HTMLLabelElement>)}
      />
    )
  }
  if (as === "legend") {
    return (
      <legend
        data-slot="label"
        data-as="legend"
        className={cn(labelBase, className)}
        {...(rest as React.HTMLAttributes<HTMLLegendElement>)}
      />
    )
  }
  if (as === "span") {
    return (
      <span
        data-slot="label"
        data-as="span"
        className={cn(NON_LABEL_BASE, toneClasses, className)}
        {...(rest as React.HTMLAttributes<HTMLSpanElement>)}
      />
    )
  }
  const headingBase = HEADING_BASES[as]
  // Pull `children` out explicitly so the heading carries visible content the
  // a11y linter can see (jsx-a11y/heading-has-content); the content still flows
  // through verbatim — only the label/legend/span branches keep it in `...rest`.
  const { children, ...headingRest } = rest as React.HTMLAttributes<HTMLHeadingElement>
  const sharedProps = {
    "data-slot": "label",
    "data-as": as,
    // A `tone` replaces the per-`as` HEADING_BASES size with the tone recipe.
    className: cn(NON_LABEL_BASE, toneClasses ?? headingBase, className),
    ...headingRest,
  }
  if (as === "h1") return <h1 {...sharedProps}>{children}</h1>
  if (as === "h2") return <h2 {...sharedProps}>{children}</h2>
  return <h3 {...sharedProps}>{children}</h3>
}

export { Label }
