# Phase 6 E2E report — design-system Code + Shotgun tabs

Branch: `worktree-squishy-marinating-yao`
Run ID: `20260516032838`
Artifacts: `/tmp/neura-e2e/20260516032838/`

## TL;DR

End-to-end verification of the new design-system Code and Shotgun tabs
on this branch:

- 12 / 12 vitest component tests for the new tabs pass.
- 4 / 4 Tier A Playwright tests (frontend mounts the new tabs, existing
  Inspector still works) pass against a frontend on this branch +
  backend on this branch + a real seeded design-system Postgres.
- 1 / 1 Tier B Code Playwright test (save v1 → save v2 → restore v1)
  passes end-to-end (frontend → proxy → backend → asyncpg → block_code
  table). Persistence verified in Postgres: two `block_code` rows
  exist, v2 marked `is_current = true`, attribution stamped to the
  ephemeral test user.
- 5 PNG screenshots captured in a real Chromium browser session
  showing the Inspector with the new tabs wired in, the Code tab with
  v2 source loaded, the Code editor open, the Shotgun tab empty
  state, and the Shotgun Launch dialog populated.

Tier B Shotgun (real OpenAI image generation) was **not** executed:
the local `.env` had `OPENAI_API_KEY` unset, and the engine has no
stub path. The spec is checked in and gated by
`E2E_BACKEND_HAS_NEW_ROUTES=1`; the runbook documents how to flip the
key on and re-run with `count <= 2` to keep cost negligible.

## Environment

| Layer | Where it ran | Branch / version |
|---|---|---|
| Frontend | `http://localhost:7894` | This branch (Next.js 16.1.6, Turbopack) |
| Backend (neura-api) | `http://127.0.0.1:7896` | This branch (FastAPI + uvicorn) |
| MySQL (Neura) | `localhost:3307`, db `neura` | Shared local dev instance |
| Postgres (design-system) | `localhost:5432`, db `neura_design_system` | Provisioned for this run |
| API auth token | `phase6e2etoken` | Shared between frontend + backend |
| Test user | `phase6-…@abhirupghosh.com` ephemeral, signed up via Better Auth | Unique per-run timestamp |

Production neura-api at `https://api.neura.abhirupghosh.com` was confirmed
to **not** carry the new routes yet (`GET /api/design-system/components/button/code`
returns `404`). That is why the documented "local frontend ↔ production
backend" harness from `docs/agent-e2e-testing.md` could not be used
as-is; we stood up a local backend on this branch instead.

## What was tested and what passed

### Backend smoke (cURL against the branch backend)

```
GET  /health                                                 → 200
GET  /api/design-system/components            (Bearer)       → 1 row (button)
GET  /api/design-system/components/button     (Bearer)       → button object
GET  /api/design-system/components/button/code (Bearer)      → [] (then [..] after save)
```

### Vitest component tests (no browser, JSDOM)

```
src/components/design-system/inspector/__tests__/code-tab.test.tsx     6/6
src/components/design-system/inspector/__tests__/shotgun-tab.test.tsx  6/6
                                                              Total: 12/12
```

These cover empty state, single-row view, language switch, version
history selection, save-flow PUT body, 403 shared-token surface, and
the equivalent Shotgun tab states.

### Tier A Playwright — frontend wire-up, no writes

Spec: `frontend/e2e/design-system-inspector-code-shotgun.spec.ts`
(test.describe "Inspector — Code + Shotgun tabs (Tier A)")

```
✓ Inspector mounts the new Code and Shotgun tab triggers   (4.0s)
✓ Code tab renders without crashing the Inspector          (2.2s)
✓ Shotgun tab renders without crashing the Inspector       (2.1s)
✓ Existing Inspector tabs still work (no regression)       (2.4s)
                                                4 passed (11.5s)
```

This is the regression bar: every existing Inspector tab still
renders, and the two new tabs are wired into the rail.

### Tier B Code Playwright — real CRUD round-trip

```
✓ save v1 → save v2 → restore v1 round-trip                (2.8s)
                                                1 passed (3.6s)
```

Post-test Postgres inspection:

```
 version | language  | is_current | source_preview                | created_by
---------+-----------+------------+-------------------------------+----------------------------------
       1 | react_tsx | f          | export const Button = () => …| phase6-1778903390367@abhirupghosh.com
       2 | react_tsx | t          | export const Button = ({ … })| phase6-1778903390367@abhirupghosh.com
```

End-to-end persistence verified: per-user attribution from the Better
Auth session, the append-only versioning chain (v1 stays as
`is_current=false`, v2 is `true`), and the restore path that mounts
the older row in viewer mode with a "Restore as current" CTA visible.

### Screenshots (real Chromium against the branch frontend)

Captured by `frontend/e2e/design-system-screenshots.spec.ts` —
checked-in alongside the Tier A/B spec so future operators can
regenerate these in one command.

| File | What it proves |
|---|---|
| `01-inspector-loaded.png` | Inspector mounts on this branch; the rail shows Prose · Tokens · **Code** · **Shotgun** · Refs · Revisions · Prototypes. |
| `02-code-tab.png` | Code tab active, language dropdown shows "React (.tsx)", version dropdown shows "v2 (current) — May 16, 2026, 03:49 AM", viewer shows the source persisted by Tier B Code, footer attributes it to the ephemeral test user. |
| `03-code-editor-open.png` | Edit mode open, monospace textarea editable, status dropdown showing the `block_status` enum values. |
| `04-shotgun-tab.png` | Shotgun tab active, empty state ("No prototype runs yet"), "Launch shotgun" CTA. |
| `05-shotgun-launch-dialog.png` | Launch dialog open: Variant Count (1-12), Focus Prompt (optional), Image Size selector (1024x1024 / 1024x1536 / 1536x1024), Cancel / Launch buttons. |

All files live under `/tmp/neura-e2e/20260516032838/screenshots/`.

Two H.264 MP4 videos were rendered from Playwright's recordings:

- `/tmp/neura-e2e/20260516032838/phase6-screenshots.mp4` — the
  end-to-end flow that captured the screenshots (sign-up → Inspector
  → Code tab → editor → Shotgun tab → launch dialog).
- `/tmp/neura-e2e/20260516032838/phase6-tierB-code.mp4` — the Code
  tab save-v1 / save-v2 / restore-v1 round-trip.

Per-test WebM source recordings live under
`/tmp/neura-e2e/20260516032838/{tierA,tierB-code,screenshots-output}/`.

## What did NOT run, and why

### Tier B Shotgun — live OpenAI image generation

Skipped. Reasons:

- `OPENAI_API_KEY` is empty in this worktree's `.env`.
- The shotgun engine (`src/neura/design_system/shotgun/engine.py`)
  has no stub or in-memory mode — image generation goes through
  `OpenAIImageClient` against `gpt-image-2-2026-04-21`.
- Launching with no key still creates a `prototype_runs` row, but the
  background task moves it to `status='failed'`. That isn't
  meaningful evidence of the feature, and the cost guardrail
  ("count <= 2") doesn't matter if the call never succeeds.

To re-run, set `OPENAI_API_KEY` and re-execute the Tier B Shotgun
block in `tests/e2e/design_system_code_and_shotgun.md` (the run plan
explicitly forbids `count > 2` in CI to keep cost negligible).

### MCP tools end-to-end

The 5 new MCP tools (`get_block_code`, `list_block_code_history`,
`save_block_code`, plus the 2 shotgun tools) are covered by 12 unit
+ writer tests under `tests/design_system/test_block_code_mcp.py` and
`tests/design_system/test_shotgun_mcp.py`. They were not exercised
through a real MCP client in this run because the higher-leverage
artifact for Phase 6 was visual evidence of the user-facing tabs.

### Production deploy verification

Production neura-api does not yet carry the migrations. Once this PR
merges and Railway redeploys, the same spec can run against
`https://neura.abhirupghosh.com` by setting `E2E_BASE_URL=https://neura.abhirupghosh.com`
and `E2E_BACKEND_HAS_NEW_ROUTES=1`. The Better Auth sign-up flow in
the spec already routes through production-compatible forwarded
headers.

## Re-run cheat sheet

Full bring-up and test invocation lives in
`tests/e2e/design_system_code_and_shotgun.md`. One-liner once the
environment is up:

```bash
cd frontend
E2E_BASE_URL=http://localhost:7894 \
  E2E_BACKEND_HAS_NEW_ROUTES=1 \
  E2E_OUTPUT_DIR=/tmp/neura-e2e/$(date -u +%Y%m%d%H%M%S) \
  npx playwright test \
    design-system-inspector-code-shotgun.spec.ts \
    design-system-screenshots.spec.ts \
    --project=chromium --reporter=list
```

## Linear comment payload

> **Phase 6 E2E**: design-system Code + Shotgun tabs verified end-to-end
> against a backend on this branch (`worktree-squishy-marinating-yao`)
> with a freshly provisioned design-system Postgres (`neura_design_system`
> on local 5432) and migrations 007/008 applied.
>
> **Passed end-to-end (frontend → proxy → backend → Postgres):**
>
> - Inspector mounts both new tabs without regressing existing tabs
>   (4/4 Tier A Playwright tests, real Chromium).
> - Code tab save flow: v1 → v2 → restore v1 round-trip (1/1 Tier B);
>   verified in `block_code` table — append-only, `is_current` flipped
>   correctly, per-user attribution stamped from the Better Auth
>   session.
> - 5 PNG screenshots captured under
>   `/tmp/neura-e2e/20260516032838/screenshots/` showing: Inspector
>   loaded with new tab triggers, Code tab with persisted v2 source,
>   editor open, Shotgun empty state, Shotgun launch dialog populated
>   with count/focus/image-size controls.
> - 12/12 vitest component tests for `<CodeTab>` and `<ShotgunTab>`
>   pass.
>
> **Not exercised live:** Shotgun OpenAI image generation
> (`gpt-image-2-2026-04-21`) — local `OPENAI_API_KEY` was unset, and
> the engine has no stub mode. The Tier B Shotgun spec and its DB
> assertions are checked in and gated by `E2E_BACKEND_HAS_NEW_ROUTES=1`;
> re-run with a real key (`count <= 2` enforced by the spec) once the
> PR ships to staging. Production neura-api currently 404s the new
> routes, so the documented "local FE ↔ prod BE" harness only becomes
> viable after this PR's migration runs in Railway.
>
> Spec: `frontend/e2e/design-system-inspector-code-shotgun.spec.ts`
> Re-run plan: `tests/e2e/design_system_code_and_shotgun.md`
> Full report: `tests/e2e/design_system_code_and_shotgun_REPORT.md`
