# Neura Frontend — Motion Canon

> **Reference frame:** grounded at `neura-frontend` branch `docs/design-canon`,
> main `62b84fa` (post #130 feed merge; design-system reorg phases 1–3a), 2026-07-11. Every verdict
> is from a `grep`/read of `src/`. Sibling of [`DESIGN.md`](./DESIGN.md).

## This file is the canon

This document supersedes **every** prior MOTION.md — the
`design-system-schema/docs/MOTION.md` extraction and the dss-root playbook's
motion notes are **historical / non-canonical** (ADR 0006; DSS distribution
suspended, frontend is the sole working home). See [`DESIGN.md` §"This file is the
canon"](./DESIGN.md#this-file-is-the-canon).

**Status legend:** ✅ live & enforceable · ⚠️ present-but-caveated · 🔜 aspirational
(not in tree) · ❌ dead / false.

**Standing instruction — the tree outranks this doc.** Re-run the greps; the tree
is the truth.

---

## 1. What motion actually ships ✅

The frontend ships **no motion library and no animation Tailwind plugin.**
`framer-motion` / `motion` are absent from `package.json`; so are `tw-animate-css`
and `tailwindcss-animate` (`grep -iE 'framer-motion|"motion"|tw-animate-css|
tailwindcss-animate' package.json` → none). The **entire** motion surface is:

1. Tailwind's built-in `transition-*` + built-in easings (`ease-out`,
   `ease-in-out`, `ease-linear`) + core `animate-{spin,pulse,none}`.
2. base-ui's `data-starting-style` / `data-ending-style` transition hooks
   (the real "entry from nothing" mechanism — Sheet, Sidebar).
3. Two hand-authored `@keyframes` in `globals.css` — `shimmer-sweep` (`:324-345`)
   and `chat-intent-highlight-pulse` (`:352-373`).

That is all. Anything outside this list (keyframe libraries, view transitions,
`@starting-style` at-rule, staggered cascades) does **not** exist here.

---

## 2. Duration scale — sub-300ms budget, met with headroom ✅

The enforceable rule: **UI motion stays under 300ms.** It is met with room to
spare — nothing exceeds 200ms. Observed ladder (histogram across `src`):

| Duration | Count | Role |
|---|---|---|
| `duration-75` | 15 | the workhorse — list / row / board hover fills |
| `duration-100` | 8 | menu / dialog / select micro-transitions |
| `duration-150` | 12 | board hover + reveal, resize handle |
| `duration-200` | 5 | ceiling — sheet / sidebar collapse, card expand |

**Zero** `duration-300 / 500 / 700 / 1000` and no `duration-[…ms]` custom holds
anywhere. Drop the old "modals/drawers 200–500ms" row — 500 never appears.

---

## 3. Reduced motion — honored per-component, NOT globally ⚠️

There is **no** universal base-layer collapse-to-`0.01ms` and **no** view-
transition suppression. The old "you do not need to gate per-component"
instruction is the **opposite** of the real pattern — **invert it: you DO gate
per component.** Reduced motion is honored two ways:

1. **Per call site** — the `motion-reduce:` variant on every hand-authored
   transition/animation: ~18 sites, e.g. `motion-reduce:animate-none`
   (`progress.tsx:87`, `assistant-message.tsx:105`, `tool-activity.tsx`,
   `reasoning-activity.tsx`, `intent-activity.tsx`) and
   `motion-reduce:transition-none` / `:after:transition-none`
   (`BoardLayout.tsx:187,427`, `file-system.tsx`, `TableLayout.tsx:255`,
   `resizable.tsx:47`).
2. **Two scoped CSS blocks** — the only `@media (prefers-reduced-motion: reduce)`
   rules, each turning off one hand-authored animation: `shimmer`
   (`globals.css:335`) and `.chat-intent-highlight` (`:369`).

A global collapse would be a reasonable future decision; it does not exist today.

---

## 4. What ships per surface

| Surface | Verdict | What actually ships |
|---|---|---|
| **Buttons** (`button.tsx:7`) | ⚠️ | `transition-colors` **only** — hover/active are color shifts (`hover:bg-*-hover active:bg-*-active`). **No `active:scale` press.** |
| **Live kanban board** (`BoardLayout.tsx`) | ✅ | The richest real motion: `transition-colors duration-150 ease-out` fills; `transition-opacity` hover-reveal controls; `transition-[transform,background-color,max-height] duration-200 ease-out motion-reduce:transition-none` card expand (`:427`); `active:scale-95 / [0.98] / [0.99]` press feedback (`:169,325,334,429`). This is where press-scale and property-scoped transitions genuinely live. |
| **List / Table rows** | ✅ | `transition-colors duration-75` — the deliberate snappy 75ms hover fill (`ListLayout`, `TableLayout`, `file-sidebar-list`). |
| **Sheet / Drawer** (`sheet.tsx`) | ✅ | Real, transition-based: backdrop `transition-opacity duration-150 data-starting-style:opacity-0 data-ending-style:opacity-0` (`:31`); panel `transition duration-200 ease-in-out` + per-side `data-starting-style:translate-*` / `data-ending-style:translate-*` (`:56`). base-ui starting/ending-style — **not** the raw `@starting-style` at-rule, **not** tw-animate-css. |
| **Sidebar collapse** (`sidebar.tsx`) | ✅ | `transition-[width] duration-200 ease-linear` (`:221`) and friends (`:233,403`). Animates layout props — see §7. |
| **Streaming caret / syncing / indeterminate** | ⚠️ | core `animate-pulse`, guarded `motion-reduce:animate-none` on the streaming caret (`assistant-message.tsx:105`) + indeterminate progress (`progress.tsx:87`), but **unguarded** on `skeleton.tsx:7` and the syncing dot (`sync-health-card.tsx:38`) — those two keep pulsing under `prefers-reduced-motion` (`grep -c motion-reduce` = 0 in both; an actionable gap, consistent with §3's per-component honoring). |
| **Spinners** | ✅ | core `animate-spin` (`spinner.tsx:26`, `sonner.tsx:25`). |
| **Shimmer sweep** (`globals.css:324-345`) | ✅ | hand-authored `@utility shimmer` + `@keyframes`, `1.8s ease-in-out infinite`, reduced-motion-guarded. |
| **chat-intent-highlight** (`globals.css:352-373`) | ✅ | hand-authored `@keyframes`, `1s ease-in-out 2`, reduced-motion-guarded. |
| **Dialog / Select / Dropdown / Tooltip / Combobox** enter/exit | ❌ | **No-op** — see §5. |

---

## 5. Origin-aware popover pattern ⚠️ — wired in source, no-op at runtime

The dropdown/select/tooltip/combobox popovers carry the origin-aware enter recipe
in source: `origin-(--transform-origin) data-open:animate-in data-open:fade-in-0
data-open:zoom-in-95 … data-closed:… zoom-out-95` (`dropdown-menu.tsx:77`,
`select.tsx:218`, `tooltip.tsx:53`, `combobox.tsx:113`). The dropdown submenu
(`dropdown-menu.tsx:177`) and the dialog (`dialog.tsx:34,56`) carry the same
`data-open:zoom-in-95` / `fade-in-0` classes **without** `origin-(--transform-origin)`
(dialog is center-translated; `grep -c origin dialog.tsx` = 0) — the origin utility
lives only on the four popovers above.

**But no keyframe enter/exit animation plays.** `animate-in` / `animate-out` /
`fade-in-0` / `zoom-in-95` / `slide-in-from-*` are **not** Tailwind v4 core — they
ship in `tw-animate-css` / `tailwindcss-animate`, and **neither is installed**
(§1). Those class names compile to nothing. `origin-(--transform-origin)` **is**
valid core (it sets `transform-origin`), so the origin is applied — but with no
`zoom-*` scale to consume it, there is no visible effect. Dialog backdrop/content
also lack a `data-starting-style` fallback, so they currently pop in with no
animation.

This is an actionable gap, not shipping behavior. Do **not** present
`data-open:zoom-in-95` as live. To make it real, either install `tw-animate-css`
(or add in-tree `@keyframes` + `@utility`), or delete the dead classes.

---

## 6. `ease-*` tokens — not live in this repo ❌

`--ease-out-strong` / `--ease-in-out-strong` / `--ease-ios-drawer` **do not exist
in the frontend** — not defined, not bridged, zero call sites
(`grep -rE 'ease-out-strong|ease-in-out-strong|ease-ios-drawer|--ease-' src` →
**0**). The old easing-decision-tree that names them is dead. The app uses only
Tailwind's built-in `ease-out` / `ease-in-out` / `ease-linear`. Porting the emil
`-strong` curves into `@theme` is a possible future decision (ratified, awaiting
build — see [`DESIGN.md` §11](./DESIGN.md#11-ratified-awaiting-build)), **not**
current fact.

---

## 7. Anti-patterns — only what has live offenders here

Keep these as guidance; the tree shows where they actually bite.

- **`transition: all` → scope the property list.** ✅ live rule, **5 offenders**:
  `badge.tsx:8`, `switch.tsx:19`, `progress.tsx:125`, `sidebar.tsx:292`,
  `toggle.tsx:9`. This is the one anti-pattern with real current violations — an
  actionable cleanup list. (Offset by ~94 correctly-scoped transitions:
  `transition-colors` ×57, `transition-opacity` ×11, `transition-transform` ×9,
  bracketed `transition-[…]` ×7 — scoped transitions are ~95% dominant.)
- **Animating `height`/`width`/`margin` → prefer transform.** ⚠️ a few, mostly
  justified: `sidebar.tsx` animates `width`/`left`/`margin` (`:221,233,403`);
  `BoardLayout.tsx:427` animates `max-height` for card-expand. These are
  layout-driven affordances where transform can't substitute — **known and
  accepted**, not bugs. Rule stays as guidance.
- **`ease-in` on UI** — ✅ 0 violations (the only hits are `ease-in-out`).
  Prophylactic guidance only.
- **`scale(0)` entrance** — ✅ 0 violations. Guidance only.
- **Framer Motion `x={100}` under load** — ❌ **cut**: no `framer-motion` in the
  tree. Don't carry framer-specific guidance in this canon.

**When to skip animation** (judgment framework, keep): animate the rare and
meaningful (a panel opening, a status resolving); never animate the
high-frequency and functional (every keystroke, every row hover beyond the 75ms
color fill, anything the user triggers dozens of times a minute). Motion is the
brand/delight boundary — spend it where it signals, not where it taxes.

---

## 8. Recipes cut outright ❌

Dead in this tree — do not reintroduce without a new decision:

- **Proximity-hover / macOS-dock (`useProximityScale`)** — hook deleted; the only
  `grep 'roximity' src` hit is the CI reuse-guardrail test
  (`src/ci/ui-reuse-guardrails.test.ts`, added by #130) that pins the deleted
  `use-proximity-scale.ts` path — no live usage. Also imported a
  `@abhirupghosh/design-system` block path that no longer exists (ADR 0006).
- **`useTypewriter` fake-stream** — gone (`grep useTypewriter` → 0); replaced by
  real SSE streaming.
- **Stagger / `animation-delay` cascade** — 🔜 not present (`grep -E
  'animation-delay|animationDelay' src` → 0). No staggered list-entry animation
  ships anywhere. Aspirational at best.
- **Raw CSS `@starting-style` at-rule** — not used; the in-tree equivalent is
  base-ui's `data-starting-style:` / `data-ending-style:` variants (Sheet, §4).
