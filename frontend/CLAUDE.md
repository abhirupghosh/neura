# Neura Frontend — Agent Instructions

## Design system is law

`frontend/DESIGN.md` is the single source of truth for color, typography, spacing,
radius, elevation, and motion. **Read it before any visual or UI change.** The tokens
are implemented in `src/app/globals.css` (`@theme` + `:root`/`.dark`).

### Hard rules (enforced by `npm run lint:tokens` in CI)

1. **Never use raw Tailwind palette colors** in `className` — no `bg-emerald-500`,
   `text-zinc-600`, `border-rose-500`, etc. They bypass the token system and break
   theming. Use semantic tokens instead.
2. **Never use arbitrary color literals** — no `bg-[#fff]`, `text-[rgb(...)]`,
   `style={{ color: "#..." }}`. (Legit exceptions: SVG canvas strokes, the token
   editor, the bespoke `/login` terminal — already allowlisted in the guardrail.)
3. **Map by meaning, not by hue:**

   | Intent | Use these tokens |
   |---|---|
   | Brand / primary action | `primary`, `primary-foreground`, `ring` (clay) |
   | Cool secondary accent | `brand-accent`, `brand-accent-foreground` (teal) |
   | Link / interactive text | `interactive` (deep teal, AA-safe — `text-interactive`) |
   | Success | `surface-success` / `-foreground` / `-border` |
   | Warning | `surface-warning` / `-foreground` / `-border` |
   | Error / danger | `surface-error` / `-foreground` / `-border`, or `destructive` |
   | Info | `surface-info` / `-foreground` / `-border` |
   | Neutral text/fills/lines | `foreground`, `muted-foreground`, `muted`, `border`, `card` |
   | External source pills | `source-{github,linear,slack,...}-{bg,fg}` |
   | Charts / data-viz | `chart-1..5` (clay → teal → sage → kraft → warm-gray) |

4. **Type:** display/headings use the serif (`font-serif`, Newsreader); all functional
   UI/body uses the sans (`font-sans`, Inter, the default); code uses `font-mono`.
5. **Theme:** light is default (warm ivory), dark is available. Never hard-code a
   single theme's colors; always go through tokens so both themes resolve. Don't add
   `className="dark"` anywhere — the theme is controlled by `ThemeToggle` + the
   pre-paint script in `layout.tsx`.
6. **Reuse the `feel-*` motion utilities** in `globals.css`; never `transition: all`.

Before finishing UI work, run `npm run lint:tokens`. The count must not increase.
