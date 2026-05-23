# Phase 6 E2E: design-system Code + Shotgun tabs

Re-run plan for the multi-stream feature shipped on branch
`worktree-squishy-marinating-yao` (block_code + prototype shotgun).
This is the operator handoff: every step is concrete and copy-pasteable.

## Acceptance scope

Two features ship on this branch:

1. **Code as source of truth** — `block_code` table (migration 007),
   REST routes `GET/PUT /api/design-system/{plural}/{slug}/code` plus
   history and by-id, 5 MCP tools, Inspector "Code" tab.
2. **Prototype shotgun** — `prototype_runs` + `prototype_feedback`
   (migration 008), `POST /api/design-system/{plural}/{slug}/shotgun`
   launches an OpenAI `gpt-image-2-2026-04-21` generation, returns a
   pending run row; variants land via background task. Feedback upsert
   per `(prototype, user)`. Regenerate-with-feedback creates a child
   run with `parent_run_id` set. Inspector "Shotgun" tab.

Route prefix is `/api/design-system` and the slug prefix is **plural**
(`/components/{slug}/code`, NOT `/component/{slug}/code`).

## Required environment

| Component | What | Why |
|---|---|---|
| **MySQL** | localhost:3307, db `neura`, user `neura` | Neura app DB (auth, sessions, audit) |
| **Postgres** | localhost:5432, role with `CREATEDB`, schema-load priv | Design-system block store |
| **OpenAI** | `OPENAI_API_KEY` with image-gen access to `gpt-image-2-2026-04-21` | Real shotgun image generation (Tier B shotgun only) |
| **API token** | `API_AUTH_TOKEN=<any non-empty>` shared between backend + frontend | Bearer auth on `/api/*` routes |

## Bring-up (≈ 90 seconds end-to-end)

```bash
# 1. Provision the design-system Postgres.
PGPASSWORD=postgres psql -h 127.0.0.1 -p 5432 -U postgres \
  -c "CREATE DATABASE neura_design_system;"
PGPASSWORD=postgres psql -h 127.0.0.1 -p 5432 -U postgres \
  -d neura_design_system \
  -f tests/fixtures/design_system_prod_schema.sql
PGPASSWORD=postgres psql -h 127.0.0.1 -p 5432 -U postgres \
  -d neura_design_system \
  -f migrations/007_block_code.sql
PGPASSWORD=postgres psql -h 127.0.0.1 -p 5432 -U postgres \
  -d neura_design_system \
  -f migrations/008_prototype_shotgun.sql

# 2. Seed one component so the Inspector has something to render.
PGPASSWORD=postgres psql -h 127.0.0.1 -p 5432 -U postgres \
  -d neura_design_system <<'SQL'
INSERT INTO components (
  slug, name, when_used, how_behaves, interactions, information,
  category, status, version, created_by, description
) VALUES (
  'button', 'Button',
  'Use when the user needs to trigger an action.',
  'Renders an inline element that responds to click, keyboard, and focus.',
  'Click, Enter, Space activate. Disabled state prevents activation.',
  'Holds the primary call-to-action role; carries a variant and size.',
  'action', 'approved', 1, 'phase6-e2e-seed',
  'Canonical button used by Phase 6 E2E.'
);
SQL

# 3. Start the Neura backend on this branch.
cd <worktree>
nohup env \
  DESIGN_SYSTEM_DATABASE_URL="postgresql://postgres:postgres@127.0.0.1:5432/neura_design_system" \
  MYSQL_PORT=3307 \
  API_AUTH_TOKEN="phase6e2etoken" \
  OPENAI_API_KEY="<your-key>" \
  PORT=7896 \
  .venv/bin/uvicorn neura.main:app --host 127.0.0.1 --port 7896 \
    --log-level warning > /tmp/neura-e2e-be.log 2>&1 &

# 4. Start the local frontend on this branch pointed at the backend.
cd frontend
nohup env \
  NEXTAUTH_SECRET=***REMOVED*** \
  NEXTAUTH_URL=http://localhost:7894 \
  BACKEND_URL=http://127.0.0.1:7896 \
  API_AUTH_TOKEN=phase6e2etoken \
  PORT=7894 \
  node_modules/.bin/next dev --port 7894 --hostname localhost \
    > /tmp/neura-e2e-fe.log 2>&1 &
```

Health check:

```bash
curl -s http://127.0.0.1:7896/health                                  # → 200
curl -s -H "Authorization: Bearer phase6e2etoken" \
  http://127.0.0.1:7896/api/design-system/components | head -c 100    # → JSON array
curl -s -H "Authorization: Bearer phase6e2etoken" \
  http://127.0.0.1:7896/api/design-system/components/button/code       # → []
```

## Test execution

```bash
cd frontend
RUN_DIR=/tmp/neura-e2e/$(date -u +%Y%m%d%H%M%S)
mkdir -p "$RUN_DIR"

# Tier A — frontend mount checks. No backend writes. Always runs.
E2E_BASE_URL=http://localhost:7894 \
  E2E_OUTPUT_DIR=$RUN_DIR/tierA \
  npx playwright test design-system-inspector-code-shotgun.spec.ts \
    --project=chromium --reporter=list

# Tier B Code — real save / version / restore against the branch backend.
E2E_BASE_URL=http://localhost:7894 \
  E2E_BACKEND_HAS_NEW_ROUTES=1 \
  E2E_OUTPUT_DIR=$RUN_DIR/tierB-code \
  npx playwright test design-system-inspector-code-shotgun.spec.ts \
    -g "Code tab CRUD" --project=chromium --reporter=list

# Tier B Shotgun — real OpenAI call. ONLY run with a valid OPENAI_API_KEY
# and only with count <= 2 to keep cost negligible.
E2E_BASE_URL=http://localhost:7894 \
  E2E_BACKEND_HAS_NEW_ROUTES=1 \
  E2E_OUTPUT_DIR=$RUN_DIR/tierB-shotgun \
  npx playwright test design-system-inspector-code-shotgun.spec.ts \
    -g "Shotgun launch" --project=chromium --reporter=list

# Screenshot spec — captures named PNGs for the PR comment.
E2E_BASE_URL=http://localhost:7894 \
  E2E_SCREENSHOT_DIR=$RUN_DIR/screenshots \
  npx playwright test design-system-screenshots.spec.ts \
    --project=chromium --reporter=list
```

## Tier B Shotgun: post-test DB checks

Once the spec passes, verify persistence:

```sql
-- One run row, completed, with two variants.
SELECT id, status, count, parent_run_id, target_kind, target_id
FROM prototype_runs ORDER BY created_at DESC LIMIT 1;

SELECT count(*) FROM prototypes WHERE run_id = '<run_id_from_above>';

-- Feedback upsert worked.
SELECT user_id, vote, rank FROM prototype_feedback
WHERE prototype_id = '<one_of_the_variants>';

-- Regenerate-with-feedback created a child run.
SELECT id, parent_run_id FROM prototype_runs
WHERE parent_run_id = '<original_run_id>';
```

## Teardown

```bash
pkill -f "uvicorn neura.main.*7896"
pkill -f "next dev --port 7894"
PGPASSWORD=postgres psql -h 127.0.0.1 -p 5432 -U postgres \
  -c "DROP DATABASE IF EXISTS neura_design_system;"
```

## Known constraints

- The shared `API_AUTH_TOKEN` is read-only for the design-system write
  surface. Writes (block_code save, shotgun launch, feedback upsert)
  require a per-user signed header that the Next.js proxy attaches
  from the Better Auth session. cURL-only smoke tests of these
  endpoints will return `403` — drive them through the browser.
- The Shotgun engine has no stub mode. If `OPENAI_API_KEY` is unset
  the run row is still created (status `failed` after the background
  task aborts). Tier B Shotgun therefore requires a real key.
- `gpt-image-2-2026-04-21` image generation is rate-limited and not
  free. Always cap `count <= 2` in CI; humans can use `count=5` for
  ad-hoc dogfooding.
