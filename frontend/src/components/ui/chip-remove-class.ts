// The shared chip-remove treatment as a bare className (design-lead round-2
// C4), split out of chip-remove.tsx so that file exports only the component
// (Fast Refresh can't preserve state through non-component exports).
//
// Callers that must render a specific element (e.g. base-ui
// `Combobox.ChipRemove`) adopt the exact same look through this recipe without
// going through the `<ChipRemove>` button.
//
// `relative` + the `after:` inset expand the hit area to ~24px WITHOUT any
// visible surface — the affordance clips within the chip because nothing paints
// a background at any state.

import { cn } from "@/lib/utils"

export const chipRemoveClassName = cn(
  "relative inline-flex shrink-0 cursor-pointer items-center justify-center",
  "text-text-tertiary transition-colors outline-none hover:text-text-primary",
  "focus-visible:ring-1 focus-visible:ring-button-border-focus",
  "after:absolute after:-inset-1.5",
)
