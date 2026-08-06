# `frontend/scripts/`

Build-time and ops scripts for the Neura frontend. None of these run as part
of `next dev` or `next build` — they're all explicit `npm run …` targets,
because build-time database connections are too brittle to gate on.

| Script | npm target | What it does |
| --- | --- | --- |
| `sync-design-tokens.ts` | `npm run sync-design-tokens` | Pulls every approved row out of `design_tokens` in the design-system Postgres schema and renders `src/styles/tokens.generated.css` + `src/styles/tokens.generated.json`. See below. |

## `sync-design-tokens.ts` — design-token sync pipeline

**Purpose.** Bake canonical design tokens from the `design_system` Postgres
schema into CSS variables + a Tailwind v4 `@theme inline` block that the
frontend imports automatically. Neura no longer hosts a design-system product
UI/API/MCP — this script is the remaining consumer of
`DESIGN_SYSTEM_DATABASE_URL` inside this repo (alongside the external dss
freeze pipeline).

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
DESIGN_SYSTEM_DATABASE_URL=postgresql://design_system_reader:…@…:5432/neura
```

Use the read-only `design_system_reader` role. The script only ever issues
`SELECT`s.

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
- `frontend/src/styles/tokens.generated.json` — flat manifest of token rows.

**Behaviour matrix.**

| State | What you get | Exit code |
| --- | --- | --- |
| `DESIGN_SYSTEM_DATABASE_URL` unset | Empty stub CSS + `[]` JSON. Logs a hint to set the env var. | 0 |
| Connection fails | Empty stub CSS + `[]` JSON. Logs the error. Build never blocked. | 0 |
| Table is empty | Empty stub CSS + `[]` JSON. | 0 |
| Table has rows but a single row is malformed | That row is logged to stderr and skipped; all other rows are emitted. | 0 |
| Table populated | Full CSS + JSON, summary line on stdout. | 0 |

**Testing.**

```bash
cd frontend
npm run test:scripts
```

Tests use the built-in Node `node:test` runner (no vitest/jest dep) and
cover CLI end-to-end behaviour plus per-family conversion contracts.

**What NOT to do.**

- Don't wire this into `npm run dev` or `npm run build`. Build-time DB
  connections are flaky.
- Don't commit credentials in `frontend/.env.local`. That file is tracked
  in git — credentials must live in the root `.env.local`.
- Don't hand-edit `tokens.generated.css` or `tokens.generated.json`. They
  are regenerated on every sync and any manual changes will be lost.
