// The ONE canonical anchored-popup surface recipe (design-lead parity mandate,
// branch fix/popup-surface-parity). Every anchored floating menu/listbox popup —
// Select (the reference), Combobox, DropdownMenu (content + sub-content) — wears
// this exact surface so they cannot drift into two competing recipes again.
//
// Split into a non-component `.ts` module (the `chip-remove-class.ts` precedent)
// so the component atoms can import one shared className without breaking Fast
// Refresh — a non-component export living in a `*.tsx` atom disables
// state-preserving HMR for that module.
//
// The surface is the platform token family Select already used:
//   edge   — border border-border-default  (a 1px solid platform divider)
//   fill   — bg-bg-surface                 (white / dark grey)
//   text   — text-text-primary             (#343434 / near-white)
//   lift   — shadow-md                     (the one popup elevation)
//   radius — square (no `rounded-*` — the anchored-popup family is square-edged)
//
// Why this is the safe convergence: `bg-popover`/`text-popover-foreground`
// resolve to the SAME token values as `bg-bg-surface`/`text-text-primary` in
// BOTH themes (`--popover` === `--bg-surface` = oklch(1 0 0)/oklch(0.205 0 0);
// `--popover-foreground` === `--foreground` = #343434/oklch(0.985 0 0)), so the
// fill/text change on the combobox + dropdown is a pure token-name
// normalization (0px). The only visible convergence is the EDGE:
// `ring-1 ring-foreground/10` → `border border-border-default`, plus dropping
// dropdown-menu's `rounded-lg` for the square anchored radius.
//
// NOT part of this family: the Tooltip is an inverted-contrast label
// (`bg-foreground text-background`), not a content menu/listbox — forcing this
// light surface onto it would make it light-on-light and destroy its legibility
// affordance, so it is a documented exception. The modal family (Dialog/Sheet)
// keeps its own larger radius + soft ring / per-side borders; it only aligns the
// bg/text tokens onto this same family (a 0px token rename), not the edge/radius.

import { cn } from "@/lib/utils"

export const popupSurfaceClassName = cn(
  "border border-border-default bg-bg-surface text-text-primary shadow-md",
)
