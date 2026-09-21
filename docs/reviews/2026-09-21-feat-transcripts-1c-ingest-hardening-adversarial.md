# Adversarial review — feat/transcripts-1c-ingest-hardening

- Date: 2026-09-21
- Status: **passed** (both reviewers ran to completion; Codex on the second attempt)
- Reviewers: **Codex CLI** (`codex exec`, OpenAI Codex v0.154.0, model gpt-6-astra,
  cold read of `origin/main...HEAD`) and an independent **Claude Opus 5 subagent**
  (fresh context, 1M, cold read). The implementing session did not self-review.
  Resolution was done by a third session that reproduced every finding before
  acting on it.
- Scope: 4 commits vs `origin/main`, 46 files — Phase 1C ingest hardening for
  `POST /api/telemetry/events`. A path-scoped `RequestBodyLimitMiddleware` with a
  bounded multi-member gzip inflater replacing `gzip.decompress`; per-event
  payload / edge / string bounds under a "never wedge the daemon queue"
  rejection contract (4xx is not replayed by the daemon, 5xx is);
  `EventUpload.tool` validation (was a CheckViolation 500); telemetry migration
  014 replacing the global unique idempotency constraint with a session-scoped
  unique index built CONCURRENTLY plus an `ingested_at` index;
  derivation-failure counting; vendor schema-drift fields on
  `GET /api/telemetry/health` with the cross-tenant type breakdown gated on
  `_is_org_admin`; golden per-provider derivation fixtures; and a guard test
  against main-DB telemetry table reuse.
- Constraint that shapes everything below: the **only** client is a private Go
  daemon that cannot be changed. Wire compatibility is mandatory, and the 4xx /
  5xx split is the whole contract — a 4xx is not replayed (the batch is lost), a
  5xx is replayed forever (the queue wedges).
- Codex caveat: its bubblewrap sandbox could not create user namespaces on this
  host (`kernel.apparmor_restrict_unprivileged_userns=1`), so the
  `--sandbox read-only` attempt ran zero commands and Codex explicitly refused
  to report findings. The successful rerun used the host's configured default
  sandbox with an explicit read-only instruction; worktree integrity was verified
  before and after (`git status --porcelain`, HEAD `666edd89`, and a sha1 over all
  tracked + untracked files — identical). It ran at `low` reasoning effort per
  the host's codex config, so its coverage is shallower than the Opus pass.
- gitnexus MCP was down; caller analysis on both sides was done with grep.

## Consensus table

| # | Finding | Codex | Opus | Verdict | Resolution |
|---|---------|-------|------|---------|------------|
| 1 | 014 drops the global `uq_telemetry_events_idempotency` in the same release as the code that stops needing it; the previous release's targeted `ON CONFLICT (idempotency_key)` then fails to plan (42P10) | MAJOR | BLOCKER | **CONFIRMED** — reproduced against the local migrated DB: `InvalidColumnReferenceError: there is no unique or exclusion constraint matching the ON CONFLICT specification` | **Fixed** — 014 is expand-only; the drop is an operator contract step in §7.3 |
| 2 | Both `CREATE INDEX CONCURRENTLY` builds run inside the container's `timeout 90`; an over-budget build SIGTERMs the client while the server-side backend keeps building, orphaning a lock the next boot queues behind | — | BLOCKER | **CONFIRMED** — Opus reproduced the orphaned backend and the blocked retry on a 400k-row local DB | **Fixed** — `lock_timeout` + `statement_timeout` on the builds, and a build that does not fit is logged and skipped instead of failing the deploy |
| 3 | `SessionEdgeUpload.tool` / `.rel` are free-form and reach `upsert_edge` unvalidated, tripping `ck_telemetry_session_edges_tool` / `..._rel` as an unhandled CheckViolation → 500 → permanent queue wedge | — | MAJOR | **CONFIRMED** — reproduced in both halves: handler passes `tool='opencode; DROP'` through verbatim, and that INSERT is a `CheckViolationError` | **Fixed** — drop-and-count with `_KNOWN_TELEMETRY_EDGE_RELS`, new `edges_rejected` field, one `telemetry.ingest.unknown_edge` warning |
| 4 | Edge cap applied to `body.edges[:MAX_EDGES_PER_BATCH]` rather than to the not-yet-stored edges, so a user past the cap never gets edge 2001 persisted | MAJOR | — | **CONFIRMED** — Codex reproduced 4000 upsert calls covering 2000 distinct edges across two uploads | **Fixed** — `existing_edge_keys` subtracts stored links first; each upload advances by up to the cap in *new* edges |
| 5 | Unsupported-`tool` filter runs after `_canonicalize_upload_session_id`, which can 422 the whole batch for an event that was going to be dropped | MAJOR | — | **CONFIRMED** — Codex reproduced HTTP 422 with zero insert calls | **Fixed** — the filter moved ahead of canonicalization; regression test includes a self-check that the poison event really is un-canonicalizable |
| 6 | `get_substrate_health` always runs the vendor-drift breakdown; the admin gate is applied to the response, not the work | — | MINOR | **CONFIRMED** | **Fixed** — `include_type_breakdown` plumbed through; `_is_org_admin` resolved before the call |
| 7 | `BatchResult.derivation_failures` computed and threaded through five return sites, read by nothing | — | MINOR | **CONFIRMED** — `grep -rn` outside `telemetry_repo.py` returns zero hits | **Fixed** — added to the `telemetry.events.batch` log line, with a test |
| 8 | §7.2 claims the hard 4xx caps are rate-limited; they are not (`rate_limit_dependency` is a router dependency, `RateLimitMiddleware` is `/webhook/`-only), and both caps are reachable unauthenticated. Plus duplicated body buffers | — | MINOR | **CONFIRMED** — Opus reproduced a `413`, not `401`, on an unauthenticated gzip body | **Fixed (doc + buffers)**, **followup (guard)** — claim replaced by a "what the caps do not do" note; both middlewares drop their `bytearray` once they hold the copy, and the gzip one releases the wire bytes before the downstream await. A concurrency/rate guard is a followup |
| 9 | `scripts/cutover_remap_telemetry.py` still emits `ON CONFLICT (idempotency_key) DO NOTHING` | — | MINOR | **CONFIRMED as latent** — no longer reachable in this release (finding 1 keeps the constraint), but it breaks the moment the §7.3 contract step runs | **Fixed** — target-less `ON CONFLICT DO NOTHING`, which it needs anyway since it writes explicit `id` and `seq` |

No finding was rejected. Every one was reproduced or confirmed by reading before
being acted on.

## Fixes made

**1 + 2 — migration 014 is now expand/contract** (`f6e81f32`).

`upgrade()` adds `uq_telemetry_events_session_idempotency` and
`ix_telemetry_events_ingested_at` and stops. It no longer touches
`uq_telemetry_events_idempotency`, so both constraints coexist and the shipped
*untargeted* `ON CONFLICT DO NOTHING` — which has no column list and absorbs
whichever arbiter fires — plans under either schema shape. That is what makes
the old replica safe during the rolling deploy and makes a rollback a plain
redeploy.

The builds run inside `autocommit_block()` with `lock_timeout = '5s'` and
`statement_timeout = '25s'`, so the *server* aborts a wedged CONCURRENTLY on its
own schedule rather than the client being killed by `timeout 90` and leaving a
backend holding `ShareUpdateExclusiveLock`. A build that does not fit is logged
and skipped via `_build_index`, never raised — which is only safe *because*
nothing is dropped: the old global constraint still enforces uniqueness, the
untargeted `ON CONFLICT` still has an arbiter, and the session-scoped duplicate
prefetch is still correct without the index (it is a plan aid, not a
precondition). `_drop_if_invalid` runs before each build and again after a failed
one, so an INVALID leftover cannot make the retry a silent no-op.

The cost is explicit and documented: until the operator runs the §7.3 contract
statement, cross-user idempotency-key collisions are still suppressed — silently,
because the untargeted clause absorbs them. That is the pre-existing behaviour of
this substrate, not a new regression, but it is the bug 014 exists to fix, so
step 3 is not optional, only deferred.

**3 + 4 + 5 — the ingest rejection contract** (`f9a8eae0`).

The unknown-`tool` filter now runs on `body.events`, before canonicalization and
before anything else that can raise a batch-level 4xx. Daemon-supplied edges are
filtered on both axes against `_KNOWN_TELEMETRY_TOOLS` and the new
`_KNOWN_TELEMETRY_EDGE_RELS` (derived from `chat_network.EdgeRel`, so
payload-derived and sidecar edges cannot drift apart), counted in `edges_rejected`
and logged once as `telemetry.ingest.unknown_edge`. `existing_edge_keys` is a new
raw-SQL repository method scoped by `user_id` + `src_external_id = ANY(...)`
(leading columns of `ix_telemetry_session_edges_src`); the cap is applied to what
is left after subtracting it, so `edges_dropped` now counts a genuinely transient
remainder.

**6 + 7 + 8 — cheaper `/health`, a visible counter, tighter buffers**
(`d240f5c1`, `f9a8eae0`).

`get_substrate_health(include_type_breakdown=False)` skips the JSONB-detoasting
`GROUP BY` for any caller who would not be shown it. `derivation_failures` now
appears in the batch log line. Both buffering middlewares `del` their `bytearray`
after taking the immutable copy, and `GzipRequestMiddleware` releases the
compressed bytes before the downstream `await`.

**9 — cutover script** (`f6e81f32`). Target-less `ON CONFLICT DO NOTHING`.

**Docs** (`4ad0a03c`). The rate-limiter claim in §7.2 is replaced by an accurate
"what the caps do not do" note; the bounds table gains the edge `tool`/`rel` row
and the corrected `edges_dropped` semantics; the excess-edge bullet no longer
claims a dropped edge reappears; new §7.3 is the operator runbook for the
expand/contract rollout.

## Regression tests added

- `TestExpandPhaseRollbackSafety` (`tests/test_telemetry_repo.py`) — reproduces
  the 42P10 planner failure on a throwaway table, shows both statements plan
  while both constraints coexist, and pins that 014 contains no `DROP CONSTRAINT`
  and the repository contains no targeted `ON CONFLICT (idempotency_key)`.
- `TestMigration014IndexRebuild.test_migration_is_expand_only_and_bounded` /
  `…test_upgrade_skips_a_build_it_cannot_finish` — source-level pin of the
  expand-only contract and the budgeted, non-fatal build.
- `test_unknown_tool_is_dropped_before_session_id_canonicalization` — includes a
  self-check that the same batch with a *known* tool on the poison event still
  422s, so the test cannot silently stop testing the ordering.
- `test_repeated_uploads_eventually_ingest_the_whole_edge_set` — two uploads of
  the same >cap set; the second must reach the tail.
- `test_unstorable_edge_tool_or_rel_is_dropped_not_500`.
- `test_batch_log_carries_the_derivation_failure_count`.
- `test_substrate_health_skips_the_breakdown_scan_for_non_admins` — asserts on
  the queries actually issued, not just the returned field.

The repo test fixture now runs the §7.3 contract statement explicitly
(`ALTER TABLE … DROP CONSTRAINT IF EXISTS uq_telemetry_events_idempotency`)
because the cross-user dedupe assertions describe the schema *after* it, and
`CREATE TABLE IF NOT EXISTS` means the Alembic table wins against a migrated DSN.

## Rejected findings

None. Every finding from both reviewers was reproduced or confirmed and fixed.

Finding 9 is the closest to a partial rejection and is worth stating precisely:
it is **not** reachable in this release, because fix 1 keeps the constraint the
script's `ON CONFLICT` target depends on. It was fixed anyway rather than
declined, because it becomes reachable the moment the §7.3 contract step runs and
the failure mode is "dies on the first events chunk after devices and sessions
have already been written".

## Followups

1. **Run the §7.3 contract step.** Tracked as operator work, not code. Until it
   runs, the cross-user event-suppression bug this branch diagnoses is still
   live. See DEPLOY NOTES 3.
2. **Land the contract as a migration `015` in a later release**, so a fresh
   telemetry database does not depend on an operator remembering the ALTER. It
   cannot ship here — a migration in this tree runs in this release.
3. **Concurrency or rate guard on `/api/telemetry/`** (finding 8 residue). The
   byte caps are per request; N concurrent unauthenticated requests multiply
   them, and nothing on that path throttles. Either a middleware-level guard
   ahead of the caps or lower defaults.
4. **`_inflate_bounded` still returns `bytes(out)`**, doubling the decompressed
   buffer for one instant. Returning the `bytearray` (or a `memoryview`) would
   avoid it, but the return value is compared against `gzip.decompress` output in
   several tests and handed to Starlette as a body; not worth the churn for a
   transient copy.
5. **`upsert_edge`'s `COALESCE` backfill of `via`/`label` no longer runs for an
   already-stored edge.** The table is documented as a first-wins set and
   `DO UPDATE` only ever filled previously-NULL columns, so this is a behaviour
   *narrowing*, not a loss — but if a later daemon starts sending labels that
   arrive after the edge does, the skip becomes visible.

## Residual risks

- **The expand phase is a real, if temporary, functional gap.** Between this
  deploy and the §7.3 contract step, two users sharing an `external_session_id`
  still lose the second user's events — now silently absorbed by the untargeted
  `ON CONFLICT` rather than raised. This is unchanged from `origin/main`, but the
  branch's own docstring previously claimed the bug was fixed on deploy. It is
  fixed on *contract*.
- **`existing_edge_keys` is unbounded by row count.** It is scoped to the
  request's `src_external_id` set, which is bounded by
  `TELEMETRY_MAX_REQUEST_BYTES`, but a request full of distinct srcs is a large
  `= ANY(...)`. No cap is applied today; the index leads with `user_id`, so the
  scan is tenant-scoped.
- **The boot-time index build can now silently not happen.** That is the
  intended trade (a skipped build is safe; a failed deploy is not), but it means
  the only signal is a container log line. DEPLOY NOTES 2 makes verifying it an
  explicit post-deploy step.
- **`lock_timeout`/`statement_timeout` are tuned against `timeout 90` in the
  Dockerfile.** If that budget changes, 014's constants have to move with it.
  Neither is derived from the other.
- **No production data was touched.** Everything was verified against a local,
  empty throwaway telemetry database (`127.0.0.1:55441`) migrated to head. The
  index-build timings and the orphaned-backend reproduction in the Opus review
  are from that same instance at 400k rows, not from production volume.
- **Still no specification of the daemon's 4xx/5xx retry policy.** The whole
  contract rests on the inference in §7.2. If the daemon actually *does* replay
  4xx, several "drop and count" choices become "silently lose" choices.

## Gates

- `uv run ruff check src tests` — pass
- `uv run ruff format --check src tests` — pass (803 files)
- `GITHUB_WEBHOOK_SECRET=x uv run pytest tests --no-cov -q` — **4,366 passed**,
  341 skipped, 6 failed. All 6 are the pre-declared environmental
  `tests/test_gitnexus_integration.py` failures (no GitNexus index in the
  worktree).
- Telemetry subset with a live DSN
  (`TELEMETRY_TEST_DATABASE_URL=postgresql://…:55441/telemetry`):
  `tests/test_api_telemetry.py tests/test_telemetry_repo.py
  tests/test_telemetry_agg_repo.py tests/test_telemetry_golden_fixtures.py
  tests/test_telemetry_main_db_guard.py` — **243 passed**.
- `uv run alembic -c alembic_telemetry.ini upgrade head` against the local
  throwaway DB, from a hand-restored pre-014 state (global constraint re-added):
  applies cleanly, and both `uq_telemetry_events_idempotency` and
  `uq_telemetry_events_session_idempotency` are present and valid afterwards.
- No frontend files changed on this branch, so the frontend gates do not apply.

## DEPLOY NOTES

1. **Before the deploy, on a large telemetry database, pre-build the two
   indexes** so the migration finds them valid and does nothing. On a small or
   preview database, skip this — the migration will build them inside its own
   budget.

   ```bash
   psql "$TELEMETRY_DATABASE_URL" -c \
     "CREATE UNIQUE INDEX CONCURRENTLY IF NOT EXISTS uq_telemetry_events_session_idempotency
        ON telemetry_events (session_id, idempotency_key);"
   psql "$TELEMETRY_DATABASE_URL" -c \
     "CREATE INDEX CONCURRENTLY IF NOT EXISTS ix_telemetry_events_ingested_at
        ON telemetry_events (ingested_at);"
   ```

   If either is interrupted it leaves an INVALID index that enforces nothing.
   Check `pg_index.indisvalid` and `DROP INDEX CONCURRENTLY` before retrying —
   full recipe in `docs/telemetry-analytics.md` §7.3 step 1.

2. **After the deploy, verify both indexes are valid.**

   ```sql
   SELECT c.relname, i.indisvalid
   FROM pg_index i JOIN pg_class c ON c.oid = i.indexrelid
   WHERE i.indrelid = 'telemetry_events'::regclass;
   ```

   The migration now *skips* a build it cannot finish inside its budget rather
   than failing the deploy, and says so in the container log
   (`telemetry migration 014: could not build …`). Ingest is unaffected either
   way, but a missing index means step 1 still has to be done by hand.

3. **Later — and only once rolling back past this release is off the table —
   run the contract step.** This is the statement that actually closes the
   cross-user event-suppression bug. Do not run it on deploy day.

   ```sql
   ALTER TABLE telemetry_events
       DROP CONSTRAINT IF EXISTS uq_telemetry_events_idempotency;
   ```

   After it, the previous release cannot be restored without hand
   de-duplication, and anything still emitting
   `ON CONFLICT (idempotency_key)` breaks. `scripts/cutover_remap_telemetry.py`
   was already moved off it; grep before running any other one-off writer
   against `telemetry_events`.

4. **No main-DB migration.** `alembic.ini` (main tree) is untouched. Only
   `alembic_telemetry.ini` advances, 013 → 014.

5. **`BatchUploadResponse` gains `edges_rejected: int`** (default `0`), on top of
   the `truncated` / `rejected` / `edges_dropped` this branch already added. Go's
   `encoding/json` ignores unknown fields and the daemon never sends this model,
   so it is wire-compatible in both directions and imposes no deploy ordering.

6. **Expect `edges_dropped` to fall to ~0 for users past the cap**, and a
   one-time burst of edge upserts as their previously-unreachable tail finally
   lands. That is the fix, not a regression.

7. **Watch for `telemetry.ingest.unknown_edge`** after deploy. It firing means a
   daemon build is sending an edge `tool` or `rel` the substrate cannot store —
   previously a 500 and a wedged queue for that user, now a counted drop. Widen
   `_KNOWN_TELEMETRY_EDGE_RELS` / `_KNOWN_TELEMETRY_TOOLS` *and* the CHECK in
   `008_chat_network.py` together.

8. **`/health` gets cheaper for non-admin callers.** If any dashboard was reading
   `unknown_event_types_24h` through a non-admin token it was already getting
   `null`; it now also stops paying for the scan. No response-shape change.
