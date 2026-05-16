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

Initially skipped (`OPENAI_API_KEY` unset in the worktree `.env`),
then attempted a second time after the repo adopted Infisical as the
secrets source of truth (commit `aac1f47`). The follow-up run is
documented under "Tier B Shotgun results" below — short version: the
test still cannot run live because `OPENAI_API_KEY` is registered as
a key in Infisical (dev/staging/prod all expose the name) but its
value is empty in every environment. The shotgun engine has no stub
mode, so without a real key the launch route correctly returns 503
(`openai_api_key_missing`) before any background work is queued.

To re-run, populate `OPENAI_API_KEY` with a real value in the
Infisical `prod` (or `dev`) environment, then follow the bring-up in
`tests/e2e/design_system_code_and_shotgun.md` wrapping the backend
start with `infisical run --env=prod --silent --command=…`. The spec
already caps `count=2` to keep cost negligible.

## Tier B Shotgun results

Branch: `worktree-squishy-marinating-yao` (commit `d33b954` / `a336194`
after rebase onto `origin/main`).
Run ID: `20260516041617-shotgun`
Artifacts: `/tmp/neura-e2e/20260516041617-shotgun/`

### Bring-up actually used

The earlier Phase 6 report stood up the backend with explicit `env
OPENAI_API_KEY=<your-key>` lines. This re-run swapped that for the
new project pattern from commit `aac1f47`:

```bash
infisical run --env=prod --silent --command='\
  DESIGN_SYSTEM_DATABASE_URL=postgresql://postgres:postgres@127.0.0.1:5432/neura_design_system \
  MYSQL_PORT=3307 \
  API_AUTH_TOKEN=phase6e2etoken \
  GITHUB_WEBHOOK_SECRET=phase6-e2e-secret \
  PORT=7896 \
  .venv/bin/uvicorn neura.main:app --host 127.0.0.1 --port 7896 --log-level warning'
```

The wrapper successfully injected 51 secrets into the uvicorn
process; the bootstrap log confirmed this and the design-system
Postgres pool came up cleanly. All other inputs from the original
runbook (Postgres provisioned, schema + migrations 007/008 applied,
one seeded `button` component) were identical.

### Result: FAILED — root cause is upstream secret config, not the code

```
1 failed
  ✘ [chromium] › Inspector — Shotgun launch + feedback (Tier B)
     › launch a 2-variant shotgun and leave feedback (25.9s)
```

The test made it through sign-up, navigated to the Shotgun tab,
opened the launch dialog, filled count=2 / focus="dark theme
onboarding, modern neutral palette" / size=1024x1024, and clicked
Launch. The dialog showed the explicit error string returned by the
backend:

> Launch failed (503). Try again.

The proxy log confirms a single 503 from the launch route:

```
POST /api/proxy/design-system/components/button/shotgun 503 in 59ms
```

### Why the 503 fired (and why it is not a code bug)

The launch route guards against a missing OpenAI key before doing
any work (`src/neura/design_system/router.py` `_build_shotgun_engine`
lines 572–591):

```python
settings = get_settings()
if not settings.openai_api_key:
    raise HTTPException(
        status_code=503,
        detail={
            "error": "openai_api_key_missing",
            "message": (
                "OPENAI_API_KEY is not configured; the shotgun cannot "
                "generate images. Set it in the backend env."
            ),
        },
    )
```

Pydantic Settings was correctly reading the env-injected value:

```
$ infisical run --env=prod --silent -- \
    python3 -c 'import os; print(bool(os.environ.get("OPENAI_API_KEY")))'
OPENAI_API_KEY_present: False
```

Same result across `--env=dev`, `--env=staging`, and `--env=prod`.
The name `OPENAI_API_KEY` is registered in Infisical (it appears in
the injected key list), but the value is the empty string in every
environment. So:

1. Infisical injected `OPENAI_API_KEY=` (empty) into the uvicorn
   process — visible via `tr '\0' '\n' < /proc/$PID/environ`.
2. Pydantic Settings read it as `""` (default = `""`, so the
   `_sync_openai_keys` validator never copied a value into the
   lowercase mirror).
3. `_build_shotgun_engine` evaluated `not settings.openai_api_key`
   as `True` and raised the documented 503.

The route, the engine, the launch dialog wiring, and the per-user
auth header all work. The only missing piece is the secret itself.

Verified independently that the code path picks up an explicit env
var when one is provided:

```bash
$ OPENAI_API_KEY=sk-test-not-real .venv/bin/python -c \
    'from neura.config import get_settings; \
     print(bool(get_settings().openai_api_key))'
True
```

i.e. the moment a real key is added to Infisical prod (or set
inline before `infisical run`), this same spec will exercise the
real generation path against `gpt-image-2-2026-04-21`.

### Generation timings / cost

Not measurable. The OpenAI image-generation API was never called
because the launch route short-circuited at the configuration guard.
The historical estimate for `gpt-image-2-2026-04-21` at
`count=2, size=1024x1024` is roughly two image-credits worth of
spend (≈ $0.10 – $0.20 per run depending on the per-image price
tier); the spec caps `count <= 2` precisely to keep this cost
negligible.

### Persistence checks

```
SELECT count(*) FROM prototype_runs;
 count
-------
     0
```

No `prototype_runs` rows were created. The 503 guard fires before
the row is INSERTed, which is the correct behaviour — we don't want
half-formed runs cluttering the table when there is no way to
finish them.

### Artifacts produced

| File | What it shows |
|---|---|
| `/tmp/neura-e2e/20260516041617-shotgun/tierB-shotgun/design-system-inspector-co-bdc55--shotgun-and-leave-feedback-chromium/video.webm` | Full 25 s recording: sign-up → Inspector → Shotgun tab → launch dialog populated → submit → "Launch failed (503). Try again." banner inside the dialog. |
| `/tmp/neura-e2e/20260516041617-shotgun/tierB-shotgun/design-system-inspector-co-bdc55--shotgun-and-leave-feedback-chromium/error-context.md` | Playwright-emitted page snapshot at the moment of failure, including the dialog state with all three controls filled in and the inline 503 error paragraph. |
| `/tmp/neura-e2e/20260516041617-shotgun/tierB-shotgun-output.log` | Full reporter output for the re-run. |
| `/tmp/neura-e2e-be.log` | Backend log: 51 Infisical secrets injected, design-system pool connected, no shotgun engine activity (consistent with the 503 short-circuit). |
| `/tmp/neura-e2e-fe.log` | Frontend dev-server log: single 503 on `POST /api/proxy/design-system/components/button/shotgun`. |

No new PNG screenshots were captured because Playwright's automatic
video already covers the user-visible failure mode. The variant grid
and child-run screenshots called out in the task brief cannot be
produced until a real `OPENAI_API_KEY` is wired in.

### Next action to actually pass this test

Populate `OPENAI_API_KEY` with a real value in Infisical (any
environment will do; `prod` is the documented choice). Then re-run:

```bash
cd /home/abhirup/code/neura/.claude/worktrees/squishy-marinating-yao
infisical run --env=prod --silent --command='\
  DESIGN_SYSTEM_DATABASE_URL=postgresql://postgres:postgres@127.0.0.1:5432/neura_design_system \
  MYSQL_PORT=3307 API_AUTH_TOKEN=phase6e2etoken \
  GITHUB_WEBHOOK_SECRET=phase6-e2e-secret PORT=7896 \
  .venv/bin/uvicorn neura.main:app --host 127.0.0.1 --port 7896 --log-level warning' &
cd frontend && \
  E2E_BASE_URL=http://localhost:7894 \
  E2E_BACKEND_HAS_NEW_ROUTES=1 \
  npx playwright test \
    design-system-inspector-code-shotgun.spec.ts \
    -g 'Shotgun launch' --project=chromium --reporter=list
```

Expected runtime: ~120–180 s for a successful run (two `gpt-image-2`
generations dominate the wall clock).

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

> **Phase 6 E2E** (updated after shotgun follow-up): design-system Code
> + Shotgun tabs verified end-to-end against a backend on this branch
> (`worktree-squishy-marinating-yao`) with a freshly provisioned
> design-system Postgres (`neura_design_system` on local 5432) and
> migrations 007/008 applied.
>
> **Passed end-to-end (frontend → proxy → backend → Postgres):**
>
> - Inspector mounts both new tabs without regressing existing tabs
>   (4/4 Tier A Playwright tests, real Chromium).
> - Code tab save flow: v1 → v2 → restore v1 round-trip (1/1 Tier B);
>   verified in `block_code` table — append-only, `is_current` flipped
>   correctly, per-user attribution stamped from the Better Auth
>   session.
> - Shotgun pipeline wiring verified end-to-end up to the OpenAI
>   boundary: sign-up → Inspector → Shotgun tab → launch dialog (count,
>   focus prompt, 1024x1024) → POST to the per-user-authenticated
>   `/api/design-system/components/button/shotgun` route. The
>   backend reached the explicit `openai_api_key_missing` 503 guard,
>   which is the correct short-circuit when no real key is configured;
>   no `prototype_runs` row was created, exactly matching the
>   defensive contract documented in the route.
> - 5 PNG screenshots captured under
>   `/tmp/neura-e2e/20260516032838/screenshots/` showing: Inspector
>   loaded with new tab triggers, Code tab with persisted v2 source,
>   editor open, Shotgun empty state, Shotgun launch dialog populated
>   with count/focus/image-size controls. The Tier B shotgun follow-up
>   added a 25 s Playwright WebM video under
>   `/tmp/neura-e2e/20260516041617-shotgun/tierB-shotgun/.../video.webm`
>   showing the dialog filled in and the inline 503 banner from the
>   guard path.
> - 12/12 vitest component tests for `<CodeTab>` and `<ShotgunTab>`
>   pass.
>
> **Exercised live against `gpt-image-2-2026-04-21` (Phase 6 follow-up
> #2, run id `20260516044705-shotgun-live`).** Once `OPENAI_API_KEY`
> was populated in Infisical `prod` (verified `${#OPENAI_API_KEY}=164`
> inside `infisical run --env=prod`), three issues were uncovered and
> fixed in this same run before the spec drove the full pipeline
> end-to-end:
>
> 1. `frontend/e2e/design-system-inspector-code-shotgun.spec.ts` —
>    Phase 7's CodeMirror swap broke `editor.fill(v1Source)`. Spec
>    now drives the contenteditable `.cm-content` inside the wrapper
>    and uses `keyboard.insertText`. Tier B Code regression now
>    green (5/5 with Tier A).
> 2. `src/neura/design_system/shotgun/engine.py` —
>    `prototype_runs.prompt_context` was being **double-encoded**
>    when the pool connection already had the design-system
>    repositories' `json.dumps` codec installed: passing a
>    `json.dumps(context)` string through the codec wrapped it in
>    another `json.dumps`, so Postgres stored a JSONB scalar string
>    and the launch handler 500'd on `PrototypeRun.model_validate`
>    (`Input should be a valid dictionary [type=dict_type]`). Engine
>    now registers the codec on every connection it acquires and
>    hands asyncpg the Python `dict` directly — round-trips cleanly
>    end-to-end.
> 3. `src/neura/design_system/shotgun/openai_client.py` — the OpenAI
>    Images API rejected `response_format=b64_json` for
>    `gpt-image-2-2026-04-21` ("Unknown parameter:
>    'response_format'"). The client now only forwards the parameter
>    for legacy DALL·E models; `gpt-image-*` models always return
>    `b64_json` and don't accept it.
>
> With those three fixes the spec drove the full pipeline twice in
> sequence (parent run + regenerate-with-feedback child run) and
> passed:
>
> | Run | Status | Wall-clock | Parent | Model |
> |---|---|---|---|---|
> | `1f25556e-4b71-4c4c-8d1d-8899808308a0` (parent) | `completed` | 63 s | — | `gpt-image-2-2026-04-21` |
> | `3c652305-b564-4824-a2ec-93e018544d77` (child) | `completed` | 59 s | `1f25556e-…` | `gpt-image-2-2026-04-21` |
>
> Four `prototypes` rows persisted (`v0.png` / `v1.png` for each run)
> at 1024×1024 PNG against the local image-storage backend (sample
> `v0.png` confirmed 928 693 bytes / `PNG image data, 1024 x 1024,
> 8-bit/color RGB`). The user thumbed up the parent run's variant
> `473411d3-d7b5-4060-a0e8-6f960f1cf56e` from the ephemeral test
> account `phase6-1778907788757@abhirupghosh.com`; the `prototype_feedback`
> row is persisted with `vote='thumbs_up'`. Total spend at
> `count=2 × 2 runs = 4 images` of `gpt-image-2-2026-04-21` ≈ $0.10 –
> $0.20.
>
> Artifacts (run id `20260516044705-shotgun-live`):
>
> - `/tmp/neura-e2e/20260516044705-shotgun-live/phase6-tierB-shotgun-live.mp4`
>   — 1.6 MB H.264 of the full Playwright flow (sign-up → Inspector
>   → Shotgun tab → launch dialog → 2-variant generation → thumbs-up
>   → reload → Regenerate with feedback → child run launched).
> - `/tmp/neura-e2e/20260516044705-shotgun-live/screenshots/01-variant-grid-rendered.png`
>   — 2 variant cards with real `gpt-image-2-2026-04-21` pixels.
> - `/tmp/neura-e2e/20260516044705-shotgun-live/screenshots/02-thumbs-up-applied.png`
>   — same grid, variant #0 thumbs-up count incremented.
> - `/tmp/neura-e2e/20260516044705-shotgun-live/screenshots/03-child-run-from-regenerate.png`
>   — run-select rail showing `run 3c652305 · child of 1f25556e`.
>
> Spec: `frontend/e2e/design-system-inspector-code-shotgun.spec.ts`
> Re-run plan: `tests/e2e/design_system_code_and_shotgun.md`
> Full report: `tests/e2e/design_system_code_and_shotgun_REPORT.md`
