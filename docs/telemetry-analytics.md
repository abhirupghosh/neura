---
doc_id: docs.telemetry-analytics
title: Telemetry analytics substrate — runbook
section: docs
type: runbook
doc_kind: runbook
status: published
sync_mode: manual
owners:
- team: platform
created_at: '2026-05-31'
last_updated: '2026-09-21'
last_reviewed_at: '2026-05-31'
review_due_at: '2026-08-30'
review_cadence: 90d
human_summary: How the telemetry analytics substrate is laid out, how to extend it
  (new metrics, new presets), the OTEL gen_ai.* mapping, the seven operational scars
  worth keeping, the cutover playbook, and where the health endpoint lives.
machine_summary: Operational guide to the substrate's five primitives, derivation
  pipeline, continuous aggregates, MCP analytics endpoints, and dashboard composer.
  Pairs with ADR-0023 (architecture) and NEURA-645 epic (ledger).
linear: NEURA-645, NEURA-653
related_adrs: ['0023-telemetry-analytics-substrate']
---

# Telemetry analytics substrate — runbook

This is the on-call and contributor runbook for the telemetry analytics
substrate. ADR-0023 records the architecture decisions; this doc
records how to *operate* and *extend* what those decisions produced.

If you are debugging "the dashboard is empty" or "the derivation
pipeline stalled", start with [Section 7: Observability](#7-observability)
and `GET /api/telemetry/health`.

If you are adding a new metric or a new dashboard preset, jump to
[Section 2](#2-how-to-add-a-new-metric) or [Section 3](#3-how-to-add-a-new-preset).

## 0. Laptop daemon (submodule)

The ingest client is **`daemons/code-telemetry`**, a git submodule of
this repo (`abhirupghosh/code-telemetry`). One Neura clone is enough:

```bash
git submodule update --init --recursive
./scripts/install-code-telemetry.sh
```

Ingest contract (what to open on disk, incremental session updates,
file-access derivation, how to add a provider shape):
[docs/telemetry-ingest.md](telemetry-ingest.md).

Identity is the **bearer token**. The daemon must send the same personal
Neura API token you use to query `/api/telemetry/*` (`CODE_TELEMETRY_API_KEY`,
minted at `/api/me/api-tokens`). `user_api_tokens.token_hash` → `users.id`
is the only mapping. The shared org `API_AUTH_TOKEN` is not an identity
and is rejected on telemetry writes unless a proxy-signed `X-User-Id` is
present (dashboard path only).

## 1. Substrate map

The substrate is five primitives layered onto a dedicated
TimescaleDB instance (`neura-telemetry-db.railway.internal:5432`).
Each layer is recomputable from the layer above it; no layer below the
raw log is the source of truth for anything.

| # | Primitive                  | Storage             | What it contains                                                                                 | Refreshed                              | Recomputable from |
|---|----------------------------|---------------------|--------------------------------------------------------------------------------------------------|----------------------------------------|-------------------|
| 0 | `telemetry_events`         | Hypertable (raw)    | Append-only event log keyed on `idempotency_key`. Source of truth for everything else.           | Per-batch on `POST /api/telemetry/events`. | — (this is the source) |
| 0 | `telemetry_sessions`       | Regular table       | One row per `(user, tool, external_session_id)`. Carries `cwd`, `repo_owner`, `repo_name`, `branch`. | Per-batch UPSERT inside the same tx as events. | `telemetry_events` payloads |
| 0 | `telemetry_devices`        | Regular table       | One row per `(user, hostname)`. Pure binding so ops can attribute swapped laptops.               | Per-batch UPSERT via `POST /devices/register`. | — |
| 1 | `telemetry_fact_events`    | Hypertable (derived) | One row per raw event projected onto the OTEL `gen_ai.*` model + tool taxonomy + skill detection. | Per-batch derivation in `EventRepository._derive_and_insert_fact_events` (same tx). | `telemetry_events` + `tool_taxonomy` (`scripts/backfill_fact_events.py`) |
| 2 | `telemetry_fact_sessions`  | Regular table       | Per-session shape: turn count, tool-call count, error rate, stuck-loop flag.                     | Per-batch UPSERT in `EventRepository._update_session_shape`, after fact derivation (same tx). | `telemetry_fact_events` (`scripts/backfill_fact_sessions.py`) |
| 3 | `telemetry_fact_parallelism` | Regular table     | Per-user-per-day session-overlap rollup. Peak concurrent sessions, total overlap minutes.        | **Not** written on the ingest path. Daily arq cron `process_parallelism_rollup` (`src/neura/queue/jobs/telemetry_rollups.py`, 04:00 UTC, trailing 30-day UPSERT window), gated on `TELEMETRY_ROLLUPS_ENABLED` — **off by default**. See [§7.1](#71-enabling-the-phase-5-rollups). | `telemetry_sessions` (`scripts/backfill_fact_parallelism.py` — the manual one-shot, not the cron) |
| 3 | `telemetry_fact_transitions` | Regular table     | Per-session adjacent-event edges with `gap_seconds` and `is_identical_repeat`.                   | **Not** written on the ingest path. Daily arq cron `process_transitions_rollup` (same module, 04:30 UTC, per-session atomic DELETE+INSERT over a 24h lookback), gated on `TELEMETRY_ROLLUPS_ENABLED` — **off by default**. See [§7.1](#71-enabling-the-phase-5-rollups). | `telemetry_fact_events` (`scripts/backfill_fact_transitions.py` — the manual one-shot, not the cron) |
| 4 | `agg_*_hourly` (5 CAGGs)   | Continuous aggregates | Hour-grain `time_bucket` rollups over `telemetry_fact_events` (sessions, tool_calls, skill_invocations, tokens, failures). | Two Timescale policies per CAGG: a **live** one (`start_offset` 7 days, `end_offset` 1 hour, `schedule_interval` **1 minute**) and a **historical** one (`start_offset` NULL, `end_offset` 7 days, `schedule_interval` 1 day). | The CAGG materialisation SQL (`scripts/refresh_telemetry_caggs.py` for manual catch-up) |

Read the columns on each `agg_*_hourly` view in
`src/neura/db/migrations_telemetry/versions/005_continuous_aggregates.py`
(and, for `agg_failures_hourly`, the recreate in `013_fix_hook_blocks_vocabulary.py`) —
they are the dimension/metric contract the `/api/telemetry/agg/*`
endpoints expose. Both refresh policies are attached in the same
`005` migration; read them there before believing any cadence quoted
elsewhere.

> **Stale docstring, tracked separately.** The `/api/telemetry/health`
> route in `src/neura/server/api_telemetry.py` still describes the CAGG
> lag as "one `schedule_interval` (30m in our config)" — grep for
> `30m in our`. That predates the two-policy setup above and is wrong; the
> code is correct, only the prose is stale. This runbook is the
> authority until that docstring is fixed.

> **`agg_failures_hourly.hook_blocks`.** Migration `013` drops and
> recreates that CAGG to fix the `hook_outcome` literal it filters on —
> before `013` the column was structurally always `0`. Because a
> recreated CAGG starts empty, a
> `scripts/refresh_telemetry_caggs.py` run is **required** after
> upgrading past `013` or `hook_blocks` keeps reading `0` until the
> historical policy ticks.

### Phase ledger (live state)

The five primitives shipped across phases 1-5 of NEURA-645:

| Phase | Linear | Lands |
|---|---|---|
| 1 | NEURA-646 | Cutover plumbing (dual-DB, `TELEMETRY_DATABASE_URL`, `alembic_telemetry.ini`) |
| 2 | NEURA-647 | `fact_events` hypertable, the `derive(...)` projection in `neura.telemetry.derivation.event` + its caller `EventRepository._derive_and_insert_fact_events`, `scripts/backfill_fact_events.py` |
| 3 | NEURA-648 | `fact_sessions`, the `neura.telemetry.session_shape` helpers (`compute_shape_increment`, `stuck_loop_check`) driven from `EventRepository._update_session_shape`, stuck-loop detection |
| 4 | NEURA-649 | Five continuous aggregates + `GET /api/telemetry/agg/*` |
| 5 | NEURA-651 | `fact_parallelism`, `fact_transitions`, three new endpoints |
| 6 | NEURA-652 | Analytics frontend (composer + four presets + Gantt) |
| 7 | NEURA-653 | Observability (`/health`) + this runbook + ADR close |

## 2. How to add a new metric

A "new metric" means a new column on `telemetry_fact_events` (or one of
the downstream fact tables). The pipeline is:

1. **Migrate.** Add the column to `telemetry_fact_events` via a new
   Alembic revision under `src/neura/db/migrations_telemetry/versions/`.
   Make it nullable so old rows don't break the migration. Update the
   appropriate CHECK constraint if the column is enum-like.
2. **Extract.** Add the extraction logic to
   `src/neura/telemetry/derivation/event.py` (the `derive(...)` entry
   point) so new events ingest with the column populated.
3. **Taxonomy (optional).** If the new metric depends on a tool /
   skill / model identifier the daemon doesn't already emit, add the
   row(s) to `tool_taxonomy` via a seed-only migration. The
   process-wide taxonomy cache means new rows require a daemon restart
   on the Neura side (acceptable: seed updates are coordinated
   deploys, not hot patches).
4. **Backfill.** Run `scripts/backfill_fact_events.py` against
   production. The script reads `telemetry_events` in cursor-paginated
   batches, re-runs `derive(...)`, and UPSERTs into
   `telemetry_fact_events` via `ON CONFLICT (source_event_id) DO
   UPDATE`. Per ADR-0023 Decision 3, the raw insert always wins; the
   backfill is the catch-up path.
5. **CAGG (optional).** If the metric needs an hourly rollup, add a
   `SUM(new_column)` (or other aggregate) to the matching CAGG
   migration. CAGGs cannot be `ALTER`-ed in place — you ship a new
   migration that `DROP MATERIALIZED VIEW ... CASCADE` and recreates
   it. Practice this on a preview env first.
6. **Consume.** Add a new preset on the analytics dashboard (see
   [Section 3](#3-how-to-add-a-new-preset)) or expose the column via a
   new `/api/telemetry/*` endpoint.

The cardinal rule: never derive a metric that can't be recomputed from
the raw log. The backfill script is the contract — if the script
can't reproduce the value, the metric is by definition non-derived,
and it belongs in a separate write path, not the analytics substrate.

## 3. How to add a new preset

A "preset" is a saved configuration of the URL-driven composer
(primitive × dimension × window × bucket × filters) plus a custom
rendering component. The four presets shipped in NEURA-652 are
team-productivity, per-engineer-coaching, tool-skill-roadmap, and
failure-mining.

1. **Define the preset state.** Add an entry to `presetTemplates` in
   `frontend/src/lib/composer.ts`. The state is a typed
   `ComposerState` carrying primitive, dimension, window, bucket, and
   a `filters` object (repo, user_id, err). The composer reducer
   treats this as a transferable URL state — when a user forks a
   preset, the URL keys drop.
2. **Implement the preset component.** Create
   `frontend/src/app/(dashboard)/transcripts/_components/presets/<your-preset>.tsx`.
   The component:
   - Consumes `useSWR` against one of the `/api/telemetry/agg/*` or
     `/api/telemetry/transitions/aggregated` endpoints.
   - Renders one of the existing chart primitives from
     `_components/charts/` (StackedBar, Line, Area, Heatmap, Gantt,
     Table). Width-responsive via `use-resize-width.ts`. Numeric
     labels use `tabular-nums`. Hover cross-fades via
     `cubic-bezier(0.2, 0, 0, 1)`.
   - Follows the `make-interfaces-feel-better` rules: concentric
     corner radii, shadows-over-borders for card depth, text-wrap
     balance on titles, pretty on body copy.
3. **Add to the preset rail.** Register the preset in
   `frontend/src/app/(dashboard)/transcripts/analytics/page.tsx`'s
   `presets` array so it surfaces in the rail. Pick a one-line
   subtitle that survives at 320 px (iPhone SE).
4. **Add URL param keys (if needed).** If your preset introduces a
   new query-param dimension (e.g. `series=cumulative`), add the key
   to the routing layer in `frontend/src/lib/composer.ts` so a deep
   link survives a hard reload.

Reference the URL param table in ADR-0023 § "URL params introduced
this phase" for the existing keys — `preset`, `primitive`, `dim`,
`window`, `bucket`, `repo`, `user_id`, `err`. The `viz` and `dim2`
keys shipped in NEURA-652 and were removed because no preset ever read
them; ADR-0023's table still lists them.

Note that `user_id` in the URL is now a *request*, not a guarantee:
whether it is applied depends on the caller's role (see §3.1). A
non-admin loading a link that carries somebody else's `user_id` gets
the filter dropped and a banner saying so, not an empty chart labelled
with a stranger's id.

## 3.1 Read scope + cross-user access

Every `/api/telemetry/agg/*` read, plus `/parallelism` and
`/transitions/aggregated`, takes a `scope` parameter alongside
`user_id`. The pair decides whose rows come back; the route resolves
it in `api_telemetry._resolve_read_scope`.

| `scope`          | `user_id`                    | Who may ask                                           | Result                               |
|------------------|------------------------------|-------------------------------------------------------|--------------------------------------|
| `self` (default) | absent, or the caller's own  | anyone with a per-user identity                       | the caller's rows                    |
| `self`           | somebody else's              | —                                                     | **403**                              |
| `user`           | required (400 if missing)    | anyone for their own id; org-admin for anybody else's | that user's rows                     |
| `org`            | must be absent (400 if set)  | org-admin only                                        | every user's rows, no user predicate |

Rules that are load-bearing rather than incidental:

- **Omitting `scope` reproduces the pre-change behaviour exactly** —
  rows scoped to the authenticated user. Nothing widened by default.
- **A cross-user ask without the role is a 403**, never a silent
  downgrade to the caller's own rows under the other user's label.
  Relabelled data is worse than an error.
- **The admin role comes from the authenticated user**, via
  `api_telemetry._is_org_admin` → `neura.server.authz.is_admin`, which
  reads `role` off `request.state.user` — the same helper every other
  admin gate in the app uses. That user is derived only from the
  HMAC-signed `X-User-Id`; the unsigned `X-User-Role` header is never
  copied onto it (only logged when it disagrees) and is never written to
  `users.role` — a first-login row is provisioned `viewer` whatever the
  header says, and the proxy sign-in path writes to no existing row at
  all.
- **A DB re-read would be a bypass, not a defence.** This gate used to
  call `user_repo.get_by_id` keyed by the signed id. But when that id is
  absent from `users`, `_populate_user_from_proxy` adopts a row chosen
  by the *unsigned* `X-User-Email` and demotes it to `viewer` in memory
  (`_drop_admin_on_unverified_email_link`). Re-reading the stored role
  discards that demotion, so anyone who signed an unused id and named an
  admin's address would get `scope=org` back. The in-memory user is the
  only correct authority — see
  `docs/reviews/2026-09-21-fix-admin-gates-unsigned-role-header-adversarial.md`.
- **It fails closed.** No user on the request, or an inactive one,
  resolves to "not an admin" → 403, never a 500 and never somebody
  else's rows.
- **The batch endpoint widens nothing.** Each sub-query's
  `scope` / `user_id` goes through the same resolver; an unauthorised
  slot comes back as `{"error": {"code": "forbidden"}}` while the rest
  of the batch still returns its data.

### `GET /api/telemetry/capabilities`

The counterpart that *advertises* the rules, so the dashboard stops
guessing:

```bash
# A *per-user* token minted at /api/me/api-tokens — not the shared
# $API_AUTH_TOKEN, which carries no identity and 401s here.
curl -s -H "Authorization: Bearer $NEURA_USER_API_TOKEN" \
  https://api.neura.abhirupghosh.com/api/telemetry/capabilities
# {"user_id": "...", "is_admin": false, "can_read_org": false, "default_scope": "self"}
```

User-scoped (needs a per-user identity) but touches no telemetry data,
and deliberately returns 200 even when `TELEMETRY_DATABASE_URL` is
unwired — a 503 here would push the UI back to guessing. The frontend
reads it through `useCanReadOrg()` / `useOwnUserId()`
(`frontend/src/lib/api/telemetry-agg.ts`), both closed by default:
`false` / `undefined` while loading and on *any* error.

### Granting the admin role

`can_read_org` is false for everybody until someone's `users.role` is
`admin` in the **main app DB** (not Better Auth — the proxy's role
header is ignored here by design), so the org presets stay hidden until
this is done deliberately:

```bash
infisical run -- psql "$DATABASE_URL" -c \
  "UPDATE users SET role = 'admin', updated_at = NOW() WHERE email = 'person@abhirupghosh.com';"
# verify
infisical run -- psql "$DATABASE_URL" -c \
  "SELECT email, role, is_active FROM users WHERE role = 'admin';"
```

The change takes effect on that person's next request — `_is_org_admin`
reads the role off the user the auth dependency resolved for *that*
request, so there is no cache to bust.

### Read bounds

`scope=org` removes the `user_id` predicate that used to bound each of
these reads to one employee's history, so every route carries a bound
of its own:

| Route | Default window | Row cap |
|-------|----------------|---------|
| `/agg/*` | trailing 7 days | `limit`, default 1000 |
| `/parallelism` | trailing 30 days when neither `from` nor `to` is given | `limit`, default 1000 |
| `/transitions/aggregated` | trailing 30 days when neither bound is given | `limit`, default 1000 |

`/agg/*` **and** `/parallelism` responses carry `truncated: true` when
the cap was hit. The SQL sorts newest-first (`bucket DESC` for the
aggregates, `day DESC, user_id ASC` for parallelism), so truncation
drops the **oldest** groups — a truncated chart starts later than the
window says, it never ends early — and the presets render an explicit
notice (`_components/charts/truncation-notice.tsx`) rather than letting
a prefix pass for a complete series.

Truncation is **group-aligned**, which is the non-obvious part. `LIMIT`
counts rows, and row cardinality is buckets × dimensions (days × users
for parallelism). A naive cut therefore lands *inside* a bucket on any
multi-dimension `group_by`: that bucket comes back holding an arbitrary
subset of its rows, its totals are understated, and `truncated: true`
says only that *older* buckets are gone. `scope=org` + `group_by=user`
+ 40 engineers over 30 daily buckets is 1200 rows against the default
cap of 1000, so this is an ordinary read, not a pathological one. Both
repos therefore drop a half-filled boundary group whole
(`_drop_partial_leading_group` in `telemetry_agg_repo.py`), which buys
one guarantee worth stating plainly:

> Every bucket in a response is complete. `truncated` means the series
> starts later than you asked for, and nothing else.

The corollary: a `limit` too small to hold a single bucket returns
**zero rows with `truncated: true`**. That is deliberate — an empty
honest answer beats one user's column presented as the whole org's day.
Raise `limit` or narrow the window.

One filter does not reach one panel: `telemetry_fact_parallelism` is
keyed `(user_id, day)` and carries **no repo dimension**, so
`repo_name` has no effect on `/parallelism`. The team-productivity
preset labels that panel as all-repos whenever a repo filter is active
rather than letting the filter chip imply a narrowing that never
happened. Adding a repo dimension to the parallelism rollup is tracked
as a followup.

## 4. OTEL `gen_ai.*` alignment

The 12 daemon event types map onto the OpenTelemetry GenAI semantic
conventions as follows. This is the same mapping ADR-0023 records;
duplicated here because operators land on this doc first.

| Daemon event type            | OTEL `gen_ai.*` mapping     | Notes                                                       |
|------------------------------|-----------------------------|-------------------------------------------------------------|
| `user_message`               | `gen_ai.user.message`       | Body in `payload.text`.                                     |
| `assistant_message`          | `gen_ai.assistant.message`  | Body + tool_calls in `payload`.                             |
| `system_message`             | `gen_ai.system.message`     | Includes Claude CLI's "context" injections.                 |
| `tool_call`                  | `gen_ai.tool.call`          | `payload.tool_name` + `payload.arguments`.                  |
| `tool_result`                | `gen_ai.tool.message`       | Paired with the preceding `tool_call` via `payload.tool_use_id`. |
| `subagent_spawn`             | `gen_ai.agent.delegate`     | Claude Code `Task` tool fan-out.                            |
| `permission_mode_change`     | (no OTEL mapping)           | Daemon-only; tracks `--permission-mode` flips.              |
| `plan_update`                | (no OTEL mapping)           | Claude plan-mode artifacts.                                 |
| `interruption`               | `gen_ai.session.cancel`     | User ESC.                                                   |
| `agent_question`             | `gen_ai.assistant.question` | Pre-permission "should I proceed?" prompts.                 |
| `hook_event`                 | (no OTEL mapping)           | Claude hook execution.                                      |
| `tool_denial`                | `gen_ai.tool.denied`        | Pre-permission "no".                                        |

The fact tables keep the daemon names so the column contract is
independent of OTEL spec churn. The OTEL attribute keys
(`gen_ai.system`, `gen_ai.request.model`, `gen_ai.usage.input_tokens`,
etc.) are projected at the `/api/telemetry/agg/*` boundary —
downstream consumers (Sentry tracing, Honeycomb, Langfuse) ingest
that surface directly.

## 5. Operational scars worth keeping

These are the seven scars caught during live cutover that survive in
the source tree as either checked-in defaults or hard-coded constants.
Don't rip them out without re-discovering the original failure mode.

1. **Railway volume + Postgres initdb.** A Railway volume mount has a
   `lost+found` directory at the root, which trips Postgres's
   "data directory must be empty" check during `initdb`. Fix: set
   `PGDATA=/var/lib/postgresql/data/pgdata` so Postgres initialises in
   a subdirectory.
2. **TimescaleDB image has no SSL.** The official `timescale/timescaledb`
   image ships without SSL enabled, but asyncpg's default is
   `ssl=prefer`. Append `?sslmode=disable` to
   `TELEMETRY_DATABASE_URL` (or set `TELEMETRY_DB_SSL_MODE=disable`).
   See `_resolve_ssl_mode` in `src/neura/db/telemetry_pool.py`.
3. **Daemon races during cutover.** During the Phase 1 cutover, the
   daemon retried in-flight batches against both the old and new
   databases. Use `ON CONFLICT DO NOTHING` *without* a column target
   on the events INSERT so it catches both the `idempotency_key`
   unique constraint *and* the `(session_id, seq)` constraint in one
   shot.
4. **Dockerfile must `COPY scripts/`.** Caught during the NEURA-251
   debug — without an explicit `COPY scripts/ ./scripts/`, the
   container image runs alembic migrations but can't run the
   backfill scripts that depend on the same Python path. New scripts
   auto-ship once this line is in place.
5. **asyncpg 32767-param cap.** asyncpg encodes parameterised query
   args as a single `int16` count, capping any one statement at
   32,767 placeholders. `chunk_size × column_count` must stay under
   the cap; `chunk_size=1000` is safe for the 31-column `fact_events`
   INSERT (31,000 placeholders). The backfill scripts encode this
   constant inline.
6. **Railway preview env DNS.** Railway preview environments cannot
   resolve `*.railway.internal` DNS names, so PR preview deploys of
   `neura-api` fail to reach the telemetry database. Only the
   production deploy after merge connects successfully. Don't chase a
   "preview broken" alert on a PR that only touches the telemetry
   path — it's expected.
7. **`railway redeploy` re-uses the cached image.** When auto-deploy
   fires from a merge but Railway marks the build SKIPPED, a manual
   `railway redeploy` still re-uses the cached image. Workaround: ship
   a small follow-up commit to force a fresh build. We've considered
   automating this via `railway up --no-cache` from CI but the
   current rate (one or two SKIPPED deploys per epic) doesn't justify
   the complexity.

## 6. Cutover playbook

If you ever need to re-do this from scratch (new region, new Timescale
instance, disaster-recovery scenario), here's the runbook in order.

1. **Provision the TimescaleDB instance.** Railway → "+ New" →
   Database → "Add Service" → search "timescaledb" → pick
   `timescale/timescaledb:latest-pg17`. Attach a volume mounted at
   `/var/lib/postgresql/data` and override the env var
   `PGDATA=/var/lib/postgresql/data/pgdata` (scar #1).
2. **Set environment variables.**
   ```bash
   infisical secrets set --env=prod \
     TELEMETRY_DATABASE_URL="postgresql+asyncpg://neura:<pw>@neura-telemetry-db.railway.internal:5432/neura?sslmode=disable"
   ```
   Scar #2 — never omit `sslmode=disable`.
3. **Run the telemetry alembic tree against the new instance.**
   ```bash
   infisical run -- uv run alembic -c alembic_telemetry.ini upgrade head
   ```
   Production `neura-api` now runs this at container start when
   `TELEMETRY_DATABASE_URL` is set (head ≥ `012`). This creates
   `telemetry_events` (hypertable), `telemetry_sessions`,
   `telemetry_devices`, `telemetry_fact_events`, `telemetry_fact_sessions`,
   `telemetry_fact_parallelism`, `telemetry_fact_transitions`,
   `telemetry_fact_knowledge_touch` (011; `telemetry_fact_file_access`
   becomes a view), speaker on fact events (010), `inject` actions (012),
   the five `agg_*_hourly` CAGGs, the CAGG refresh policies, and the
   seed `tool_taxonomy` rows.
4. **Cut over the daemon.** Roll out the new
   `TELEMETRY_DATABASE_URL` to the daemon hosts via the agent-skills
   bootstrap. The daemon retries in-flight batches; scar #3 (ON
   CONFLICT DO NOTHING without a column target) absorbs the
   double-insert race.
5. **Backfill derived tables.** Run, in order:
   ```bash
   railway ssh --service neura-api -- bash -c \
     'cd /app && infisical run -- uv run python scripts/backfill_fact_events.py'
   railway ssh --service neura-api -- bash -c \
     'cd /app && infisical run -- uv run python scripts/backfill_fact_sessions.py'
   railway ssh --service neura-api -- bash -c \
     'cd /app && infisical run -- uv run python scripts/backfill_fact_transitions.py'
   railway ssh --service neura-api -- bash -c \
     'cd /app && infisical run -- uv run python scripts/backfill_fact_parallelism.py'
   railway ssh --service neura-api -- bash -c \
     'cd /app && python scripts/backfill_knowledge_touch.py'
   ```
   The first two are batched cursor scans; the third reads
   `fact_events` directly; the fourth aggregates per-user-per-day from
   `telemetry_sessions`. Each is idempotent.
6. **Refresh the CAGGs manually.** Timescale's refresh policies catch
   up over their schedule_interval, but for a fresh cutover you
   usually want a one-shot:
   ```bash
   railway ssh --service neura-api -- bash -c \
     'cd /app && infisical run -- uv run python scripts/refresh_telemetry_caggs.py'
   ```
7. **Verify with the health endpoint.** Curl
   `GET /api/telemetry/health` (bearer the shared
   `API_AUTH_TOKEN`). Expect `derivation_lag_seconds < 60`,
   `derivation_gap_count == 0` (or small + decreasing), and every
   `caggs.*.latest_bucket` populated.

If any backfill step times out, re-run — every script restarts from a
cursor saved in the table itself (or via `--from-row-id`).

## 7. Observability

### Live health probe

```
GET /api/telemetry/health
Authorization: Bearer ${API_AUTH_TOKEN}
```

Returns the snapshot the on-call uses to answer "is the substrate
healthy?" in one round trip:

```json
{
  "events_count": 437000,
  "fact_events_count": 436825,
  "fact_sessions_count": 1356,
  "fact_parallelism_count": 19,
  "fact_transitions_count": 436428,
  "derivation_lag_seconds": 0.4,
  "derivation_gap_count": 175,
  "last_fact_ingested_at": "2026-05-31T06:30:00.412000Z",
  "caggs": {
    "agg_sessions_hourly":          {"latest_bucket": "2026-05-31T05:00:00Z", "lag_minutes": 63.2},
    "agg_tool_calls_hourly":        {"latest_bucket": "2026-05-31T05:00:00Z", "lag_minutes": 63.2},
    "agg_skill_invocations_hourly": {"latest_bucket": "2026-05-31T05:00:00Z", "lag_minutes": 63.2},
    "agg_tokens_hourly":            {"latest_bucket": "2026-05-31T05:00:00Z", "lag_minutes": 63.2},
    "agg_failures_hourly":          {"latest_bucket": "2026-05-31T05:00:00Z", "lag_minutes": 63.2}
  }
}
```

Healthy thresholds:

- `derivation_lag_seconds < 60` — the derivation pipeline is keeping
  up with raw ingestion. A value > 60s growing monotonically for more
  than a minute means
  `EventRepository._derive_and_insert_fact_events` is failing for
  every batch (taxonomy load failure, FK violation, OOM on the
  taxonomy cache). Check structlog for
  `telemetry.fact.derivation_failed` / `telemetry.fact.insert_failed`
  / `telemetry.fact.taxonomy_load_failed`.
- `derivation_gap_count == 0` (or small + decreasing). Non-zero is
  the cue to run `scripts/backfill_fact_events.py`. The trailing
  window is 24h so a long-historical gap doesn't dominate.
- `caggs.<name>.lag_minutes` is bounded by the **live policy's
  `end_offset`, not its `schedule_interval`**: the policy refreshes
  every minute but deliberately never materialises the most recent
  hour, so the latest bucket trails `now` by roughly 60–120 minutes
  even when everything is healthy. Sustained lag well past ~120
  minutes is the signal that a Timescale refresh policy has stalled —
  run `scripts/refresh_telemetry_caggs.py` and check the policies with
  `SELECT * FROM timescaledb_information.continuous_aggregates;` and
  `SELECT * FROM timescaledb_information.jobs;` (expect **two** policy
  rows per CAGG — the 1-minute live one and the 1-day historical one).

### 7.1 Enabling the Phase-5 rollups

`telemetry_fact_parallelism` and `telemetry_fact_transitions` are
**not** written by the ingest path. They are produced by two arq cron
jobs in `src/neura/queue/jobs/telemetry_rollups.py`
(`process_parallelism_rollup` at 04:00 UTC, `process_transitions_rollup`
at 04:30 UTC, registered in `src/neura/queue/worker.py`), and both
return `{"status": "disabled"}` immediately unless the environment
variable `TELEMETRY_ROLLUPS_ENABLED` is truthy (`1`, `true`, `yes`,
`on`). **The default is off**, so on a deploy that has never been
opted in, both tables stay frozen at whatever the last manual backfill
left behind.

> **Out of scope for the change that wrote this section.** What
> follows is documentation of the procedure only. Flipping
> `TELEMETRY_ROLLUPS_ENABLED` in production — or in any other live
> environment — is a deliberate, separate operator action. Nothing in
> this change enables it anywhere.

1. **Probe first.** Read the two counters off the health endpoint
   (the `/api/telemetry/health` route in
   `src/neura/server/api_telemetry.py` is what computes them):

   ```bash
   curl -H "Authorization: Bearer $API_AUTH_TOKEN" \
     https://api.neura.abhirupghosh.com/api/telemetry/health
   ```

   Expected output — the two fields that matter here:

   ```json
   {
     "fact_parallelism_count": 0,
     "fact_transitions_count": 0
   }
   ```

   Zero — or a value that is identical to yesterday's while
   `events_count` keeps climbing — means the cron has never run (or is
   still gated off). Record both numbers before you change anything;
   step 4 compares against them.

2. **Set the flag on exactly ONE worker service.**

   ```bash
   infisical secrets set --env=prod TELEMETRY_ROLLUPS_ENABLED=true
   # …then bind it to a single worker service, not the whole project.
   ```

   **Why exactly one.** The gate exists so a multi-replica deploy does
   not fan out N identical rollups per tick — see the comment on
   `_ENABLE_ENV` in `telemetry_rollups.py`. Both jobs are idempotent
   (parallelism UPSERTs per `(user_id, day)`; transitions does a
   per-session atomic DELETE+INSERT with `ON CONFLICT DO NOTHING`), so
   a duplicate tick is *harmless* — it is simply N× the database work
   for the same result. Put the variable on one worker service and
   leave it off everywhere else, including `neura-api`.

3. **Run the one-shot backfills, in this order.** The transitions
   backfill reads `fact_events`; the parallelism backfill aggregates
   from `telemetry_sessions`. Same invocation form as §6 step 5:

   ```bash
   railway ssh --service neura-api -- bash -c \
     'cd /app && infisical run -- uv run python scripts/backfill_fact_transitions.py'
   railway ssh --service neura-api -- bash -c \
     'cd /app && infisical run -- uv run python scripts/backfill_fact_parallelism.py'
   ```

   Each script is idempotent and restartable; if one times out,
   re-run it.

4. **Verify.** Re-probe `/api/telemetry/health`:

   ```bash
   curl -H "Authorization: Bearer $API_AUTH_TOKEN" \
     https://api.neura.abhirupghosh.com/api/telemetry/health
   ```

   Expect `fact_transitions_count > 0` and `fact_parallelism_count > 0`
   immediately (that is the backfill's work), and expect both to
   *advance again* after the next 04:00/04:30 UTC tick — that second
   advance is the only thing that proves the cron itself is running
   rather than just the backfill. Confirm the tick in the worker log:
   look for `telemetry.parallelism_rollup.done` /
   `telemetry.transitions_rollup.done` with a non-zero `processed`.

5. **Rollback.** Unset `TELEMETRY_ROLLUPS_ENABLED` on the worker and
   redeploy it; both jobs revert to `{"status": "disabled"}` on the
   next tick. Nothing is lost — both fact tables are fully
   recomputable from `telemetry_fact_events` / `telemetry_sessions`
   via the two backfill scripts, so a wrong rollup can always be
   thrown away and rebuilt.

**Troubleshooting**

- The job log shows `{"status": "disabled"}` → the env var did not
  reach the worker process. Check it is set on the worker *service*
  (not just the API service) and that the worker was redeployed after
  the change; `_rollups_enabled()` only accepts `1` / `true` / `yes` /
  `on` (case-insensitive), so `TELEMETRY_ROLLUPS_ENABLED=True` works
  but `=enabled` does not.
- The job log shows `{"status": "unavailable", "reason":
  "telemetry_pool_missing"}`, or a `telemetry.rollup.pool_unavailable`
  warning → `TELEMETRY_DATABASE_URL` is unset (or unreachable) on that
  service. `_resolve_telemetry_pool` in `telemetry_rollups.py`
  swallows the pool failure and returns `None` rather than crashing
  the tick, so this is silent apart from that one log line. Remember
  scar #2: the URL needs `?sslmode=disable`.
- Counts move after the backfill but never again → the backfill ran
  but the cron is still gated off, or you set the flag on a service
  that does not run the arq worker.

### Structlog signals

The derivation path emits these warning-level signals when something
goes wrong (raw insert still lands; the fact row is recomputable
via the backfill script):

| Signal                                          | Where it fires                                     | What it means                                                |
|-------------------------------------------------|----------------------------------------------------|---------------------------------------------------------------|
| `telemetry.fact.taxonomy_load_failed`           | `_derive_and_insert_fact_events` (cache miss)      | Initial `SELECT * FROM tool_taxonomy` failed. No fact rows derived this batch. |
| `telemetry.fact.derivation_failed`              | `_derive_and_insert_fact_events` (per event)       | A single payload couldn't be projected. Skip + continue.       |
| `telemetry.fact.insert_failed`                  | `_derive_and_insert_fact_events` (bulk INSERT)     | The fact-row bulk INSERT hit a CHECK/FK violation. The raw insert in the same transaction still landed. |
| `telemetry.session_shape.compute_failed`        | `_update_session_shape`                            | The shape delta computation raised. The fact_sessions row stays at the prior value. |
| `telemetry.session_shape.window_fetch_failed`   | `_update_session_shape`                            | The stuck-loop window SELECT failed. Stuck-loop flag stays at the prior value. |
| `telemetry.session_shape.stuck_check_failed`    | `_update_session_shape`                            | The stuck-loop detector itself raised. No flag flip this batch. |
| `telemetry.session_shape.update_failed`         | `_update_session_shape`                            | The fact_sessions UPSERT raised. The shape rollup stays at the prior value. |

### Sentry breadcrumbs — deferred

Earlier drafts of Phase 7 called for promoting these structlog
warnings to `sentry_sdk.capture_exception` breadcrumbs so a paging
alert triggers without a log-scrape. `sentry_sdk` is not currently a
dependency of `neura` (no import anywhere in `src/`,
no entry in `pyproject.toml`). We deliberately did not install it
just for this — that's a separate platform-wide decision that would
ride alongside Sentry config for the FastAPI app, the worker queue,
the MCP servers, and the cron jobs. Until that lands, structlog +
`/health` are the observability surface; the on-call playbook in §6
is the response runbook.

### Auto-review surfaces

The Phase 7 PR (and every future PR touching `src/neura/telemetry/`
or `src/neura/db/repositories/telemetry_*`) runs through:

- **Greptile** — code-quality auto-review on PR open. Threshold is
  >= 4/5 before requesting human review (per `neura-dev-workflow`).
- **Devin auto-review** — surfaces alongside Greptile on the same PR.
- **GitHub Actions `gitnexus-impact`** — non-blocking step summary
  computed from the GitNexus knowledge graph, runs on every PR.

The combination is sufficient for a team of three. Cross-team read
access to someone else's substrate slice is no longer a design on
paper — it shipped as the `scope` model documented in §3.1, gated on
an `admin` role read server-side from `users.role`.

## Related

- ADR-0023 ([`docs/decisions/0023-telemetry-analytics-substrate.md`](decisions/0023-telemetry-analytics-substrate.md)) — substrate architecture decisions (statuses, alternatives, tradeoffs)
- Epic NEURA-645 — phase ledger + cleanup tickets
- Daemon: [github.com/abhirupghosh/code-telemetry](https://github.com/abhirupghosh/code-telemetry)
- Dashboards: `/transcripts/analytics`
