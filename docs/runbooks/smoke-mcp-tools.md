---
doc_id: runbooks.smoke-mcp-tools
title: "Runbook — Smoke MCP Tools"
section: runbooks
type: runbook
doc_kind: runbook
status: validated
sync_mode: manual
owners:
- team: platform
created_at: '2026-05-23'
last_updated: '2026-10-04'
last_reviewed_at: '2026-05-23'
review_due_at: '2026-08-21'
review_cadence: 90d
human_summary: Runbook for post-deploy smoke testing of Neura's three hosted MCP servers (design-system, pr-evidence, agent-memory) — readiness probes, scripts/smoke-mcp-tools.py, and per-server failure flavors.
machine_summary: Smoke MCP tools runbook covering /mcp/agent-workbench /ready /mcp/todo /ready /mcp/docs /ready bearer-auth health probes, scripts/smoke-mcp-tools.py, R2 + Postgres dependency interpretation, and dual-shared-token + per-user-token distinction.
source_of_truth: markdown_frontmatter
generated_from: null
audiences:
- engineer
- agent
- operator
systems:
- mcp
- design-system
- agent-workbench
related_docs:
  implements: []
  depends_on: []
  governed_by: []
  verified_by: []
  supersedes: []
  superseded_by: []
  related_to:
  - runbooks.production-deploy
  - runbooks.agent-workbench-r2-setup
  - runbooks.migration-rollback
disclosure_group: procedure
source_paths:
  md: docs/runbooks/smoke-mcp-tools.md
  html: docs/runbooks/smoke-mcp-tools.html
metadata_quality:
  state: human_reviewed
  inferred_from: []
  review_required_fields: []
changelog:
- date: '2026-10-04'
  author: claude-opus-5.5
  change_type: updated
  summary: agent-workbench row lists 24 tools including transcripts and session digests (get_session_digest); HTML companion mirrors the current server table.
  content_changed: true
  reviewers: []
  related_pr: null
- date: '2026-05-23'
  author: docs-overhaul-scaffolder
  change_type: created
  summary: Scaffolded empty stub during Phase 1 of docs overhaul (project 012).
  content_changed: false
  reviewers: []
  related_pr: null
- date: '2026-05-23'
  author: docs-overhaul-runbook-author
  change_type: updated
  summary: Authored body content during Phase 2 of docs overhaul.
  content_changed: true
  reviewers: []
  related_pr: null
order: 70
summary: Runbook for post-deploy smoke testing of Neura's three hosted MCP servers.
---

# Runbook — Smoke MCP Tools

> **Companion HTML:** [smoke-mcp-tools.html](smoke-mcp-tools.html)

## Scope

Covers smoke-testing Neura's three hosted MCP servers after a deploy
or migration:

| Server | Endpoint | Backing store | Purpose |
|---|---|---|---|
| agent-workbench | `POST /mcp/agent-workbench` | Postgres + R2 | 24 tools — claim, evidence, learnings, ask-user, knowledge, artifacts, transcripts, session digests |
| todo | `POST /mcp/todo` | main app Postgres | 5 owner-scoped to-do tools |
| docs | `POST /mcp/docs` | main app Postgres + object storage | 5 hosted-document tools |

Each server has a `/ready` health endpoint (bearer-auth via shared
`API_AUTH_TOKEN`) and the design-system server has a dedicated
exhaustive probe at [`scripts/smoke-mcp-tools.py`][smoke-script].

**In scope:** post-deploy verification, post-migration verification,
post-Infisical-sync verification.

**Out of scope:** smoke-testing the *consumed* MCP servers (Linear,
Greptile, Sentry, GitHub) — those are third-party; smoke-test by
exercising the feature that depends on them.

## Alert / signal

Reach for this runbook when:

* **Routine** — immediately after [`production-deploy`][deploy]
  completes. Step 7 of the deploy runbook routes here.
* **Routine** — after running [`infisical-railway-sync`][infisical-sync]
  on `neura-api`, to confirm the new env vars didn't break MCP
  readiness.
* **Routine** — after a design-system schema migration; the parity
  tests under `tests/design_system/test_repositories_schema_parity.py`
  cover the test DB, this script covers production.
* **Triggered** — Claude/Codex agents report "MCP tool returned 500".

Operator-side signals:

* `curl /ready` returns `status=degraded` or 5xx.
* `scripts/smoke-mcp-tools.py` exits non-zero (one or more repo
  probes raised an `UndefinedColumnError`).
* A Railway log line `design_system.pool.connection_failed` or
  `agent_workbench.pool.connection_failed`.

## Severity

* **SEV-3** — design-system MCP shows `degraded` for the
  prototypes (Storybook) sub-table only; main component/section
  flow works. Fix forward.
* **SEV-2** — one MCP server fully `degraded` (DB pool down for
  agent-memory OR R2 unreachable for pr-evidence). Customers can't
  upload evidence / record learnings; feature degradation but
  Neura otherwise functions.
* **SEV-1** — `scripts/smoke-mcp-tools.py` reports an
  `UndefinedColumnError` — production SELECT is failing on a column
  the repo expects, which means a migration drifted from the SQL.
  Pages designer agents calling list/search 500.

## Cause: ready-probe failure

**Diagnosis.** One or more `/ready` endpoints return non-200 or
`status=degraded`. Run all three probes:

```bash
API_AUTH_TOKEN="$(infisical secrets get API_AUTH_TOKEN --env=prod --plain)"
for path in design-system pr-evidence agent-memory; do
  echo "==> $path"
  curl -fsS -H "Authorization: Bearer $API_AUTH_TOKEN" \
    "https://api.neura.abhirupghosh.com/mcp/$path/ready" | jq .
done
```

Expected healthy shape (from
[`docs/runbooks/agent-workbench-r2-setup.md`][r2-setup] §7):

```json
{
  "status": "healthy",
  "checks": {
    "db_pool": {
      "status": "healthy",
      "pool_status": { "state": "connected" }
    }
  },
  "transport": "streamable_http"
}
```

**Recovery.**

1. **For `db_pool: degraded`** — check Postgres connectivity:
   * `agent-memory` + `pr-evidence` depend on
     `AGENT_WORKBENCH_DATABASE_URL` (or fallback
     `DESIGN_SYSTEM_DATABASE_URL`). Confirm in Infisical:
     ```bash
     infisical secrets get AGENT_WORKBENCH_DATABASE_URL --env=prod --plain
     ```
   * `design-system` depends on `DESIGN_SYSTEM_DATABASE_URL`.
   If a DSN is missing, set it in Infisical and sync per
   [`infisical-railway-sync`][infisical-sync].
2. **For `db_pool.error: relation does not exist`** — migrations
   weren't applied. Run the agent-workbench migration runner:
   ```bash
   infisical run --env=prod -- uv run python -m \
     neura.agent_workbench.migrations.runner
   ```
   Expected: `Applied agent_workbench migrations:` or `already up
   to date.` (per [`agent-workbench-r2-setup`][r2-setup] §5).
3. **For pr-evidence R2 failure** — route to
   [`agent-workbench-r2-setup`][r2-setup] §7 (Verify Readiness) and
   §"Rollback" sections. Common cause: a rotated R2 token didn't
   propagate to Railway.
4. **For all three returning 401** — `API_AUTH_TOKEN` mismatch
   between Infisical and Railway. Re-run
   [`infisical-railway-sync`][infisical-sync] for `neura-api`.

## Cause: design-system exhaustive probe failure

**Diagnosis.** `/ready` says `healthy` but
`scripts/smoke-mcp-tools.py` reports one or more repo methods
raising. This script does what `/ready` doesn't: it actually executes
every `list_*` / `get_*` repo method against production Postgres.
Per the script docstring: empty result sets are PASS, but
`UndefinedColumnError` is FAIL.

**Recovery.**

1. **Run the exhaustive probe.** You need direct access to the
   design-system Postgres:
   ```bash
   export DESIGN_SYSTEM_DATABASE_URL="$(infisical secrets get \
     DESIGN_SYSTEM_DATABASE_URL --env=prod --plain)"
   uv run python scripts/smoke-mcp-tools.py
   ```
   Expected: 7 PASS lines, exit 0. Any FAIL line names the failing
   repo + method.
2. **Identify the schema drift.** A FAIL on `list_flows` or
   `list_pages` (the four production bugs that prompted the script)
   means the production schema is missing a column the repo SELECT
   expects.
3. **Compare against the parity fixture.** The test fixture
   `tests/fixtures/` snapshots the expected schema. Diff against
   production:
   ```bash
   psql "$DESIGN_SYSTEM_DATABASE_URL" -c "
     SELECT column_name, data_type FROM information_schema.columns
      WHERE table_name = '<failing-table>'
      ORDER BY ordinal_position;"
   ```
4. **Write a forward-fix migration** that adds the missing column.
   The design-system schema is governed by its own repo
   (`design-system-schema`); raise the issue there and pull the
   patch.
5. **Re-run** `scripts/smoke-mcp-tools.py` — expect 7 PASSes.

## Cause: stale materialized views after a seed

**Diagnosis.** A designer agent or seed script just bulk-loaded rows
via `seed_block_graph` or direct INSERT, but `list_*` / `search_*`
tools still don't surface them. The view-backed tools read from
materialized views (`component_full`, etc.) that refresh on a cron
tick.

**Recovery.**

1. **Force a refresh** via the smoke-tools script:
   ```bash
   uv run python scripts/smoke-mcp-tools.py --refresh
   ```
   The script issues
   `REFRESH MATERIALIZED VIEW component_full` (and four siblings)
   using `CONCURRENTLY` when the unique index allows. Safe against
   prod — refreshes are idempotent.
2. **Or call the MCP `refresh_views` tool** from a Claude session
   with a per-user bearer (every authenticated Neura user is
   gated for this tool):
   ```bash
   # Via the configured MCP client — see
   # src/neura/design_system/docs/MCP_CLIENT_SETUP.md
   ```
3. **Re-verify** that `list_components` (or whichever search tool
   was missing rows) now returns the seeded rows.

## Cause: write smoke probe (per-user token)

**Diagnosis.** Read tools succeed but write tools (`create_*`,
`set_block_code`, `submit_for_review`) return 401 or 403. Write
tools intentionally reject the shared `API_AUTH_TOKEN`; only
per-user tokens are accepted.

**Recovery.**

1. **Mint or fetch a per-user token** per
   [`secret-rotation`][secret-rotation] "Cause: per-user Neura API
   token" flavor.
2. **Smoke a single write** via `record_learning` (lowest blast
   radius — appends one row, easy to delete):
   * Connect a Claude/Codex MCP client with the per-user bearer.
   * Call `record_learning` with `repo="neura"`,
     `pr_number=0`, `agent_id="ops-smoke"`,
     `summary="smoke ok"`, `tags=["ops:smoke"]`.
   * Confirm a `learning_id` came back.
3. **Delete the smoke row** via `delete_learning` with the
   returned ID.
4. **Per [`agent-workbench-r2-setup`][r2-setup] §8**, the standard
   write smoke set is record_learning → upload_evidence (small
   base64 text file) → get_evidence (confirm presigned URL) →
   delete_evidence.

## Escalation

* **SEV-1 trigger**: `scripts/smoke-mcp-tools.py` reports
  `UndefinedColumnError`. Page Abhirup; the design-system schema has
  drifted from the repo SQL. Coordinate with the `design-system-schema`
  repo owner.
* **SEV-2 trigger**: one MCP server `/ready` `degraded` for >30 min.
  Diagnose along the DB/R2 paths above; if still down, route to
  [`migration-rollback`][migration-rollback] or
  [`agent-workbench-r2-setup`][r2-setup] §"Rollback".
* **Code ownership**: MCP server boundaries owned by `platform`
  (`src/neura/design_system/mcp.py`,
  `src/neura/agent_workbench/evidence_mcp.py`, +
  `agent_workbench/memory_mcp.py`). Smoke script owned by `platform`.
* **Past incidents / linked work**: the four production bugs that
  prompted `scripts/smoke-mcp-tools.py` (list_flows, list_pages,
  list_screens, get_token). Always run the exhaustive probe after a
  design-system schema migration.

## Changelog

| Date | Author | Change |
|---|---|---|
| 2026-05-23 | docs-overhaul-runbook-author | Authored content during Phase 2 of docs overhaul. |
| 2026-10-04 | claude-opus-5.5 | agent-workbench row lists 24 tools, including transcripts and session digests (`get_session_digest`). |

[smoke-script]: ../../scripts/smoke-mcp-tools.py
[deploy]: production-deploy.md
[infisical-sync]: infisical-railway-sync.md
[r2-setup]: agent-workbench-r2-setup.md
[migration-rollback]: migration-rollback.md
[secret-rotation]: secret-rotation.md
