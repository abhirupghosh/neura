# Adversarial review — feat/NEURA-703-db-unification (PR #302)

- Date: 2026-08-01
- Status: **passed** (Codex ran to completion)
- Reviewers: **Codex CLI** (`codex exec`, read-only sandbox, cold read) and an
  independent **Claude subagent** (fresh context, cold read). The implementing
  session did not self-review.
- Scope: 5 commits vs `origin/main` — ADR-0027, workbench pool repoint,
  Alembic 065, design-system search_path, cutover scripts/runbook, CI fix.
- Context the reviewers did not have: **phase 1 already executed against prod
  (2026-07-31) via Alembic 065 + a data-only `psql \copy`** — i.e. the exact
  method both reviewers demanded — because pg_dump failed on a client/server
  version mismatch before the committed script's other bugs could even
  surface. Prod is consistent; the blockers below were latent bugs in the
  *committed* scripts and mattered for re-runs and for phase 2 (not yet run).

## Consensus table

| # | Finding | Codex | Claude | Resolution |
|---|---------|-------|--------|------------|
| 1 | `pg_restore "$DSN" file` invalid syntax (needs `--dbname`) | BLOCKER | — | **Fixed** — phase 1 rewritten data-only (no pg_restore at all); phase 2 uses `--dbname="$MAIN_DSN"` |
| 2 | Phase-1 schema-level restore impossible after 044/065 DDL | BLOCKER | BLOCKER | **Fixed (agreed)** — phase 1 is now the data-only `\copy` flow proven in prod, with empty-destination gate |
| 3 | Silent write loss in cutover windows; "no write freeze" premise mis-scoped | BLOCKER | MAJOR | **Fixed (agreed)** — runbook write-window caveat + mandatory delta checks before any destructive step in both phases; freeze offered as the zero-loss option |
| 4 | Restore failure leaves partial DB and deletes the dump archive | MAJOR | — | **Fixed** — `--single-transaction`, archive preserved on failure, explicit rollback recipe in phase-2 header |
| 5 | Preflight reports but never gates (incl. swapped-DSN → renames main `public`) | MAJOR | NIT (superuser note) | **Fixed** — every check is a hard assertion; swapped-DSN identity gates in preflight *and* phase-2 step 0; `SKIP_IDENTITY=1` escape for scoped roles |
| 6 | `ON CONFLICT DO NOTHING` silently discards divergent legacy `pr_link` rows | MAJOR | MINOR | **Fixed (agreed)** — phase 1 prints a divergence report (legacy vs `link` ticket mismatch) before the backfill; policy stays DO NOTHING but is now visible + operator-decided |
| 7 | `verify-workbench.sh` passes on 401/404/HTML/empty-body | MAJOR | MINOR | **Fixed (agreed)** — `curl -f` + JSON-RPC shape assertions (`result`, no `error`, no tool error envelope, `isError`) + write→read round trip |
| 8 | search_path shadowing (`pg_temp` precedence, `public` fall-through) | MAJOR | checked-clean (no collisions today) | **Accepted + documented** — ADR consequence added; schema-qualifying design-system SQL tracked as NEURA-703 follow-up. No table-name collisions exist today (verified by Claude reviewer) |
| 9 | Reader-only grants break the MCP write surface + `refresh_views` ownership | MAJOR | MAJOR | **Fixed (agreed)** — phase 2 takes `APP_ROLE`, grants writes + transfers matview ownership; runbook prescribes writer role for the app DSN, reader only for dss/token-sync |
| 10 | No end-to-end two-database test of 065/cutover | MAJOR | MINOR (collective) | **Deferred, explicit** — tracked as NEURA-703 follow-up; the CI `Verify Alembic migrations` step covers fresh-DB 065 only |
| 11 | "Frozen" bespoke runner newly aims at the main DB | MINOR | — | **Fixed** — `_cli_main` hard-fails as retired (points at Alembic); `apply_pending` kept importable for tests |
| 12 | `design_system/config.py` docstring describes pre-ADR topology | MINOR | MAJOR (part of doc split-brain) | **Fixed (agreed)** |
| 13 | Doc split-brain: root `CLAUDE.md`, `config.py:417` comment, 4th error string in `orchestrator_mcp.py` | — | MAJOR | **Fixed** — all three updated |
| 14 | `LEGACY_DDL.split(";")` one edit from silent corruption | noted-clean-but-brittle | MINOR | **Fixed (agreed)** — `$$`-guard raises at migration time + loud comment |
| 15 | `_coerce_to_asyncpg` misses `postgresql+psycopg2://`; helper triplicated | — | MINOR | **Fixed** (scheme added); helper consolidation deferred as refactor |
| 16 | `sync-design-tokens.ts` `information_schema` probe lacks schema filter | — | MINOR | **Fixed** — `table_schema IN ('design_system','public')` |
| 17 | Runbook steers operators toward public-proxy/superuser DSN for prod config | — | MINOR | **Fixed** — internal-host + scoped-role guidance in both phases |
| 18 | Phase-2 `\|\| true` masks its own verification | NIT | NIT | **Fixed (agreed)** — hard assertions on counts + matviews |
| 19 | ADR/docs router drift for 0027 (pre-existing pattern) | NIT | — | Not addressed (consistent with 0019–0026; docs index rebuild is a separate chore) |

## Areas both reviewers cleared

Revision chain (single head, correct `down_revision`), `_is_postgres()` guard,
backfill column mapping (severity COALESCE, scope CHECK satisfied, generated
columns excluded), targetless `ON CONFLICT` covering 044's partial unique
indexes, DSN precedence + `+asyncpg`/`+psycopg` coercion, empty-string
handling, the CI conftest fix (pristine-DB Alembic verify), full schema
qualification of workbench SQL, and no design-system/main table-name
collisions.

## Verdicts

Both reviewers: application-side code sound; **do not run the committed
cutover scripts** (phase 2) until findings 1–9 are fixed. All are fixed in
commit(s) following this review; finding 10 (e2e two-DB test) and the
search_path schema-qualification hardening (finding 8) are accepted
follow-ups tracked on NEURA-703.
