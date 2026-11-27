# Neura Design System

The Neura frontend uses Theme 1: cool gray surfaces, a blue wash on the selected
rail, and an orange primary. Source Serif 4 is for headings, Inter for UI text,
and JetBrains Mono for code. Tokens are vendored in `src/app/neura-tokens.css`
and bridged into Tailwind in `src/app/globals.css`. Neura does not depend on the
`@abhirupghosh/ui` package.

Marketing-site treatments (orchid link colors, lattice, fluid display-3xl type)
stay out of product chrome.

---

## 1. Brand

| Principle | What it means in product UI |
|---|---|
| **Quiet surfaces** | Page, cards, and type stay cool gray. Color is the orange primary, the blue selected wash, status, and charts. |
| **One primary** | The filled action, the focus ring, links, and the active tab use `--primary`. Dark mode keeps the same orange. |
| **Quiet type** | Headings are Source Serif 4 at weight 400. Body is Inter. Labels and code are JetBrains Mono. |
| **Quiet motion** | Short, eased, purposeful. Reuse the `feel-*` utilities. Never `transition: all`. |

Light is the default. Dark is class-driven (`.dark`), chosen in the account menu
and applied before first paint in `layout.tsx`.

---

## 2. Color

Components use semantic tokens. `npm run lint:tokens` rejects raw Tailwind palette
colors and arbitrary hex in `className`.

### 2.1 Ink, surfaces, CTA

| Token | Light | Dark | Use |
|---|---|---|---|
| `--foreground` | `oklch(0.2809 0 0)` | `oklch(0.9189 0 0)` | Primary text. |
| `--muted-foreground` | `oklch(0.4999 0.0154 251.68)` | `oklch(0.6993 0 0)` | Secondary text. |
| `--background` / `--bg-canvas` | `oklch(0.9846 0.0017 247.84)` | `oklch(0.2188 0.0148 248.51)` | Page field |
| `--bg-surface` / `--card` | white | `oklch(0.2617 0.0197 254.84)` | Cards |
| `--bg-hover` / `--sidebar-accent` | `oklch(0.9204 0.0203 238.68)` | `oklch(0.3206 0.0396 254.68)` | Hover and the selected rail |
| `--primary` / `--button-cta-bg` | `oklch(0.6802 0.1902 32)` | same orange | Filled button, links, focus ring. Label is white. |
| `--secondary` | `oklch(0.9394 0.0046 258.33)` | `oklch(0.2988 0.0207 257.27)` | Secondary button fill |

Hover and press on the filled button mix the orange toward black. They do not invert in dark mode.

`--logo-mark-opacity` (`0.65` / `0.85`) and `--logo-mark-filter` (`none` /
`invert(1)`) are for a solid black logo asset, via the `.logo-mark` class. The
currentColor wordmark does not use them.

### 2.2 Status, sources, charts

Status uses `--surface-{success,warning,error,info}` plus `-foreground` and `-border`.
Dark-mode status surfaces are overridden in `globals.css` because the vendored
`.dark` block still repeats the light values.

External products use `--source-{github,linear,slack,...}-{bg,fg}`.

`--chart-1..5` is the theme ramp: blue, orange, green, yellow, purple. People on
one chart use `--chart-person-1..5` (those same stops) and `--chart-person-6`.

Links use `--link` (utility `text-text-link`): a darker orange in light mode so
small text clears 4.5:1, and the brighter primary orange in dark mode. Danger
text stays `--text-danger`. The filled button stays the brighter primary.

---

## 3. Typography

| Role | Face | Token |
|---|---|---|
| Headings | Source Serif 4, weight 400 | `--font-display` / `font-heading`. `h1`–`h6` set this in the base layer. |
| UI / body | Inter | `--font-sans` / `font-sans` |
| Code, IDs, labels | JetBrains Mono | `--font-mono` / `font-mono` |

The three faces load through `next/font` in `src/app/layout.tsx`.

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
  The sidebar's bordered rows and the wordmark sit 16px from the rail. Section
  labels share that edge. The nav icon sits 8px inside the row, and the label
  starts one icon plus an 8px gap after the icon.
  The sidebar mark is wider than the nav icon, so the word Neura starts after
  the mark, not on the nav label line. The account avatar is wider than that
  icon, so the name and email start after the avatar. On the sign-in form the
  mark is larger again, and the word sits after it, inside the form's 32px
  padding. A facet rail beside a list is its own column. A trailing page
  action, such as Open as table, sits on the row's end, not on the title's
  lead line. A description under the title wraps with the words. Its last
  line does not stretch to the row's end. Diff and code ink keep their own
  indent. They are not the container's text line.
- **Radius:** `--radius` is `0.75rem`. Steps `sm` through `4xl` are the `@theme` calc chain.
- **Elevation:** flat (border), raised (`shadow-sm` + border), overlay (`shadow-md` for popovers and sheets).
- **Motion:** `feel-lift`, `feel-press`, `feel-fade-in-up`, `feel-nav-active`,
  `feel-chevron-glide`. Durations 120–200ms. Respect `prefers-reduced-motion`.

---

## 5. Components

- Primitives are the vendored shadcn / Base UI components in `src/components/ui`.
- Every control has a visible `:focus-visible` ring (`--ring`), a hover state, and a pressed state.
- Lists ship loading (skeleton), empty, error (`--surface-error`), and populated states.
- Buttons: `default` / `cta` use the orange primary (same in dark mode); `secondary` is the theme secondary fill;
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
