# `frontend/scripts/`

Build-time and ops scripts for the Neura frontend. None of these run as part
of `next dev` or `next build` — they're all explicit `npm run …` targets,
because build-time database connections are too brittle to gate on.

| Script | npm target | What it does |
| --- | --- | --- |
| `parse-schema-docs.ts` | `npm run build:schema-docs` | Parses the canonical `design_system_schema_v2.md` into `src/lib/design-system/schema-docs.json` for the frontend table viewer. Reads from the sibling `design-system-schema` repo or the path in `DESIGN_SYSTEM_SCHEMA_MD`. |
| `sync-design-tokens.ts` | `npm run sync-design-tokens` | Pulls every approved row out of `design_tokens` in the design-system Postgres DB and renders `src/styles/tokens.generated.css` + `src/styles/tokens.generated.json`. See below. |

## `sync-design-tokens.ts` — design-token sync pipeline

**Purpose.** Neura eats its own dogfood: the design tokens that Neura *exposes
to other agents* (via `/design-system/tokens/*`) are the same tokens Neura's
own UI consumes. This script is the bridge — it takes the canonical token
rows from Postgres and bakes them into CSS variables + a Tailwind v4
`@theme inline` block that the rest of the frontend imports automatically.

**When to run.**

- After tokens are seeded or updated in the design-system DB.
- As part of CI before `next build` (not wired today — manual until tokens
  land in production).
- Locally any time you want to refresh your `tokens.generated.css` to match
  the live DB state.

**Environment.** The script reads from `DESIGN_SYSTEM_DATABASE_URL`. Put this
in the **root** `.env.local` (gitignored), NOT in `frontend/.env.local`
(which is checked into git and must not hold credentials):

```bash
# In /path/to/neura/.env.local
DESIGN_SYSTEM_DATABASE_URL=postgresql://design_system_reader:…@…:5432/design_system
```

Use the read-only `design_system_reader` role per
[`docs/AGENT_DB_GUIDE.md`](../../../design-system-schema/docs/AGENT_DB_GUIDE.md).
The script only ever issues `SELECT`s.

Load the env and run:

```bash
cd frontend
set -a && source ../.env.local && set +a
npm run sync-design-tokens
```

**Outputs.**

- `frontend/src/styles/tokens.generated.css` — CSS custom properties grouped
  by family on `:root`. Also contains a `@theme inline { … }` block that
  maps color/spacing/radius/shadow vars to Tailwind v4 theme keys so designers
  can write `bg-accent-primary`, `text-foreground`, etc. without restating
  the var name. Imported from `src/app/globals.css`.
- `frontend/src/styles/tokens.generated.json` — flat manifest read by
  `useTokensByFamily` / `useTokenFamilies` as a build-time fallback when the
  live API returns empty.

**Behaviour matrix.**

| State | What you get | Exit code |
| --- | --- | --- |
| `DESIGN_SYSTEM_DATABASE_URL` unset | Empty stub CSS + `[]` JSON. Logs a hint to set the env var. | 0 |
| Connection fails | Empty stub CSS + `[]` JSON. Logs the error. Build never blocked. | 0 |
| Table is empty (production today) | Empty stub CSS + `[]` JSON. | 0 |
| Table has rows but a single row is malformed | That row is logged to stderr and skipped; all other rows are emitted. | 0 |
| Table populated | Full CSS + JSON, summary line on stdout. | 0 |

**Per-family value-shape contract.** Each of the 10 token families has a
documented JSON shape (see the source file header and `__tests__/`). The
production color shape is OKLCH (`{l, c, h, a, hex_fallback}`) rendered as
`oklch(L C H / A)`; the script also tolerates the legacy `{hex, rgb, hsl}`
shape from the schema doc for forward compatibility.

**Testing.**

```bash
cd frontend
npm run test:scripts
```

Tests use the built-in Node `node:test` runner (no vitest/jest dep) and
cover CLI end-to-end behaviour plus per-family conversion contracts.

**What NOT to do.**

- Don't wire this into `npm run dev` or `npm run build`. Build-time DB
  connections are flaky and we removed `build:schema-docs` from those
  targets for exactly the same reason.
- Don't commit credentials in `frontend/.env.local`. That file is tracked
  in git — credentials must live in the root `.env.local`.
- Don't hand-edit `tokens.generated.css` or `tokens.generated.json`. They
  are regenerated on every sync and any manual changes will be lost.
