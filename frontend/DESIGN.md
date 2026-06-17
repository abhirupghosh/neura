# Neura Design System

> **Status:** v1.0 — foundation implemented. Brand direction, theme model, fonts, and the
> full token set are locked and live in `src/app/globals.css` (`@theme` + `:root`/`.dark`).
> Drafted from a code inventory of `frontend/` (387 components; baseline 769 ad-hoc color
> usages across 91 files, tracked down to zero by `npm run lint:tokens`). Per-surface polish
> ordering will be reconciled with the live visual audit.
> This document is the single source of truth for color, type, spacing, and component conventions.

---

## 1. Brand foundation

Neura adopts the **Anthropic visual language**: warm, editorial, calm, and confident — the
opposite of the generic "default shadcn dark" the app ships today.

| Principle | What it means in product UI |
|---|---|
| **Warm, not cold** | Neutrals are warm ivory/clay-tinted, never pure `#000`/`#fff` or blue-gray. |
| **Editorial** | Serif display type for headlines and empty-state moments; humanist sans for everything functional. |
| **Restrained color** | One brand color (clay). Color carries *meaning* (status, source), never decoration. |
| **Quiet motion** | Short, eased, purposeful. Reuse the existing `feel-*` utilities; never `transition: all`. |
| **Dense but breathable** | Product surfaces (kanban, chat, tables) stay information-dense; spacing rhythm keeps them legible. |

### Signature palette (brand anchors)

| Token | Hex | Role |
|---|---|---|
| Clay (primary) | `#CC785C` | Primary actions, brand mark, active nav, focus accents |
| Clay-deep | `#B05730` | Hover/pressed primary |
| Ivory | `#F0EEE6` | Warm app background (light theme) |
| Cream | `#FAFAF7` | Card/raised background (light theme) |
| Ink | `#23211C` | Primary text |
| Slate | `#6B6A61` | Secondary text / muted |
| Teal (brand-accent) | `#4F7E7C` | Cool secondary — links, secondary emphasis, chart-2 |

> **D1 — theme default (RESOLVED):** ship **full light + dark parity**, default to
> **light (warm ivory)**, with a real toggle (`ThemeToggle` in the sidebar). The forced
> `<html class="dark">` is removed; `layout.tsx` applies the persisted theme via a pre-paint
> script (no flash), and `providers.tsx` reads it through `useSyncExternalStore`.

---

## 2. Color system

All color ships as semantic CSS variables in `oklch` (matches the existing token file). Components
reference **semantic tokens only** — never raw Tailwind palette colors (`emerald-500`, `zinc-600`, …).

### 2.1 Core semantic tokens

**Shipped values** (in `globals.css`). Variable names are unchanged from the prior shadcn
set, so the `@theme` mapping and every `bg-primary`/`text-muted-foreground` utility keep
working — only the values changed (plus a new `--brand-accent` pair).

| Token | Light (shipped) | Dark (shipped) | Usage |
|---|---|---|---|
| `--background` | `#f0eee6` ivory | `#1a1916` warm ink | App canvas |
| `--foreground` | `#23211c` | `#ece9df` | Primary text |
| `--card` | `#fafaf7` cream | `#232220` | Raised surfaces |
| `--muted` | `#e9e5d8` | `#2c2a25` | Subtle fills |
| `--muted-foreground` | `#6b6a61` | `#a19d92` | Secondary text |
| `--primary` | `#cc785c` **clay** | `#dc8e6e` clay | Primary action / brand |
| `--primary-foreground` | `#fdfbf7` | `#1b1714` | Text on primary |
| `--brand-accent` | `#4f7e7c` **teal** | `#7baaa8` teal | Cool secondary accent |
| `--interactive` | `#3d6361` **deep teal** | `#7baaa8` teal | Link / interactive text (AA-safe) |
| `--accent` | `#f3e7e0` clay-tint | `#352a24` | Hover/selected fills |
| `--border` | `#e1ddd0` | `oklch(1 0 0 / 10%)` | Hairlines |
| `--ring` | `#cc785c` clay | `#dc8e6e` clay | Focus rings |

> Neutrals carry a faint warm tint (never pure `#000`/`#fff` or blue-gray). Clay is the only
> high-chroma brand color; teal is the single cool secondary. Charts use `chart-1..5` =
> clay → teal → sage → kraft → warm-gray.
>
> **Links / interactive text** use `--interactive`, not `--primary` or `--brand-accent`.
> Clay (`--primary #cc785c`, ~2.8–3.1:1 on warm neutrals) and the brand teal
> (`--brand-accent #4f7e7c`, ~3.9–4.4:1) both fail WCAG AA 4.5:1 as link text at normal
> weight/size in light mode. `--interactive` is a darker teal (`#3d6361`, ≥5.28:1 on every
> warm neutral surface) so link/`link`-variant text clears AA. In dark mode the brand teal
> is already AA-safe, so `--interactive` reuses it (`#7baaa8`). Use `text-interactive` for
> link text; the Button `link` variant already maps to it.

### 2.2 Status surfaces (the big cleanup)

The inventory found **~553 hardcoded status colors**. These collapse onto the **existing**
`--surface-*` tokens. The migration is a find-and-map, not a redesign:

| Intent | Raw colors found (count) | → Semantic token |
|---|---|---|
| Success | `emerald` (148), `green` (39) | `--surface-success` / `--surface-success-foreground` / `-border` |
| Warning | `amber` (154), `yellow` (8), `orange` (26) | `--surface-warning` family |
| Error / danger | `rose` (106), `red` (80) | `--surface-error` family |
| Info | `blue` (35), `cyan` (10) | `--surface-info` family |
| Neutral | `zinc` (42), `slate` (9), `gray` (8) | `--muted` / `--foreground` / `--border` |

**Rule:** a status needs exactly three tokens — `bg` (`--surface-X`), `fg`
(`--surface-X-foreground`), `border` (`--surface-X-border`). No component picks a raw shade.

### 2.3 Source/brand pills

Already tokenized (`--source-slack-*`, `--source-github-*`, …) — **keep as-is**, just verify the
backgrounds re-tint against the new warm neutrals for contrast. These are the one place
brand-specific color is allowed (they represent external products).

### 2.4 Data-viz / charts

The 5 `--chart-*` tokens are currently random vivid hues. Replace with a **clay-anchored
sequential + categorical scale** (clay → kraft → sage → slate → muted-blue) so charts feel part
of the brand. The ~121 scattered accent colors (violet/teal/purple/indigo/pink) get **deleted** —
they map to either a status token or a chart token.

---

## 3. Typography

**Today:** Geist Sans + Geist Mono (Vercel's fonts — techy, cold). **Replace** with an editorial pairing.

| Role | Font (shipped) | Variable | Where |
|---|---|---|---|
| Display / headings | **Newsreader** (editorial serif) | `--font-serif` / `font-serif` | H1–H2, empty-state headlines, page heroes |
| UI / body | **Inter** (humanist sans) | `--font-sans` / `font-sans` (default) | All functional UI, body, controls, tables |
| Mono | **Geist Mono** | `--font-mono` / `font-mono` | Code, logs, IDs, terminal surfaces |

> **D2 — fonts (RESOLVED):** Newsreader + Inter, wired in `layout.tsx` via `next/font/google`.
> Body stays sans for density; serif is display-only. Apply `font-serif` to headings —
> it is not yet the default on `h1–h3`, so headings need the class (a polish-pass task).

### Type scale (1.25 major-third, rem)

| Step | Size / line-height | Weight | Use |
|---|---|---|---|
| Display | `2.5rem / 1.1` | 480 (Fraunces) | Page hero, empty states |
| H1 | `1.75rem / 1.2` | 560 | Page titles |
| H2 | `1.375rem / 1.3` | 560 | Section heads |
| H3 | `1.125rem / 1.4` | 600 | Card titles |
| Body | `0.9375rem / 1.55` | 400 | Default text |
| Small | `0.8125rem / 1.5` | 400 | Secondary, meta |
| Caption | `0.75rem / 1.4` | 500 | Labels, pills, timestamps (use `feel-tabular` for numbers) |

---

## 4. Spacing, radius, elevation, motion

- **Spacing:** Tailwind's default 4px scale. Layout shells use `4 / 6 / 8` (16/24/32px) gutters.
  Standardize the few arbitrary `p-[...]` values onto the scale.
- **Radius:** drive everything from `--radius` (currently `0.625rem`). Allowed steps: `sm/md/lg/xl`
  via the existing `@theme` calc chain. Kill stray `rounded-[2px]`.
- **Elevation:** three tiers only — `flat` (border only), `raised` (`shadow-sm` + border),
  `overlay` (`shadow-md`, popovers/sheets). No ad-hoc shadow values.
- **Motion:** reuse `feel-lift`, `feel-press`, `feel-fade-in-up`, `feel-nav-active`,
  `feel-chevron-glide`, `feel-icon-twin`. Durations 120–200ms, eased. Respect
  `prefers-reduced-motion`. These utilities are already good — preserve them.

---

## 5. Component conventions

- **shadcn/ui** stays the primitive layer. Re-skin via tokens, don't fork components.
- Every interactive element: visible `:focus-visible` ring (`--ring` = clay), hover state, and a
  pressed state (`feel-press` or Button's built-in).
- Every list/data surface ships **four states**: loading (skeleton), empty (editorial headline +
  one action, never "No data"), error (`--surface-error`), populated.
- Buttons: `primary` = clay solid; `secondary` = muted; `ghost` = transparent; `destructive` =
  error token. One primary action per view.
- Icons: `lucide-react`, `size-4` default, `size-5` in headers. Inherit `currentColor`.

---

## 6. Migration plan (full rollout)

Sequenced so the system lands before the sweep:

1. **Foundation (DONE, sequential):** warm light+dark token set + clay + teal in `globals.css`;
   Newsreader+Inter in `layout.tsx`; forced-dark removed; `ThemeToggle` + pre-paint script;
   guardrail script (`npm run lint:tokens`) + `frontend/CLAUDE.md`.
2. **Codemod the status colors:** the ~553 status usages → semantic tokens via mechanical
   find-and-map (emerald→success, amber→warning, rose/red→error, blue/sky→info).
3. **Neutralize the gray leak:** raw neutrals (zinc/slate/gray) → `--muted`/`--foreground`/`--border`.
4. **Charts + scattered accents:** route data-viz through `--chart-*`; delete stray accents
   (violet/purple/indigo/pink) → nearest token.
5. **Per-surface polish pass:** one agent per surface, ordered by the audit scorecard worst-first,
   each fixing hierarchy / states / spacing / serif-headings against this doc.
6. **Close the guardrail:** once `lint:tokens` hits 0, flip CI to `--strict` and reset Tailwind's
   default palette in `@theme` (`--color-{red,emerald,...}-*: initial`) so raw classes stop
   resolving — direct colors become structurally impossible.

> Step 1 is sequential and human-reviewed (done). Steps 2–5 are the parallel **Sonnet workflow**,
> one agent per file/surface in isolated worktrees. Step 6 lands with the final codemod PR.

### Guardrail system (how direct colors are kept out)

- **`npm run lint:tokens`** (`scripts/check-design-tokens.mjs`) — reports every raw palette
  color / arbitrary hex by token and file. CI runs it on every frontend PR; `--max=N` ratchets
  the baseline down, `--strict` blocks once at zero. Allowlist for legit hex (canvas, token
  editor, `/login`) lives in the script.
- **`frontend/CLAUDE.md`** — every Claude/Codex agent reads it; forbids raw palette + arbitrary
  color, gives the intent→token map.
- **`globals.css @theme`** — after step 6, the only colors that exist are semantic tokens.

---

## 7. Decisions log

| ID | Decision | Status |
|---|---|---|
| D1 | Theme: full light+dark parity, **light default** + toggle | ✅ shipped |
| D2 | Fonts: **Newsreader** (display) + **Inter** (UI) + Geist Mono | ✅ shipped |
| D3 | Color: **clay** primary + **one cool teal** secondary (`--brand-accent`) | ✅ shipped |
| D4 | `/login` bespoke dark terminal theme kept as an intentional exception | ✅ allowlisted in guardrail |
