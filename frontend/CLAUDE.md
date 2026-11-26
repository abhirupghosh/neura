# Neura Frontend — Agent Instructions

## Design system is law

`frontend/DESIGN.md` is the single source of truth for color, typography, spacing,
radius, elevation, and motion. **Read it before any visual or UI change.** Tokens are
vendored in `src/app/neura-tokens.css` and bridged in `src/app/globals.css`
(`@theme` + `:root`/`.dark`). The look matches the Neura product app (greyscale,
Ronzino, Geist, IBM Plex Mono). Do not pull in marketing-site orchid or lattice.

### Hard rules (enforced by `npm run lint:tokens` in CI)

1. **Never use raw Tailwind palette colors** in `className` — no `bg-emerald-500`,
   `text-zinc-600`, `border-rose-500`, etc. They bypass the token system and break
   theming. Use semantic tokens instead.
2. **Never use arbitrary color literals** — no `bg-[#fff]`, `text-[rgb(...)]`,
   `style={{ color: "#..." }}`. The token-script allowlist is only the bespoke
   `/login` terminal.
3. **Map by meaning, not by hue:**

   | Intent | Use these tokens |
   |---|---|
   | Filled action | `button-cta-bg` / `button-cta-fg` (ink `#2c2c2c` in light; light fill in dark) |
   | shadcn primary | `primary`, `primary-foreground`, `ring` |
   | Link / danger text | `text-link` / `text-danger` (one red; utility `text-text-link`) |
   | Success | `surface-success` / `-foreground` / `-border` |
   | Warning | `surface-warning` / `-foreground` / `-border` |
   | Error / danger surface | `surface-error` / `-foreground` / `-border`, or `destructive` |
   | Info | `surface-info` / `-foreground` / `-border` |
   | Neutral text/fills/lines | `foreground`, `muted-foreground`, `muted`, `border`, `card` |
   | Hover / selected / field | `bg-hover`, `bg-selected`, `bg-field-area` |
   | External source pills | `source-{github,linear,slack,...}-{bg,fg}` |
   | Charts / data-viz | `chart-1..5` (grey ramp). People on one chart: `chart-person-1..6` |

4. **Type:** headings use Ronzino at weight 400 (`font-heading` / `h1`–`h6`). UI and
   body use Geist (`font-sans`, the default). Code, IDs, and labels use IBM Plex Mono
   (`font-mono`). The `--text-*` ladder follows the product `--fx-*` foundations.
   Muted text stays `oklch(0.45)` so it clears WCAG AA; do not copy the product's
   `0.556`.
5. **Theme:** light greyscale is the default; dark is available and inverts the CTA
   to a light fill. Never hard-code one theme's colors. Don't add `className="dark"`
   anywhere — `ThemeToggle` and the pre-paint script in `layout.tsx` own the class.
6. **Reuse the `feel-*` motion utilities** in `globals.css`; never `transition: all`.

Before finishing UI work, run `npm run lint:tokens` and `npm run lint`. `lint:tokens` fails on raw colors. `@shadcn/lint` errors on `no-raw-colors`, `no-restyle` (layout only, plus the frame and text-slot contracts in `eslint.config.mjs`), `no-arbitrary-values` (layout only), `no-inline-styles`, `no-unknown-classes`, and `require-static-classes`. `src/components/ui/**` may style itself; raw colors and inline styles stay banned there.

## UI behavior

Interactive controls in `src/components/ui` sit on UI SDK (`@ui-sdk/react`) where
they have been moved off Base UI: button, input, textarea, checkbox, and switch.
Before changing those, read `node_modules/@ui-sdk/react/docs/llms.txt`. The page
bridge is `src/lib/ui-agent.ts` (`window.agent` in the browser). A control an
agent must not run alone gets `data-agent-confirm`. Password fields are already
secret. Popup primitives (dialog, menu, select, tabs) still use Base UI.
