# Neura Design System

The Neura frontend follows the Neura product app: a greyscale chrome, Ronzino for
headings, Geist for UI text, and IBM Plex Mono for code. Tokens are vendored in
`src/app/neura-tokens.css` and bridged into Tailwind in `src/app/globals.css`.
Neura does not depend on the `@abhirupghosh/ui` package.

Marketing-site treatments (orchid link colors, lattice, fluid display-3xl type)
stay out of product chrome.

---

## 1. Brand

| Principle | What it means in product UI |
|---|---|
| **Greyscale chrome** | Surfaces, text, and primary actions are neutral. Color is for status and external sources. |
| **One ink** | Light-mode text and the filled CTA share `#2c2c2c`. |
| **Quiet type** | Headings are Ronzino at weight 400. Body is Geist. Labels are IBM Plex Mono at 500. |
| **Quiet motion** | Short, eased, purposeful. Reuse the `feel-*` utilities. Never `transition: all`. |

Light is the default. Dark is class-driven (`.dark`), toggled by `ThemeToggle` and
applied before first paint in `layout.tsx`.

---

## 2. Color

Components use semantic tokens. `npm run lint:tokens` rejects raw Tailwind palette
colors and arbitrary hex in `className`.

### 2.1 Ink, surfaces, CTA

| Token | Light | Dark | Use |
|---|---|---|---|
| `--foreground` | `#2c2c2c` | `oklch(0.985 0 0)` | Primary text. Same ink as the light CTA fill. |
| `--muted-foreground` | `oklch(0.45 0 0)` | `oklch(0.708 0 0)` | Secondary text. Kept darker than the product's `0.556` so it clears WCAG AA on `#f5f5f5`. |
| `--background` / `--bg-canvas` | white / `oklch(0.97 0 0)` | near-black canvas | Page field |
| `--bg-surface` | white | `oklch(0.205 0 0)` | Cards |
| `--bg-hover` | `#f5f5f5` on surface, `#ebebeb` on canvas | `#262626` | Hover wash (`bg-bg-hover`) |
| `--bg-selected` | `#d1d1d1` | `#333` | Selected row or cell (`bg-bg-selected`) |
| `--bg-field-area` | `transparent` | `color-mix(in oklab, var(--input) 30%, transparent)` | Inputs and textareas (`bg-bg-field-area`) |
| `--button-cta-bg` | `#2c2c2c` | `#e5e5e5` | Filled button. Dark mode inverts to a light fill. |
| `--button-cta-fg` | `#fafafa` | `#171717` | Label on the filled button. Flips with the fill. |
| `--primary` | `oklch(0.205 0 0)` | `oklch(0.922 0 0)` | shadcn primary. Separate from the CTA ink. |

Hover steps on the light CTA are `#484848` then `#5d5d5d`. On the dark-mode light
fill they are `#cecece` then `#b7b7b7`.

`--logo-mark-opacity` (`0.65` / `0.85`) and `--logo-mark-filter` (`none` /
`invert(1)`) are for a solid black logo asset, via the `.logo-mark` class. The
currentColor wordmark does not use them.

### 2.2 Status, sources, charts

Status uses `--surface-{success,warning,error,info}` plus `-foreground` and `-border`.
Dark-mode status surfaces are overridden in `globals.css` because the vendored
`.dark` block still repeats the light values.

External products use `--source-{github,linear,slack,...}-{bg,fg}`.

`--chart-1..5` is a grey ramp. People on one chart use `--chart-person-1..6`
(warm, teal, sage, slate, kraft, plum). Activity heatmaps use a neutral grey ramp,
not a brand hue.

Links use `--text-danger` (`#c41e1e` / `#ff7a7a`), the same red as destructive text.
The utility is `text-text-link`.

---

## 3. Typography

| Role | Face | Token |
|---|---|---|
| Headings | Ronzino, weight 400 | `--font-display` / `font-heading`. `h1`–`h6` set this in the base layer. |
| UI / body | Geist | `--font-sans` / `font-sans` |
| Code, IDs, labels | IBM Plex Mono | `--font-mono` / `font-mono` |

Ronzino Regular and IBM Plex Mono 400/500 are preloaded from `public/fonts/`.
Ronzino is SIL OFL (Collletttivo). IBM Plex Mono is SIL OFL (IBM).

The `--text-*` ladder points at the product `--fx-*` foundations in
`neura-tokens.css`. Sizes are the fixed app values, not the marketing fluid
clamps.

| Step | Size / line-height | Tracking | Weight | Foundation |
|---|---|---|---|---|
| Display | 48px / 1 | -0.04em | 400 | `--fx-display-*` |
| H1 | 36px / 1 | -0.04em | 400 | `--fx-headline-*` |
| H2 | 29px / 1.05 | -0.04em | 400 | `--fx-h2-*` |
| H3 | 24px / 1 | -0.02em | 400 | `--fx-title-*` |
| H4 | 20px / 1.3 | -0.02em | 400 | `--fx-ui-h4-*` |
| H5 | 18px / 1.1 | -0.03em | 400 | `--fx-label-lg-*` |
| H6 | 16px / 1.4 | 0 | 400 | `--fx-ui-h6-*` |
| Body | 16px / 1.6 | 0.005em | 400 | `--fx-ui-body-*` |
| Body small | 14px / 1.5 | 0.015em | 400 | `--fx-ui-body-sm-*` |
| Label | 14px / 1.4 | 0.02em | 500 | `--fx-ui-label-*` |
| Caption | 12px / 1.4 | 0.015em | 400 | `--fx-ui-caption-*` |
| Overline | 11px / 1.4 | 0.08em | 400 | `--fx-ui-overline-*` |

`--text-body-lg` (18px) is a Neura extension. The product foundations have no
body-large role.

---

## 4. Spacing, radius, elevation, motion

- **Spacing:** Tailwind's 4px scale. Layout shells use `4 / 6 / 8` (16/24/32px).
- **Radius:** `--radius` is `0.625rem`. Steps `sm` through `4xl` are the `@theme` calc chain.
- **Elevation:** flat (border), raised (`shadow-sm` + border), overlay (`shadow-md` for popovers and sheets).
- **Motion:** `feel-lift`, `feel-press`, `feel-fade-in-up`, `feel-nav-active`,
  `feel-chevron-glide`. Durations 120–200ms. Respect `prefers-reduced-motion`.

---

## 5. Components

- Primitives are the vendored shadcn / Base UI components in `src/components/ui`.
- Every control has a visible `:focus-visible` ring (`--ring`), a hover state, and a pressed state.
- Lists ship loading (skeleton), empty, error (`--surface-error`), and populated states.
- Buttons: `default` / `cta` use the ink fill (light in dark mode); `secondary` is a grey wash;
  `ghost` is transparent; `destructive` uses the danger tone. One primary action per view.
- Inputs and textareas use `bg-bg-field-area`.
- Icons: `lucide-react`, `size-4` by default, `size-5` in headers. They inherit `currentColor`.

---

## 6. Guardrails

- `npm run lint:tokens` (`scripts/check-design-tokens.mjs --strict`) fails on raw palette
  colors and arbitrary hex. The allowlist covers the bespoke `/login` terminal.
- `@shadcn/lint` errors, all of them: `no-raw-colors` (including raw SVG `fill` and
  `stroke`), `no-restyle`, `no-arbitrary-values`, `no-inline-styles`,
  `no-unknown-classes`, and `require-static-classes`.
- Callers may pass layout classes (placement, visibility, width, height). Spacing,
  type, shape, color, and motion stay on the component. Frames (`Sheet`, `Dialog`,
  `Drawer`, `Card`, `Popover`, `Tabs`, `ScrollArea`, `Collapsible`, `EmptyState`)
  may also set spacing and shape (the frame around the content). Titles,
  descriptions, and table header or body cells may also set typography and
  spacing. `Button` may take `feel-press`, `feel-hit`, and `feel-lift`.
  `Badge` may take `feel-tabular`. `Avatar` may take `feel-image-outline`.
  Spacing on a closed control is a size: Button `tight` (h-6, px-1.5) and
  `inline` (h-7, px-0), Badge `snug` (px-1.5), Input `flush` (h-10, px-0).
  Badge `outline-muted` is the dark-surface chip. Badge `quiet` is muted
  ink on a hairline border.
- Dense type that is only a size: `text-2xs` 11px, `text-3xs` 10px, `text-4xs` 9px,
  `text-5xs` 8px. Do not use `text-overline` for that; it also sets tracking.
- `src/components/ui/**` styles itself (`no-restyle`, `no-arbitrary-values`, and
  `require-static-classes` are off). Raw colors and inline styles stay banned.
- `frontend/CLAUDE.md` is the agent-facing map from intent to token.
- Do not add orchid, lattice, or other marketing-site color into app chrome.
