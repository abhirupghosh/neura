# Neura Frontend — Design Canon

> **Reference frame:** grounded at `neura-frontend` branch `docs/canon-audit-remainder`,
> main `59ae587` (post #131–#135 auth/chrome extraction, #133 canon merge, #129), 2026-07-12. Paths are
> repo-relative. The two source-of-truth files are `src/app/neura-tokens.css`
> (raw token bags, `:root` + `.dark`) and `src/app/globals.css` (the `@theme`
> bridge, `@custom-variant`, and base layer).

## This file is the canon

This document and its sibling [`MOTION.md`](./MOTION.md) are **THE** design canon
for Neura. They supersede **every** prior design.md. The following are
**historical / non-canonical** and must not be cited as current:

- `design-system-schema/docs/DESIGN.md` and `.../docs/MOTION.md` (the 166-thread
  extraction — predates the reorg, dark mode, and the CTA/token waves).
- The dss-root agent playbook (`design-system-schema/design.md` +
  `docs/design/platform/*.md`) — factually useful HOW-TO, but its framing
  (canonical-at-DSS-root, registry-era stack) is wrong per ADR 0006.

Per [ADR 0006](../decisions/0006-frontend-sole-working-home-dss-suspended.md),
`neura-frontend` is the **sole working home** of the design system. DSS
distribution is suspended, the DSS repo is parked (not archived), and re-homing to
a rebuilt DSS is a future decision requiring its own ADR. There is no upstream to
mirror and no registry to pull — tokens and components are owned in-tree here and
edited directly.

**Status legend:** ✅ live & enforceable · ⚠️ partial / present-but-caveated ·
🔜 planned / reserved (not built) · ❌ dead / false (do not use).

**Standing instruction — the tree outranks this doc.** Every claim below carries
an evidence pointer (`file:line` or a grep count as of 2026-07-12). Counts drift.
When the doc and a fresh `grep` disagree, **trust the grep** and fix the doc in
the same change.

---

## 1. Token architecture — two files, one bridge ✅

Tokens live in two files and a Tailwind utility **exists only if it is bridged**:

1. `src/app/neura-tokens.css` — raw CSS custom properties in a light `:root`
   bag (`:4-182`) and a `.dark` bag (`:184-292`). Machine-generated header; both
   bags carry theme-specific values.
2. `src/app/globals.css` — `@import "./neura-tokens.css"` (`:7`), then an
   `@theme { … }` block (`:80-301`) that maps raw vars into Tailwind utilities.

The bridge references the **raw var**, not a baked literal —
`--color-bg-canvas: var(--bg-canvas)` (`globals.css:131`) — so every bridged
utility is theme-aware automatically. The old "hardcoded light literal in
`@theme`" bug was fixed in the de-shadowing wave; that critique is stale.

**There is no upstream mirror.** `globals.css:76-78` states tokens are owned
in-tree; any "keep dss + frontend `@theme` in lock-step" instruction is dead
(ADR 0006).

**Radius base:** `--radius: 0.625rem` (10px, `neura-tokens.css:181`).
`rounded-{sm..4xl}` are fixed multiples (`globals.css:119-125`): sm ×0.6 · md ×0.8
· lg ×1.0 · xl ×1.4 · 2xl ×1.8 · 3xl ×2.2 · 4xl ×2.6.

---

## 2. Live token families + current values ✅

All values below are bridged and theme-aware. `@theme` block in `globals.css`.

### Semantic text — `text-text-*` (`globals.css:144-157`)
Note the double-`text-` namespace, and that primary is **dark grey `#343434`,
not near-black**.

| Utility | Light | Dark | Evidence |
|---|---|---|---|
| `text-text-primary` | `#343434` | `oklch(0.985 0 0)` | tokens.css:58 / :224 |
| `text-text-secondary` | `oklch(0.40 0 0)` | `oklch(0.78 0 0)` | tokens.css:115 / :281 |
| `text-text-tertiary` | `oklch(0.556 0 0)` | `oklch(0.708 0 0)` | tokens.css:62 / :228 |
| `text-text-disabled` | folds to tertiary | — | globals.css:147 |
| `text-text-inverse` | `var(--background)` (flips) | — | globals.css:148 |
| `text-text-link` / `text-text-danger` | `#c41e1e` | `#ff7a7a` | globals.css:156-157 |

### Backgrounds / surfaces — `bg-bg-*` (`globals.css:131-136`)
Double-`bg-` namespace (`--color-bg-*` → `bg-bg-canvas`).

| Utility | Light | Dark | Evidence |
|---|---|---|---|
| `bg-bg-canvas` | `oklch(0.97 0 0)` grey wash | `oklch(0.145 0 0)` | tokens.css:12 / :192 |
| `bg-bg-surface` | `oklch(1 0 0)` white | `oklch(0.205 0 0)` | tokens.css:13 / :193 |
| `bg-bg-surface-hover` | `oklch(0.97 0 0)` | `oklch(0.27 0 0)` | tokens.css:14 / :194 |
| `bg-bg-surface-pressed` | `oklch(0.94 0 0)` | `oklch(0.32 0 0)` | tokens.css:15 / :195 |
| `bg-bg-muted` / `bg-bg-inverse` | `var(--muted)` / `var(--foreground)` (flip) | — | globals.css:135-136 |

`bg-overlay` — dialog scrim, `rgb(0 0 0 / 0.1)` both themes (bridged
`globals.css:141`, consumed by `dialog.tsx`).

### Borders — `border-border-*` (`globals.css:160-163`)
`default` `oklch(0.885 0 0)` · `subtle` `oklch(0.93 0 0)` · `strong` `oklch(0.49 0 0)` ·
`focus` `oklch(0.76 0 0)`. Dark twins tokens.css:197-200.

### Status — `tone-*` (the live status family) ✅
The one live, dark-carrying status family: **20 files, 52 utility usages**
(`grep -rlE '(bg|text|border)-tone-…'`). `@theme` `globals.css:188-195`.

| Token | Light text | Light bg | Dark text | Dark bg |
|---|---|---|---|---|
| success | `#1e7832` | `#e8f5e9` | `#7ddc92` | `oklch(0.30 0.06 145)` |
| danger | `#c41e1e` | `#fde8e8` | `#ff9b9b` | `oklch(0.30 0.08 25)` |
| warning | `#b46400` | `#fff3e0` | `#f5b34c` | `oklch(0.30 0.06 70)` |
| info | `#1e5ac8` | `#e4efff` | `#7eb0ff` | `oklch(0.30 0.07 240)` |

Evidence: tokens.css:117-124 (`:root`) / :283-290 (`.dark`).

### Buttons incl. CTA — `button-*` (`globals.css:203-229`) ✅
The CTA was darkened (F-034); the "light-grey CTA reads as disabled" critique is
stale. Values are **achromatic greys** (no hue).

| Token | Light | Dark | Evidence |
|---|---|---|---|
| `button-cta-bg` / `-hover` / `-active` | `oklch(0.32 0 0 / 0.40 0 0 / 0.48 0 0)` | `oklch(0.36 0 0 / 0.43 0 0 / 0.50 0 0)` | tokens.css:30-32 / :203-205 |
| `button-cta-fg` (label, fixed near-white both themes) | `oklch(0.985 0 0)` | `oklch(0.985 0 0)` | tokens.css:36 / :208 |
| `button-secondary-bg` / `-hover` / `-active` | `oklch(0.93 0 0 / 0.86 0 0 / 0.76 0 0)` | `oklch(0.30 0 0 / 0.37 0 0 / 0.44 0 0)` | tokens.css:39-41 / :211-213 |
| `button-ghost-bg-hover` / `-active` | `oklch(0.86 0 0 / 0.76 0 0)` | `oklch(0.32 0 0 / 0.40 0 0)` | tokens.css:37-38 / :209-210 |
| `button-text-disabled` | `oklch(0.66 0 0)` | `oklch(0.50 0 0)` | tokens.css:42 / :214 |
| `button-border-focus` (the live focus token) | `oklch(0.76 0 0)` | `oklch(0.66 0 0)` | tokens.css:22 / :202 |

`button.tsx:7` base class carries `focus-visible:ring-1
focus-visible:ring-button-border-focus`; `:14` CTA = `bg-button-cta-bg
text-button-cta-fg` (identical string to the `:12` `default` variant); `:22`
danger variant = `bg-tone-danger-bg
text-tone-danger-text`.

### Fonts ✅
- **Geist** (body/UI) loaded via **`next/font/google`** — `layout.tsx:2`
  `import { Geist, Geist_Mono } from "next/font/google"`, vars
  `--font-geist-sans` / `--font-geist-mono` (`:65-71`). *(Not self-hosted — do
  not repeat that phrasing.)*
- **Ronzino** (display headings only) **is** self-hosted:
  `public/fonts/ronzino/Ronzino-{Regular,Medium,Bold}.woff2` + `OFL.txt`;
  `@font-face` `globals.css:28-48`; applied **by tag** to `h1-h6` via `@layer
  base` (`globals.css:422-435`); `--font-heading: var(--font-display)` (`:88`).

### The `agent-accent` family ✅ (new since the old canon)
A single low-chroma indigo for the chat / intelligence surface. Hand-authored
theme-aware vars (`globals.css:383-397`), bridged (`:179-183` —
`bg/text/border/ring-agent-accent{,-hover,-contrast,-subtle,-border}`), **6
consumers**. Deliberately calm and used sparingly: assistant identity mark,
tool-entity hover/focus, streaming caret, EntityLink focus ring.

---

## 3. Dark mode — end-to-end, class-driven ✅

All five pieces are live; the "dark mode predates class-driven wiring" critique is
fully stale.

| Piece | Evidence |
|---|---|
| `@custom-variant dark` points at the `.dark` class (not media) | `globals.css:20` `@custom-variant dark (&:where(.dark, .dark *))` |
| `use-theme.ts` — `light\|dark\|system`, localStorage `neura-theme`, live OS tracking, cross-tab sync | `src/lib/state/use-theme.ts` (`STORAGE_KEY="neura-theme"` `:25`, `useSyncExternalStore`, `matchMedia` + `storage` listeners) |
| No-FOUC head script toggles `.dark` before paint | `layout.tsx:63` `THEME_INIT_SCRIPT`, injected `:93`; `<html suppressHydrationWarning>` `:89` |
| Settings › Config Appearance `Select` (System / Light / Dark) | `settings-config-panel.tsx:70-77` `<Select<ThemePreference>>` `aria-label="Appearance"` |
| `color-scheme` follows theme; `@theme` de-shadowed onto theme-aware raw tokens | `:root{color-scheme:light}` `globals.css:399-401`; `.dark{color-scheme:dark}` `:406-408` |

`sonner.tsx` is re-pointed onto the app `useTheme`.

---

## 4. Typography scale + the `--text-*` namespace trap ✅

One named scale; each `text-<name>` sets size + line-height + tracking + weight
together (`@theme` `globals.css:232-300`, 14 tokens: display, h1–h6, body-lg,
body, body-sm, label, caption, overline, link). h5/h6 carry no tracking.

Usage is broad and disciplined: **≈550–660 `text-<scale>` occurrences across
~135 files** (exact count is grep-method-sensitive — re-run and trust your grep).

- ❌ `text-code` and `text-link-sm` were **pruned** (2026-07-09) — absent from
  `@theme` and from `FONT_SIZE_UTILITIES`. `text-link` (16px) remains.

**The trap — custom `--text-*` are a font-size namespace, never a color.**
`src/lib/utils.ts:20-40` defines `FONT_SIZE_UTILITIES` (display, h1–h6, body-lg,
body, body-sm, label, caption, overline, link, link-body) and
`extendTailwindMerge` (`:42-52`) registers them in the `font-size` class-group.
This stops a co-located text color from evicting a custom size (and vice-versa).
Consequence: `--color-text-link` routes through `var(--text-danger)`
(`globals.css:156`), **not** `var(--text-link)` — the latter resolves to a **16px
font-size** (`globals.css:297`, the `@theme` size utility, which last-wins over the
un-bridged `--text-link` *color* at `tokens.css:114`), and reusing a `--text-*`
name for a color would collide in the merge registry. **Never name a color token
`--text-*`.**

**History — the `--text-link` name collision (resolved 2026-07-09).** The token
bag once emitted **both** families under one name: a color row and a typography
row each declared `--text-link`, and the later font-size declaration silently
clobbered the color (masked while the `@theme` bridge still held a raw light
literal — §1). The split today, in `neura-tokens.css`: the bare `--text-link`
name is the **color** (`#c41e1e` light `:114` / `#ff7a7a` dark `:280`); the
typography role was renamed **`--text-link-body*`** (`:173-176` —
16px/1.4/0.02em/400). ⚠️ `text-link-body` is **not yet bridged** to a size
utility — the `@theme` still mints the 16px `text-link` size utility under the
bare name (`globals.css:297-300`, the last-wins cascade above). The parked dss
generator (`design-system-schema/scripts/preview/build-tokens.ts` — cross-repo,
non-canonical per ADR 0006) now **fails the build on any duplicate
custom-property name** (`emitBlock` collision guard throws) and renames the
typography row on emit (`RENAMED_TOKENS`) until the `design_tokens` DB row
itself is renamed (NEURA-701, user-gated). `link-body` must stay registered in
`FONT_SIZE_UTILITIES` even while unbridged (`utils.ts:35-39`) — it pre-protects
the future bridged utility from twMerge eviction.

**Recipes vs tokens — `Label` `tone` ✅.** `label.tsx:34-37` ships two opt-in
typography recipes on the `Label` atom (`FieldLabel` forwards the prop —
`field.tsx:101-116`): `tone="heading"`, the settings mono section-heading
recipe (`font-mono text-label text-text-primary`, intended with `as="h2"/"h3"`),
and `tone="overline"`, the canonical decorative overline (`text-caption
font-medium uppercase tracking-wide text-text-tertiary`). **13 call sites in 10
files** — org-admin panels, `platform-right-sidebar.tsx`,
`ticket-fields-rail.tsx`, `view-editors.tsx`. The load-bearing nuance: the
overline **recipe** (12px caption + `font-medium` + `tracking-wide`) is
deliberately distinct from the 11px/400/0.02em `--text-overline` **type token**
(`globals.css:291-294`) — migrating recipe sites onto the token would change
size, weight, AND tracking. (The token itself is consumed by Badge's mono
`meta`/`overline` variants, `badge.tsx:23,46`.) Both recipes compose tokens
already registered in `FONT_SIZE_UTILITIES` — no new `--text-*` name is minted
(`label.tsx:28-30`).

---

## 5. Color rules ✅

- **One red.** Links and inline danger share the single ratified red. At the atom
  layer `--destructive: var(--tone-danger-text)` (`tokens.css:53` light / `:223`
  dark), so the shadcn `destructive` variant and Neura `--text-danger` /
  `--tone-danger-text` render the same `#c41e1e` (light) / `#ff7a7a`~`#ff9b9b`
  (dark). `--color-text-link → var(--text-danger)` (§4). Build-time fact, live.
- **One danger foreground.** `text-text-danger` (`--text-danger`: `#c41e1e`
  light `tokens.css:112` / `#ff7a7a` dark `:278`) is THE danger foreground for
  interactive text — **20 consumer files**: the dropdown `destructive` item
  variant (`dropdown-menu.tsx:130`), Button `ghost-danger` / `outline-danger` /
  `link-danger` (`button.tsx:28-33`), and inline error text (file-preview
  viewers, upload-queue, org-admin, connectors). Filled danger contexts ride
  the tone pair instead (`bg-tone-danger-bg text-tone-danger-text` — Button
  `destructive` `button.tsx:21-22`, Badge `danger` `badge.tsx:32`). shadcn
  `--destructive` is **demoted from foreground duty to a danger tint**: it
  survives as the alpha washes (`bg-destructive/10|20` — badge, dropdown focus,
  bubble error) and the `aria-invalid` border/ring on most form atoms (button,
  checkbox, textarea, switch, toggle, input-group), while `input.tsx:8` and
  `select.tsx:176` already style `aria-invalid` directly on `tone-danger-text`.
  Residual `text-destructive` prose remains in `field.tsx:219` (`FieldError`)
  and `alert.tsx:13` — same rendered red via the `--destructive:
  var(--tone-danger-text)` alias above. Ratified via the visible hue shift on
  3 menu items + 1 badge (PR #124).
- **Link color = real navigation only.** `Button variant="link"` keeps
  `text-text-link`; quiet inline actions (clear / dismiss) use
  `variant="link-muted"` — `text-text-tertiary underline underline-offset-2
  hover:text-text-secondary` (`button.tsx:25-27`). One consumer today:
  upload-queue's "Clear finished" (`upload-queue.tsx:183`). Provenance: a
  Greptile P2 on PR #124.
- **Achromatic platform chrome.** Text, surfaces, borders, and every button token
  are **hueless greys** (§2 — CTA is `oklch(0.32 0 0)` with no chroma). Saturated
  color is rationed to exactly three roles: **status** (`tone-*`), **link /
  danger** (the one red), and the single **`agent-accent`** indigo for the
  intelligence surface. Nothing else introduces hue.
- **Status = `tone-*`.** `tone-*` is the only live status family (§2). Do not
  invent ad-hoc status colors; the vivid `status-*` tier is proposed, not built
  (§10).

Two pathologies the old canon flagged are now **clean (0)** — drop the "four
competing status systems" framing: phantom `var(--color-success,#…)` fallbacks
(**0**, `grep var(--color-{success,info,danger,warning})`) and raw six-digit hex
in `src` components/lib outside the token file (**0**).

---

## 6. Radius + elevation

- **Radius ✅.** The scale is respected app-wide; only **1** arbitrary radius
  exists — `rounded-[2px]` (`tooltip.tsx`). (`checkbox.tsx` moved to
  `rounded-none` in the round-2 square-edged refresh — it no longer carries the
  old `rounded-[4px]`.) The **anchored-popup family is square** (no `rounded-*`):
  `SelectContent`, `ComboboxContent`, and `DropdownMenuContent`+`SubContent` — the
  dropdown pair dropped `rounded-lg` in the popup-surface parity convergence (see
  the anchored-popup bullet below). Modals keep their own radius (`Dialog`
  `rounded-xl`; `Sheet` none).
- **Flat elevation ⚠️ (ratified, not fully built).** The rule: shadows only on
  floating layers, none at rest. Residual resting `shadow-sm` remains at
  `card.tsx:40` (opt-in `raised` variant), `bubble.tsx:38` (sent chat bubble),
  and `sidebar.tsx:245,310` (shadcn floating/inset variants). App-wide literal
  counts (`src/**`, `*.{ts,tsx}`): `shadow-sm` ×8, `shadow-md` ×5, `shadow-lg` ×2,
  `shadow-xs` ×0, bespoke `shadow-[…]` ×3, `shadow-none` ×5.
- **Anchored-popup surface ✅ (one canonical recipe, `popup-surface-class.ts`).**
  Every anchored floating menu/listbox popup shares ONE surface, exported as
  `popupSurfaceClassName` (`src/components/ui/popup-surface-class.ts:36`):
  **`border border-border-default bg-bg-surface text-text-primary shadow-md`,
  square** (no radius). Consumers: `SelectContent` (`select.tsx:219`, the
  reference), `ComboboxContent` (`combobox.tsx:118`), and `DropdownMenuContent`
  (`dropdown-menu.tsx:78`); `DropdownMenuSubContent` (`dropdown-menu.tsx:178`)
  consumes it through `DropdownMenuContent` and overrides only its width +
  `shadow-lg` (the nested-submenu layer reads one step higher). **Resolved:** the
  old dual recipe — Select on the platform token family vs.
  Combobox/Dropdown on `bg-popover text-popover-foreground shadow-md ring-1
  ring-foreground/10` (+ dropdown `rounded-lg`) — is retired. It was always a
  near-identity: `--popover` === `--bg-surface` and `--popover-foreground` ===
  `--foreground` in **both** themes (`neura-tokens.css:64-65,230-231` vs
  `:13,58,193,224`), so the fill/text half was a 0px token rename; only the edge
  (`ring-1 ring-foreground/10` → `border border-border-default`) and dropdown's
  `rounded-lg` → square actually moved pixels — the intended convergence.
- **Modal surface ✅ (aligned tokens, own identity).** `DialogContent`
  (`dialog.tsx:56`) and `SheetContent` (`sheet.tsx:56`) now paint the SAME
  `bg-bg-surface` / `text-text-primary` tokens as the anchored family (a 0px
  rename off `bg-popover`/`text-popover-foreground`), but keep their distinct
  edge + radius: Dialog `rounded-xl` + `ring-1 ring-foreground/10`, Sheet per-side
  `border-*` + `shadow-lg`. The only two live `ring-1 ring-foreground/10` sites
  are now Dialog and the chat context-bar overlay (below).
- **Documented popup exceptions (not the anchored family).** The **Tooltip** is an
  inverted-contrast label — `bg-foreground text-background rounded-md`
  (`tooltip.tsx:53`), NOT a content menu/listbox — kept inverted for legibility
  over arbitrary anchors; applying the light surface would make it light-on-light.
  The chat **context-bar** expand overlay (`context-bar.tsx:177-178`) keeps a
  `ring-1 ring-foreground/10` edge (fill `bg-bg-surface` + `shadow-md` match the
  recipe) rather than the solid `border`, because that edge animates in on expand
  as a box-shadow with **zero layout shift** — a border would add 1px and jump the
  row.
- **Chip anatomy ✅ (locked).** Small metadata / entity chips are `rounded-md
  border-border bg-bg-surface` — flat, no shadow (an application of the flat
  rule above). Live at the chat context tags (`user-message.tsx:78,83`),
  `EntityLink` (`tool-activity.tsx:218`), and Badge's interactive `chip`
  variant (`badge.tsx:39`, rendered-as-button with the one shared §7 focus
  ring). **Documented exception:** `EntityLink` keeps `focus-visible:ring-2
  focus-visible:ring-agent-accent` + ring-offset (`tool-activity.tsx:220`) —
  the chat surface's brand hue (§2 `agent-accent` family), exempt from the §7
  ring-1 migration.
- **No elevation token.** There is no `--shadow-overlay`; the scrim uses the
  `--overlay` **color**, not a shadow (§2). If you name offenders, cite from the
  live list above — the old kanban/`ticket-dashboard-main.tsx` citations point at
  deleted files.

---

## 7. Focus recipe ⚠️ (ratified, dominant, not yet universal)

The one recipe: **`focus-visible:ring-1 focus-visible:ring-button-border-focus`**
(note `-button-border-focus`, not `-border-focus`). `ring-button-border-focus`
appears in **28 files**; `focus-visible:ring-1` in **26** occurrences. Residual
drift to migrate: `focus-visible:ring-2` ×11 (one of which — `EntityLink`'s
`ring-agent-accent`, `tool-activity.tsx:220` — is a documented exception, §6,
not drift), `ring-3` ×1, and the platform-block `ring-border-focus` at
`TableLayout.tsx` + `platform-left-sidebar.tsx`.

---

## 8. Icon discipline ✅

- **One library — `lucide-react`**, imported across ~50 component files; **0**
  occurrences of Tabler / Phosphor / Hugeicons / Heroicons / Radix-icons.
- Icons render via the central `Icon` registry (`icon-registry.tsx`); color is
  `currentColor` via `text-*`; sizing stays on the `size-*` scale (`size-4` /
  `size-3.5`). Every `h-N w-N` site is a **non-icon** shape — 3 total:
  `resizable.tsx:56` (grip handle), `assistant-message.tsx:105` (streaming
  caret), `otp-input.tsx:180` (OTP cell). Icons never use `h-N w-N`. (The
  `chat-list-sidebar.tsx` active-indicator bar was dropped in round-2 when the
  chat rail moved to the shared achromatic `QueueRow`.)

---

## 9. Component tiers — counts on this branch

State the **method**, not a bare number — counts move with every reorg.

| Tier | Count | Method (2026-07-12) |
|---|---|---|
| UI atoms | **74** | `src/components/ui/*.tsx` minus `*.test.tsx` (no subdirs). Was 75 at the old grounding — `auth-topbar.tsx` moved to `chrome/` in the phase-3 chrome extraction. *(CLAUDE.md still says 94 — stale, predates phase-1's 19-atom deletion.)* |
| Block families | **11** | `src/components/blocks/neura-*` (approvals, chat, connectors, files, import-export, knowledge, onboarding, org-admin, platform, tickets, views). |
| Screens (top-level) | **12** | `src/components/screens/*.tsx` minus `*.test.tsx` (`feed-screen.tsx` added by #130). *(CLAUDE.md still says 19 — stale, predates phase-1's 8-screen deletion.)* |

**Screen caveat:** two `screens/` subdirs hold supporting components, not
top-level screens — `screens/data-sources/` (7 files, incl. the real
`data-sources-screen.tsx` for `/data-sources` & `/files`) and `screens/contacts/`
(4 profile-panel helpers). Counting `data-sources-screen.tsx` gives 13
screen-level modules. Always cite the method.

**Chrome caveat:** the #131/#132/#135 reorg added a fourth home,
`src/components/chrome/` (13 non-test modules — app shells, frames, sidebars,
top bars, the `chat-surface` DI seam), counted in **no** tier above. It absorbed
`auth-topbar` from `ui/` and the platform/settings/onboarding shell cluster from
`blocks/neura-platform` (the block family itself remains).

---

## 10. Dormant / reserved token families 🔜

Seeded but not yet load-bearing. Do not consume these until the build lands.

| Family | Status | Evidence |
|---|---|---|
| `surface-*` (success/error/warning/info/personal triples) | 🔜 raw only — **not bridged, 0 consumers** | tokens.css:99-111 / :265-277; **0** `--color-surface-*` bridges; **0** `(bg\|text\|border)-surface-*` in src. Reserved for the two-tier status build. |
| `source-*` (provider chips: figma/github/linear/notion/slack/teams/outlook/railway/manual/default) | 🔜 raw only — **not bridged, 0 consumers** | tokens.css:79-98 / :245-264; **0** bridges, **0** consumers. Reserved for provider-chip work. |
| `status-*` (vivid solid-indicator tier) | 🔜 **proposed, does not exist** | **0** occurrences anywhere (raw or utility). Keep as a decision, not a family. |
| `chart-1..5`, `sidebar-*`, `brand-primary*` | 🔜 bridged, shadcn-inherited, low-value | `chart-*`/`sidebar-*` `globals.css:90-102`; `brand-primary` `:166-168` ≈ foreground grey. |
| `ease-*` motion curves | ❌ **not live** — see [`MOTION.md`](./MOTION.md) | Not bridged, 0 call sites → no-op. |

---

## 11. Ratified, awaiting build

Locked decisions that are **not** fully shipped. Re-verify before relying on them.

| Decision | Status today | Evidence |
|---|---|---|
| **Two-tier status color** — tinted `surface-*` + vivid `status-*`, form-invalid stays `destructive` | ⚠️ ratified, **not built** — `surface-*` seeded/unbridged, `status-*` doesn't exist. The pathologies it targeted (phantom `var(--color-*)`, raw hex in data) are **already 0**, so the "four systems" premise is gone. | §5, §10 |
| **Flat elevation** — strip resting shadows; one popup elevation | ⚠️ ratified, partially built — 4 resting `shadow-sm` sites remain; no `shadow-overlay` token | §6 |
| **One focus recipe everywhere** | ⚠️ ratified, dominant but not universal (`ring-2`×11 / `ring-3`×1 / platform `ring-border-focus` remain) | §7 |
| **Ronzino display typeface** | ✅ **shipped** | §2 fonts |
| **Port `ease-*` motion curves** | ⚠️ ratified, **not done** (absent from the frontend) | [`MOTION.md`](./MOTION.md) §6 |
| **Doc home** — frontend is the sole canon home | ✅ **done** (ADR 0006; this file) | ADR 0006 |

---

## 12. Platform: neura-website (marketing site) ✅

> **Reference frame:** `abhirupghosh/neura-website` main `a6ac2ce`
> (post PR #17/#18/#19/#20/#21/#22), 2026-07-31. Paths below are
> **cross-repo** (neura-website), relative to its root. The site is a
> Bun app in `app/`; everything else in that repo is the sketchbook +
> content model. Same standing instruction as the rest of this file: the
> website tree outranks this section.

The marketing site (tryneura.com) shares FACES with the app but runs a
**deliberately divergent** design system. This section is the index of its
systems; depth lives in the website repo's source comments and `docs/`.

### 12.1 Foundations

| System | Status | Source of truth |
|---|---|---|
| **Type** — Ronzino display / Geist body / IBM Plex Mono, faces mirrored from this repo by copy; the site runs its OWN `--t-*` role quads (regular display 400, light body 300) — a ratified divergence from the app's heavier `--text-*` scale | ✅ | `app/type.css` (faces), `app/v2.css` (`--t-*` quads); divergence ruling 2026-07-22 |
| **Grid** — unit `--u = 100vw/63`, 63-col page grid, pattern painted per layer; compact tiers re-base (phone seam 639, compact 1100 via `app/mq.ts`) | ✅ | `app/v2.css:15`, `app/mq.ts` |
| **Tokens** — semantic color + 4 chip colorway pairs + per-hub nav skins (`--nav-line`/`--nav-cell`/`--page-tint` per `body[data-page]`), spacing/radius/motion quads; `/library` route = live self-truthing reference | ✅ | `app/v2.css` token layer (~line 60–160) |
| **Copy governance** — all wording from `website-mockup/` CSV + Notion drafts; generators assert (Oscorp/Globex Shipping swaps); copy is transplanted, never invented in `app/` | ✅ | `neura-website/CLAUDE.md`, `app/build-site.py` |

### 12.2 The shell (chrome-lift component system)

One chrome, one source of truth, three lift mechanisms — this is the site's
"shared component" architecture (no framework components; build-time lifting):

| Mechanism | What it does | Source |
|---|---|---|
| **Chrome source** — `app/index.html` owns nav header, trust band, footer (incl. speculation rules + wordmark) | ✅ | `app/index.html` |
| **Generator lift** — both generators re-lift nav/band/footer verbatim onto every generated page on every run; standalone form pages get `refresh_standalone_chrome()` | ✅ | `app/build-site.py`, `app/build-hubs.py` |
| **Dist-level lift** — coming-soon stubs extract head assets + header + footer from a page the bundler already built (hashed names exist only post-bundle), compose a hub-grammar hero, derive `body[data-page]` from the generators' theme map, dedupe CTAs, always offer Back-to-home; build FAILS if the chrome can't be lifted | ✅ | `app/coming-soon.ts` (`extractChrome`), `app/build.ts` stub section |
| **Persistence across navigations** — cross-doc View Transitions + speculation rules (below) make nav/footer visually continuous; no client-side router | ✅ | chrome `<script type="speculationrules">`, `app/v2.css` view-transition rules |

### 12.3 Motion + interaction systems

| System | Status | Source of truth |
|---|---|---|
| **Appear-reveal** — every content element rises in on first view (auto-tagged, `html.v2-js`-gated, deck-exempt, reduced-motion static) — the site's one entrance language | ✅ | `app/v2-reveal.ts` (PRs #19/#21) |
| **Trust-band marquee** — looping logo track on every page; soft edge-fade mask (dropped under reduced-motion — a frozen track would permanently dim its first mark); **wall-clock phase**: `v2.ts` sets a negative `animation-delay` from `Date.now() % duration` after a reflow-restart, so every navigation resumes the loop mid-flight; re-synced on `pageshow persisted` + `prerenderingchange` (delay is measured from the animation's START time — always re-anchor before phasing) | ✅ | `app/v2.css` `.v2-band__logo-*`, `app/v2.ts` marquee block |
| **Film grain** — ONE site-wide layer (`body::after`, overlay 0.35) + the engine section's jump-posed copy; the tile is PRE-RASTERED to `app/symbols/grain.png` and inlined into the blocking stylesheet by the bundler (a live feTurbulence data-URI re-rendered per navigation and flashed in after paint — never ship a live filter where a raster will do) | ✅ | `app/v2.css` grain rules, `app/symbols/grain.png` |
| **Neuron / totem figure** — the persistent hero figure; `v2-figures.ts` `PAGE_FIGURE` grows a per-hub flower from the totem seat, morphing across page navigations; grammar spec in the website repo | ✅ | `app/v2-neuron.ts`, `app/v2-figures.ts`, `docs/neuron-grammar.md` |
| **Phone product swipe deck** (`ps_home_06`, ≤639px) — header strip snap-carousel with clone-set infinite cycle + invisible idle re-base teleport; artwork/copy dissolve in a measured crossfade stage; centering latch so scroll-driven selection never fights programmatic glides; `html.v2-js` gate (no-JS = static accordion) | ✅ | `app/v2.css` phone deck block, `app/v2.ts` deck block (PR #17) |
| **Proof ledger** (`ps_home_03`) — stat rows with count-up on first view; compact tiers top-register the number to the colorway tile (−5px optical ascent trim), wording tight beneath, company set apart | ✅ | `app/v2.css` `.v2-proof*`, `app/v2.ts` count-up |
| **Prerender** — every internal link prerenders at `moderate` eagerness; the five standing chrome destinations at `immediate`; each page filters ITSELF out of the list at generation (Chrome does not dedupe self-prerenders); the neuron engine defers its dynamic import to `prerenderingchange` so hidden documents never boot a canvas | ✅ | chrome speculationrules, `drop_self_speculation()` in both generators, `app/v2.ts` neuron gate (PR #22) |

### 12.4 Conventions with teeth

| Rule | Status | Where enforced |
|---|---|---|
| **Nav states** — hover fills the glyph with the pale `--nav-cell` tint; the strong `--nav-line` fill means "you are here" only (current-page selector outranks hover by specificity) | ✅ | `app/v2.css` nav tile rules |
| **Link casing** — morelinks Title-Case at render (`text-transform: capitalize` on governed lowercase phrases); footer + hub labels are cased AT SOURCE. **Lesson:** CSS `capitalize` cannot spell acronyms (`po`→`Po`) or spare particles (`of`→`Of`) — any label containing them must be cased in source | ✅ | `app/v2.css` casing rule, `app/build-hubs.py` labels |
| **Hover affordance** — only anchor cards lift (`a.v2s-card:hover`); static info cards never pretend to be links | ✅ | `app/v2.css:~710` |
| **Placeholder pattern** — legal TK pages + coming-soon stubs share the ratified "This page is being written…" lead + Back-to-home CTA; `⟨TK: …⟩` bookkeeping stays in generator provenance, never on-page | ✅ | `app/build-hubs.py` legal loop, `app/coming-soon.ts` |
| **Verification** — 8 Playwright suites (~400 checks, 3-width matrix) + 18 unit tests + production-build assertions (stub marker, no draft leaks, self-filtered speculation lists); `bun run verify` in `app/` | ✅ | `app/tests/verify-*.ts`, `app/build.ts` |

**Where the depth lives:** the website repo's `neura-website/CLAUDE.md` +
`app/CLAUDE.md` (rules), `docs/neuron-grammar.md` (figure grammar), the
breakpoint seams in `app/mq.ts`, and the ruling-dated comments in
`app/v2.css` / `app/v2.ts` — the site documents itself at the rule site,
and this section is the map.
