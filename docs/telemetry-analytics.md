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
last_updated: '2026-10-04'
last_reviewed_at: '2026-05-31'
review_due_at: '2026-08-30'
review_cadence: 90d
human_summary: How the telemetry analytics substrate is laid out, how to extend it (new metrics, new presets),
  the OTEL gen_ai.* mapping, the seven operational scars worth keeping, the cutover playbook, and where
  the health endpoint lives.
machine_summary: Operational guide to the substrate's five primitives, derivation pipeline, continuous
  aggregates, MCP analytics endpoints, and dashboard composer. Pairs with ADR-0023 (architecture) and
  NEURA-645 epic (ledger).
source_of_truth: markdown_frontmatter
generated_from: null
audiences:
- engineer
- operator
- agent
systems:
- telemetry
- analytics
- database
related_docs:
  implements: []
  depends_on: []
  governed_by: []
  verified_by: []
  supersedes: []
  superseded_by: []
  related_to:
  - decisions.0023-telemetry-analytics-substrate
  - docs.telemetry-ingest
disclosure_group: reference
source_paths:
  md: docs/telemetry-analytics.md
metadata_quality:
  state: needs_human_review
  inferred_from:
  - existing frontmatter
  - document body
  - git history
  review_required_fields:
  - owners
  - systems
  - related_docs
  - machine_summary
changelog:
- date: '2026-05-31'
  author: abhirup
  change_type: created
  summary: Created document (date from git history).
  content_changed: true
  reviewers: []
  related_pr: null
- date: '2026-10-03'
  author: docs-metadata-backfill
  change_type: metadata_backfill
  summary: Completed frontmatter to the DocMetadata contract when the HTML twin registry was removed;
    metadata is inferred and needs human review.
  content_changed: false
  reviewers: []
  related_pr: '407'
linear: NEURA-645, NEURA-653
related_adrs:
- 0023-telemetry-analytics-substrate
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
| 0 | `telemetry_events`         | Regular table (raw) | Append-only event log keyed on `idempotency_key`. Source of truth for everything else. **Not** a hypertable, and it has no index on `occurred_at` — a time-ranged scan over it is sequential. | Per-batch on `POST /api/telemetry/events`. | — (this is the source) |
| 0 | `telemetry_sessions`       | Regular table       | One row per `(user, tool, external_session_id)`. Carries `cwd`, `repo_owner`, `repo_name`, `branch`. | Per-batch UPSERT inside the same tx as events. | `telemetry_events` payloads |
| 0 | `telemetry_devices`        | Regular table       | One row per `(user, hostname)`. Pure binding so ops can attribute swapped laptops.               | Per-batch UPSERT via `POST /devices/register`. | — |
| 1 | `telemetry_fact_events`    | Hypertable (derived) | One row per raw event projected onto the OTEL `gen_ai.*` model + tool taxonomy + skill detection. | Per-batch derivation in `EventRepository._derive_and_insert_fact_events` (same tx). | `telemetry_events` + `tool_taxonomy` (`scripts/backfill_fact_events.py`) |
| 2 | `telemetry_fact_sessions`  | Regular table       | Per-session shape: turn count, tool-call count, error rate, stuck-loop flag.                     | Per-batch UPSERT in `EventRepository._update_session_shape`, after fact derivation (same tx). | `telemetry_fact_events` (`scripts/backfill_fact_sessions.py`) |
| 3 | `telemetry_fact_parallelism` | Regular table     | Per-user-per-day session-overlap rollup. Peak concurrent sessions, total overlap minutes.        | **Not** written on the ingest path. Daily arq cron `process_parallelism_rollup` (`src/neura/queue/jobs/telemetry_rollups.py`, 04:00 UTC, trailing 30-day UPSERT window), gated on `TELEMETRY_ROLLUPS_ENABLED` — **off by default**. See [§7.1](#71-enabling-the-phase-5-rollups). | `telemetry_sessions` (`scripts/backfill_fact_parallelism.py` — the manual one-shot, not the cron) |
| 3 | `telemetry_fact_transitions` | Regular table     | Per-session adjacent-event edges with `gap_seconds` and `is_identical_repeat`.                   | **Not** written on the ingest path. Daily arq cron `process_transitions_rollup` (same module, 04:30 UTC, per-session atomic DELETE+INSERT over a 24h lookback), gated on `TELEMETRY_ROLLUPS_ENABLED` — **off by default**. See [§7.1](#71-enabling-the-phase-5-rollups). | `telemetry_fact_events` (`scripts/backfill_fact_transitions.py` — the manual one-shot, not the cron) |
| 4 | `agg_*_hourly` (5 CAGGs)   | Continuous aggregates | Hour-grain `time_bucket` rollups over `telemetry_fact_events` (sessions, tool_calls, skill_invocations, tokens, failures). | Two Timescale policies per CAGG: a **live** one (`start_offset` 7 days, `end_offset` 1 hour, `schedule_interval` **1 minute**) and a **historical** one (`start_offset` NULL, `end_offset` 7 days, `schedule_interval` 1 day). | The CAGG materialisation SQL (`scripts/refresh_telemetry_caggs.py` for manual catch-up) |

Read the columns on each `agg_*_hourly` view in
`src/neura/db/migrations_telemetry/versions/005_continuous_aggregates.py`
(and, for `agg_failures_hourly`, the recreates in
`013_fix_hook_blocks_vocabulary.py` and `015_split_hook_blocks.py` — `015` is
the current definition) — they are the dimension/metric contract the
`/api/telemetry/agg/*` endpoints expose. Both refresh policies are attached in
the same `005` migration; read them there before believing any cadence quoted
elsewhere.

> **`agg_failures_hourly` hook counters.** Migration `013` drops and
> recreates that CAGG to fix the `hook_outcome` literal `hook_blocks`
> filters on — before `013` the column was structurally always `0`.
> Migration `015` recreates it again to split the non-blocking half out
> into `hook_non_blocking_errors`, so `hook_blocks` now counts
> `hook_outcome = 'hook_blocking_error'` only and the two counters are
> disjoint. Because a recreated CAGG starts empty, a
> `scripts/refresh_telemetry_caggs.py` run is **required** after
> upgrading past either migration or both columns keep reading `0`
> until the historical policy ticks.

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
   `telemetry_events` (plain table), `telemetry_sessions`,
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
  },
  "unknown_event_count_24h": 12,
  "unknown_event_rate_24h": 0.0021,
  "unknown_event_types_24h": {"claude:widget_open": 9, "codex:turn_diff": 3},
  "unknown_scan": "ok"
}
```

Every field above except one is identity-free — the endpoint is
reachable with the shared `API_AUTH_TOKEN` and no per-user header, so
it carries no `user_id`, `session_id`, `cwd`, repo name, branch or
payload text. Payload **key names** go to the structured log, never to
this response.

**`unknown_event_types_24h` is the exception, and it is admin-gated.**
Its keys embed `payload->>'_neura_original_type'`, which is copied
verbatim from whatever a client put in `EventUpload.type` — free-form
text, from *any* tenant, on an endpoint whose query has no user filter.
So it is populated only when `api_telemetry._is_org_admin` says yes (a
server-side `users.role` read keyed by the signed user id, never a
header), and is `null` for the shared token and for every non-admin
per-user token. The counts and the rate beside it stay visible to
everyone. To see the breakdown without an admin role, read the
`telemetry.ingest.unknown_shape` log instead.

The gate is applied to the **work**, not just to the field: the route
resolves `_is_org_admin` *before* calling the repository and passes
`get_substrate_health(include_type_breakdown=...)`, so a non-admin
caller never pays for the breakdown query. That query is the expensive
half of the drift scan — a `JOIN telemetry_sessions` plus a `GROUP BY`
that detoasts every JSONB payload in the 24h window, which
`ix_telemetry_events_ingested_at` narrows the row set for but cannot
help with. The documented external uptime monitor holds the shared
`API_AUTH_TOKEN`, is never an org admin, and polls often; running it for
a value that caller is never shown was measurable load on the hot
ingest table.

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
- **Drift:** `unknown_event_rate_24h` is the share of the trailing 24h
  of raw events whose `type` the ingest route did not recognise — it
  rewrites them to `event_msg` and stamps the original under
  `payload._neura_original_type` (see
  `_normalize_upload_event`). A baseline near 0 is normal; a **rising**
  rate means Claude Code / Codex / Grok changed their JSONL and we are
  absorbing a new shape as a generic event, which silently starves
  derivation of whatever that shape carried.
  `unknown_event_types_24h` names the `provider:type` pairs (top 20 by
  count) **for org admins only** — see the note under the sample
  response. The rate is `null` when the window held zero events — that
  is "undefined", not "no drift".
  The trailing-24h window is `telemetry_events.ingested_at` (server
  clock, `DEFAULT CURRENT_TIMESTAMP`), **not** `occurred_at`.
  `occurred_at` is whatever the daemon wrote and is validated nowhere,
  which breaks the probe in both directions: a laptop that was offline
  for three days replays its JSONL from byte 0, so a brand-new vendor
  class arrives *today* stamped three days ago and would fall outside
  an `occurred_at` window — the probe would read "no drift" on the exact
  day the vendor drifted; and one client with a clock set to 2030 would
  park rows inside the window forever and permanently inflate the
  denominator for everyone. "Trailing 24h of ingest" means ingest.
  `unknown_scan: "timed_out"` means the scan was **cut off**, not that
  drift is zero. `telemetry_events` is a plain table, so migration
  `014` adds `ix_telemetry_events_ingested_at` to keep both drift
  queries index-ranged rather than sequential; the 3s
  `statement_timeout` (`DRIFT_SCAN_TIMEOUT_MS` in
  `telemetry_agg_repo.py`) stays as a backstop for a half-migrated
  database. Treat a sustained `timed_out` as "the drift signal is
  unavailable" and read the log instead.

To see *what changed*, read the structured log rather than the probe —
the ingest route emits one `telemetry.ingest.unknown_shape` **warning**
per distinct `(provider, original_type, top_level_keys_hash)` per batch
(not one per event), carrying `provider`, `event_type`,
`top_level_keys` (sorted, capped at 40), `top_level_keys_hash` (12 hex
chars of sha256 over the full key set), `count` and `user_id`.

Both axes are hard-capped, because `tool` and `type` are client-chosen
and grouping alone is therefore not a bound: at most **20** distinct
shapes get a record per request (the loudest first, by count), followed
by a single `telemetry.ingest.unknown_shape_suppressed` record carrying
`suppressed_shapes` / `suppressed_events`; and every client-supplied
string in a record — `provider`, `event_type`, each key name — is
clipped to 64 characters. The hash still fingerprints the *full* key
set, so a clipped display name loses nothing.

```
# every drift signal in the last hour
event="telemetry.ingest.unknown_shape"

# one vendor only
event="telemetry.ingest.unknown_shape" AND provider="codex"

# has the shape changed again, or is it the same new class?
event="telemetry.ingest.unknown_shape" AND top_level_keys_hash="9f2a71c4b0de"
```

A stable `top_level_keys_hash` across days means one new event class to
write an extractor for; a hash that keeps changing means the vendor is
still iterating and it is worth waiting.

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

### 7.1.1 Productivity dashboard facts (project 032, migration 018)

`/api/productivity` (spec: `docs/projects/032-productivity-dashboard/spec.md`)
reads only derived tables; nothing parses raw payloads per request.

| Table (telemetry DB) | Grain | Written by |
|---|---|---|
| `telemetry_fact_productivity_sessions` | session: class, repo label, active epoch minutes (`BIGINT[]`), prompt totals | replace per session |
| `telemetry_fact_prompts` | human prompt: chars, words, `agent_run_sec`, `human_wait_sec`, preview | replace per session |
| `telemetry_fact_agent_questions` | agent question + paired answer (by `tool_call_id`) | replace per session |
| `telemetry_productivity_hourly` | `(user_id, UTC hour)` × telemetry metric set | replace per user × hour range |
| `telemetry_productivity_github_identities` | admin override of user → GitHub login | `PUT /api/productivity/github-identities` |
| `telemetry_productivity_state` | `computed_through` (ingest watermark / freshness); `backfill_cursor` (resume point of an interrupted full backfill) | each run |

Plain tables, not hypertables (same reasoning as 006: replace-by-session
deletes would fan out across chunks). GitHub metrics are **not** stored:
they are computed at query time from the main-DB `github_prs` /
`github_pr_comments` / `github_issues` sync tables (deduped on
`repo_full_name, pr_number`), joined through `user_identity_links`
(`provider='github'`). A user's own admin override beats their own link, but
a login belongs to one user only: a verified link owns it over another
user's override, and `PUT /github-identities` rejects (409) a login already
mapped to someone else.

The math (`src/neura/telemetry/productivity.py`) is a port of the offline
`team-productivity-report` script and uses the classifier in
`src/neura/telemetry/prompt_classifier.py`. The derivation
(`src/neura/telemetry/productivity_derivation.py`) takes a Postgres advisory
lock, so overlapping runs return `{"status": "locked"}`.

- **Cron:** `process_productivity_rollup`, hourly at :17, same
  `TELEMETRY_ROLLUPS_ENABLED` gate as the Phase-5 rollups. Re-derives every
  session with an event *ingested* (`telemetry_events.ingested_at`, indexed)
  since the stored watermark minus 15 minutes (or the last 3 hours, whichever
  is earlier), then rebuilds each affected user's hourly rows over the span
  the old and new facts cover, widened by the engaged gap + tail (20 min).
  A session whose `user_id` changed also rebuilds the previous owner's
  hours. `computed_through` advances to the DB clock read before the scan.
- **Backfill (first deploy, or after a logic change):**
  `infisical run -- uv run python scripts/backfill_productivity.py`
  (`--since YYYY-MM-DD`, repeatable `--user-id`, `--batch-size`). Or, without a
  shell: `POST /api/productivity/refresh?full=true` as an admin, which
  enqueues the same job on the worker (it bypasses the env gate; one try,
  6-hour timeout, a fresh job id per request). An unfiltered backfill saves
  its keyset cursor after every batch; if it is cancelled, the next run
  resumes from it (`--restart` discards it).
- **Late uploads / outages:** selection is by ingest time, so events uploaded
  days after they happened, and everything ingested while the cron was down,
  are re-derived on the next tick.
- **Time zones:** hourly rows are UTC. Day and week buckets follow `tz`, and
  each UTC hour is attributed to the local bucket containing its midpoint
  (`hour + 30 min`); the summary selects hours by the same rule. In a
  half-hour zone (Asia/Kolkata) a day total can therefore be off by up to
  30 minutes of activity at each edge, but every hourly row lands in exactly
  one bucket and bucket totals equal the summary. Summary "active days" and
  the prompt breakdowns (`weekday_hour`, `hour_of_day`) use exact timestamps.
- **Query bounds:** productivity reads run with a 20 s `statement_timeout`
  (503 on timeout); the summary aggregates in SQL; `/prompts?q=` is limited
  to 120-day windows; a timeseries response is capped at 200k points.

### 7.2 Ingest bounds and the wedge-safe rejection contract

`POST /api/telemetry/events` is the one route an unattended daemon
hammers, so every axis of the payload is bounded. Nothing here is
tuned to shape normal traffic — a real batch is ≤500 events
(`docs/telemetry-ingest.md`), so all four defaults ship dark.

| Limit | Setting | Default | Enforced by | Response |
|---|---|---|---|---|
| Wire bytes (pre-inflate) | `TELEMETRY_MAX_REQUEST_BYTES` | 32 MB | `RequestBodyLimitMiddleware` (`server/middleware.py`) | `413 request body exceeds <n> bytes` (text/plain) |
| Decompressed bytes | `TELEMETRY_MAX_DECOMPRESSED_BYTES` | 64 MB | `GzipRequestMiddleware` | `413 decompressed request body exceeds <n> bytes` (text/plain) |
| Events per batch | `MAX_BATCH_SIZE` (constant) | 1000 | Pydantic `EventBatchUpload.events` | `422` with `loc: ["body","events"]` |
| Edges per batch | `MAX_EDGES_PER_BATCH` (constant) | 2000 | `upload_events` | **`200`** — excess of the *not-yet-stored* edges dropped, counted in `edges_dropped` |
| `idempotency_key` length | — | 32–128 chars | Pydantic `EventUpload` | `422` with `loc` naming the event index |
| `type` length | `_MAX_ORIGINAL_TYPE_CHARS` | 64 chars | `_normalize_upload_event` | **`200`** — absorbed as `event_msg`, original clipped |
| Unknown event `tool` | — | `claude`, `codex`, `grok`, `cursor`, `devin` | `upload_events` (before session-id canonicalization) | **`200`** — event dropped, counted in `rejected` |
| Unknown edge `tool` / `rel` | — | same tools; rels `spawned_subagent`, `started_workflow`, `workflow_spawned`, `sidechain`, `agent_message` | `upload_events` | **`200`** — edge dropped, counted in `edges_rejected` |
| Per-event payload bytes | `TELEMETRY_MAX_EVENT_PAYLOAD_BYTES` | 1 MB | `_bound_event_payload` | **`200`** — truncated, counted in `truncated` |
| Distinct drift shapes logged per request | `_UNKNOWN_SHAPE_MAX_GROUPS` | 20 | `_log_unknown_shapes` | n/a — remainder summarised in one record |
| Client strings in a drift log record | `_UNKNOWN_SHAPE_MAX_KEY_CHARS` | 64 chars | `_log_unknown_shapes` | n/a — clipped |

**Middleware ordering is load-bearing.** `main.py` registers
`RequestBodyLimitMiddleware` *after* `GzipRequestMiddleware`, and
Starlette runs the last-registered middleware outermost, so the wire-byte
cap sees the compressed bytes before anything inflates them. Swap the
two lines and a gzip bomb sails past the byte cap. The decompressed cap
is enforced incrementally (`zlib.decompressobj`, 64 KB output slices),
not by a one-shot `gzip.decompress`: a ~1 MB gzip of zeros used to
inflate to ~1 GB of resident memory before Pydantic's batch limit was
ever consulted. It is otherwise byte-for-byte equivalent to the
`gzip.decompress` it replaced, **including multi-member streams** — a
bare `decompressobj` stops at the first member's trailer and parks the
rest in `unused_data`, so `_inflate_bounded` restarts the decompressor
on each member and keeps accumulating into the same bounded buffer.
Concatenated members are what Go's `gzip.Writer` emits when a pooled
writer is `Reset` per chunk, and what any intermediary that re-frames
the stream produces; truncating them would 422 a batch the daemon
re-reads from the same offset forever. NUL bytes between or after
members are stripped rather than parsed, matching CPython's
`gzip.decompress` (`do.unused_data[8:].lstrip(b"\x00")`) — a
block-oriented writer that pads a member out to a boundary must not get
a 400. Only `gzip` is handled;
`deflate` and `br` pass through untouched, as they always have.

**Why truncate per-event but reject per-request.** The Go daemon is a
private submodule that is not checked out here, and neither
`daemons/README.md` nor `docs/telemetry-ingest.md` specifies a 4xx/5xx
retry policy — the only retry mention is scar #3 / cutover step 4,
"the daemon retries in-flight batches". Because its 4xx behaviour is
unknown, the rule below is the one that cannot wedge the queue under
*either* policy:

- **One oversized event → never reject.** The daemon re-reads that event
  from the same JSONL offset forever, so a rejection makes the batch
  permanently un-acceptable and the queue never advances. It is accepted
  with the payload replaced by a marker, and the response carries
  `truncated: <n>`.
- **One unstorable event → drop that event, keep the batch.** An
  unknown `tool` cannot be written (it trips
  `ck_telemetry_sessions_tool`, which used to surface as a 500 a
  retrying daemon replayed forever), and an over-long `type` is not
  something the substrate should store verbatim. Neither is a reason to
  reject the 999 valid sibling events beside it, from other sessions:
  per the rule above a conforming client does not replay a 4xx, so a
  whole-batch rejection **loses** those siblings rather than retrying
  them. When a daemon build starts emitting a runtime the server has
  not been widened for — CLAUDE.md names OpenCode and Pi as P2 runtimes
  — that would stop claude/codex ingest for that user outright. So the
  offending events are dropped and counted in `rejected`; an unknown
  `type` is absorbed as `event_msg` with the original clipped to 64
  chars under `_neura_original_type`. A batch in which *nothing* is
  ingestable is still a `200` with `accepted: 0`.

  **The drop runs before `_canonicalize_upload_session_id`**, and that
  ordering is load-bearing. Canonicalization raises a whole-batch `422`
  for an event with neither a usable `external_session_id` nor a
  recoverable one in its payload; with the filter behind it, a single
  `tool="aider"` event missing a session id took its 999 valid siblings
  down with it — permanently, since a conforming client does not replay
  a 4xx. Any future per-event step that can raise a batch-level 4xx has
  to go after this filter for the same reason.
- **Excess edges → drop, never reject — and the cap applies to what is
  *not yet stored*.** `telemetry_session_edges` is a first-wins
  `(src, dst, rel)` set recomputed from the daemon's sqlite sidecar on
  every upload, so it only grows and is not something the daemon can
  split across batches. A Pydantic cap on it made every batch from a
  long-lived laptop a permanent 422 that took all EVENT ingestion down
  with it.

  The subtlety that cost a review round: because the set is
  deterministic and only grows, slicing the *raw request* at
  `MAX_EDGES_PER_BATCH` re-upserts the same leading 2000 edges on every
  upload and edge 2001 is never reached. That is permanent loss, not the
  transient drop the cap is supposed to be. `upload_events` therefore
  calls `TelemetrySessionRepository.existing_edge_keys` first, subtracts
  the links this user already has, and spends the budget on the
  remainder — so each upload advances by up to `MAX_EDGES_PER_BATCH`
  *new* edges and the set converges. `edges_dropped` counts the pending
  remainder, not the request length.
- **Unstorable edges → drop that edge, keep the batch.** `SessionEdgeUpload.tool`
  and `.rel` are free-form client strings, and the columns behind them
  carry `ck_telemetry_session_edges_tool` / `ck_telemetry_session_edges_rel`.
  Handed straight to `upsert_edge`, an unrecognised value is an
  unhandled `CheckViolation` → HTTP 500 → a 5xx the daemon replays
  forever; since the sidecar re-sends the whole edge set every upload,
  one edge naming a newer runtime or a new relation would permanently
  wedge that user's entire event queue. Same contract as the event
  `tool` axis: dropped, counted in `edges_rejected`, one
  `telemetry.ingest.unknown_edge` warning. The allowlists are
  `_KNOWN_TELEMETRY_TOOLS` and `_KNOWN_TELEMETRY_EDGE_RELS` in
  `api_telemetry.py` (the latter is taken from
  `neura.telemetry.chat_network.EdgeRel`, so payload-derived and
  daemon-supplied edges cannot disagree). Keep them in sync with the
  CHECKs in `008_chat_network.py`.
- **Whole-request overage → hard 413/422.** Wire bytes, decompressed
  bytes, batch length, `idempotency_key` length. These are framing
  decisions the client can fix by splitting, and a 4xx — unlike a 500 —
  is the only response that tells a client "do not replay this
  byte-for-byte".

**What the caps do *not* do.** They are not a rate limit and they are
not an authentication gate. The write limiter (100/60s) is
`rate_limit_dependency`, a **router dependency** on `telemetry_router`,
and `RateLimitMiddleware` only ever applied to `/webhook/` paths. ASGI
middleware runs strictly before routing, auth and dependencies, so both
byte caps are reached by an unauthenticated caller: a gzip body over the
decompressed cap gets `413`, not `401`, having been buffered and
partially inflated first. That is still a large improvement over the
previous unbounded `gzip.decompress` — the point is only that the bound
is per request, not per client. `RequestBodyLimitMiddleware` drops its
`bytearray` as soon as it has the immutable copy so a single request
does not hold two, but nothing throttles *concurrency* on this path.
If `/api/telemetry/` is ever exposed to untrusted callers, add a
middleware-level concurrency or rate guard ahead of the caps, or lower
the defaults — see the residual-risk note in
`docs/reviews/2026-09-21-feat-transcripts-1c-ingest-hardening-adversarial.md`.

**Truncation marker.** The oversized payload is replaced by
`{_neura_truncated: true, _neura_original_bytes, _neura_truncated_at,
_neura_truncated_preview}` (first 4096 chars of the JSON text) plus any
of `type`, `_neura_original_type`, `cwd`, `gitBranch`, `uuid`,
`parentUuid`, `isSidechain` that were present as short scalars.
Preserving `uuid`/`parentUuid`/`isSidechain` keeps
`neura.telemetry.branching` and the rewind reader working on a truncated
event; `cwd`/`gitBranch` keep repo derivation working.

**Truncation runs last, deliberately.** In `upload_events` it happens at
the `EventInput` build — *after* `_canonicalize_upload_session_id` (which
needs all eleven session-id candidate keys, any of which can sit deep in
a huge payload), after `_normalize_upload_event`, after
`session_identity_from_payloads`, and the edge pass still reads the
untruncated payloads. Only storage and fact derivation see the marker.
Truncating earlier silently destroys session identity.

`BatchUploadResponse` gained `truncated: int`, `rejected: int`,
`edges_dropped: int` and `edges_rejected: int`. That is wire-compatible
in both directions: Go's `encoding/json` ignores unknown fields on
decode, and the daemon never sends this model. Each truncated event also
emits `log.warning("telemetry.ingest.payload_truncated", user_id,
event_type, original_bytes, limit)`; a batch carrying an unknown tool
emits one `telemetry.ingest.unknown_tool` (with the tool names, the
rejected and the ingested counts); a batch carrying an unstorable edge
emits one `telemetry.ingest.unknown_edge`; an over-long pending edge
list emits one `telemetry.ingest.edges_truncated`. The batch log line
carries `truncated_event_count`, `rejected_event_count`,
`edges_dropped`, `edges_rejected` and `derivation_failures` — the last
being the cheap per-batch counterpart to `/health`'s authoritative 24h
`derivation_gap_count`.

### 7.3 Migration 014 — expand/contract rollout (operator steps)

Telemetry migration `014_scope_event_idempotency` replaces the **global**
`uq_telemetry_events_idempotency UNIQUE (idempotency_key)` with a
session-scoped `uq_telemetry_events_session_idempotency UNIQUE
(session_id, idempotency_key)`. The daemon's `idempotency_key` is a
SHA-256 over `(external_session_id, type, occurred_at, intrinsic_id)`
and carries no user id, so the global constraint let one user's replay
silently suppress another user's events whenever two laptops saw the
same session UUID.

**014 only expands.** It adds the scoped index (and
`ix_telemetry_events_ingested_at`) and deliberately leaves the global
constraint in place. Dropping it in the same release breaks the
*previous* release, which emits the targeted
`ON CONFLICT (idempotency_key) DO NOTHING`: with no unique index on that
column alone the statement is not plannable at all
(`InvalidColumnReferenceError`, SQLSTATE 42P10). Railway keeps the old
deployment serving until the new one passes `/health`, and Alembic runs
at new-container start — so the old replica is guaranteed to serve some
ingest against the new schema, and a `Redeploy previous` afterwards
would leave ingest 100% failing with no way back.

The shipped code's untargeted `ON CONFLICT DO NOTHING` (no column list)
plans under **both** schema shapes, which is what makes the split safe.

#### Step 1 — pre-build the indexes (before the deploy, large DBs only)

`CREATE INDEX CONCURRENTLY` is unbounded in wall time: two heap passes,
and between them a wait for every concurrent snapshot holder (a
`pg_dump`, a `scripts/backfill_fact_events.py` run, a rollup job). The
container CMD runs the telemetry tree under `timeout 90`. The migration
now sets `lock_timeout`/`statement_timeout` so the *server* aborts a
wedged build instead of the client being killed and orphaning the
backend, and it **logs and skips** a build it cannot finish rather than
failing the deploy — safe precisely because it drops nothing. But on a
table of a few million wide JSONB rows the right move is to build them
by hand first, so the migration finds them valid and does nothing:

```bash
psql "$TELEMETRY_DATABASE_URL" -c \
  "CREATE UNIQUE INDEX CONCURRENTLY IF NOT EXISTS uq_telemetry_events_session_idempotency
     ON telemetry_events (session_id, idempotency_key);"
psql "$TELEMETRY_DATABASE_URL" -c \
  "CREATE INDEX CONCURRENTLY IF NOT EXISTS ix_telemetry_events_ingested_at
     ON telemetry_events (ingested_at);"
```

If either is interrupted it leaves an **INVALID** index that enforces
nothing while still occupying the name. Check and sweep before retrying:

```sql
SELECT c.relname, i.indisvalid
FROM pg_index i JOIN pg_class c ON c.oid = i.indexrelid
WHERE c.relname IN ('uq_telemetry_events_session_idempotency',
                    'ix_telemetry_events_ingested_at');
-- indisvalid = f  →
DROP INDEX CONCURRENTLY IF EXISTS uq_telemetry_events_session_idempotency;
```

#### Step 2 — deploy

Nothing special. Verify after boot:

```sql
SELECT c.relname, i.indisvalid
FROM pg_index i JOIN pg_class c ON c.oid = i.indexrelid
WHERE i.indrelid = 'telemetry_events'::regclass;
```

Both new indexes must be present with `indisvalid = t`. If the container
log carries `telemetry migration 014: could not build …`, go back to
step 1 and build the missing one by hand — ingest is unaffected in the
meantime.

#### Step 3 — the contract step (a later, separate action)

Run this **only** once the release is confirmed stable and rolling back
past it is off the table. Until it runs, cross-user idempotency-key
collisions are still suppressed — silently, because the untargeted
`ON CONFLICT DO NOTHING` absorbs them. That is the pre-existing
behaviour, not a new regression, but it is the bug 014 exists to fix, so
do not leave it indefinitely.

```sql
ALTER TABLE telemetry_events
    DROP CONSTRAINT IF EXISTS uq_telemetry_events_idempotency;
```

Verify:

```sql
SELECT conname FROM pg_constraint WHERE conrelid = 'telemetry_events'::regclass;
-- uq_telemetry_events_idempotency must be gone;
-- uq_telemetry_events_seq and the CHECKs stay.
```

Anything still emitting `ON CONFLICT (idempotency_key)` breaks at this
point. `scripts/cutover_remap_telemetry.py` was moved to a target-less
`ON CONFLICT DO NOTHING` for exactly this reason; grep before running
any other one-off writer against this table.

**Rollback.** Before step 3, rolling back is a plain redeploy — both
schema shapes are supported by both code versions. After step 3,
re-adding the global constraint will raise if any cross-user duplicate
has been ingested meanwhile (which is the data the change exists to
admit), so the previous release cannot be restored without a hand
de-duplication first. That is the whole reason step 3 is separate.

### 7.4 Migration 026 — the session-digest job's L1 indexes (operator steps)

Telemetry migration `026_session_digest_indexes` builds two indexes the
hourly digest job reads on the large, live L1 tables:
`ix_telemetry_session_text_state_family` and the partial
`ix_telemetry_session_text_family_human`. They are a separate revision from
025 (the digest tables) so that 025's DDL and its `alembic_version` stamp
commit together; a `CONCURRENTLY` build has to commit the migration
transaction first.

Like 014, each build runs under `statement_timeout = 25s` and
`lock_timeout = 5s`, an already-valid index is left alone, an INVALID
leftover is dropped, and a build that does not fit is **logged and skipped**
(`telemetry migration 026: could not build …`) so the deploy proceeds.

The state-family index is **required by the digest job**, not an
optimisation: without it the job's candidate query rescans the whole state
table once per touched family. Each run checks for it and, while it is
missing or INVALID, does only its no-model upkeep and ends with status
`index_missing` (recorded in `telemetry_productivity_state` under
`session_digest.last_run`; the backfill script exits 1). Every read the job
makes is also bounded at 60 s (status `read_timeout`). The partial
human-unit index only makes the job slower when missing. On a large L1
corpus, build both by hand before the deploy so the migration finds them
valid:

```bash
infisical run -- sh -c 'psql "$TELEMETRY_DATABASE_URL" -c \
  "CREATE INDEX CONCURRENTLY IF NOT EXISTS ix_telemetry_session_text_state_family
     ON telemetry_session_text_state (family_root_session_id);"'
infisical run -- sh -c 'psql "$TELEMETRY_DATABASE_URL" -c \
  "CREATE INDEX CONCURRENTLY IF NOT EXISTS ix_telemetry_session_text_family_human
     ON telemetry_session_text (family_root_session_id) WHERE speaker = '"'"'human'"'"';"'
```

Check validity first. `CREATE INDEX ... IF NOT EXISTS` treats an **INVALID**
leftover of an interrupted build as existing and only prints a NOTICE, so
the statements above are a silent no-op until that leftover is dropped:

```bash
infisical run -- sh -c 'psql "$TELEMETRY_DATABASE_URL" -c \
  "SELECT c.relname, i.indisvalid
   FROM pg_index i JOIN pg_class c ON c.oid = i.indexrelid
   WHERE c.relname IN ('"'"'ix_telemetry_session_text_state_family'"'"',
                       '"'"'ix_telemetry_session_text_family_human'"'"');"'
```

For each index that shows `indisvalid = f`, drop it, then rerun its
`CREATE` above:

```bash
# ix_telemetry_session_text_state_family is INVALID (the job reports index_missing):
infisical run -- sh -c 'psql "$TELEMETRY_DATABASE_URL" -c \
  "DROP INDEX CONCURRENTLY IF EXISTS ix_telemetry_session_text_state_family;"'
# ix_telemetry_session_text_family_human is INVALID:
infisical run -- sh -c 'psql "$TELEMETRY_DATABASE_URL" -c \
  "DROP INDEX CONCURRENTLY IF EXISTS ix_telemetry_session_text_family_human;"'
```

If the container log carries the `could not build` warning after a deploy,
or the job's last run says `index_missing`, run the check, the drops and the
builds above; the digest job resumes on its next hourly run once the
state-family index is valid.

**Rollback.** Pick the smallest step that does the job:

1. **Stop the digest spend, keep the schema** — unset
   `TELEMETRY_DIGESTS_ENABLED` on `neura-worker`. The hourly job then only
   re-scrubs and drops orphaned digests (no model calls); search, the digest
   API and `get_session_digest` keep serving what is stored. No migration
   runs.
2. **Roll the code back past this release** — the previous image's boot
   command runs `alembic -c alembic_telemetry.ini upgrade head`; with the
   database stamped at `026_session_digest_indexes`, a revision that image
   does not know, Alembic fails and the container **refuses to start
   uvicorn: all of `neura-api` goes down**. So downgrade **from the current
   image first**, then redeploy the previous one:

   ```bash
   # From the CURRENT release (its tree knows 025 and 026):
   infisical run -- uv run alembic -c alembic_telemetry.ini downgrade 024_session_text
   infisical run -- sh -c 'psql "$TELEMETRY_DATABASE_URL" -c \
     "SELECT version_num FROM alembic_version;"'   # expect 024_session_text
   ```

   Use the revision recorded before the deploy if it was not
   `024_session_text`. The downgrade drops both digest tables
   (`telemetry_session_digests`, `telemetry_session_digest_state`), the
   `session_digest.*` keys in `telemetry_productivity_state` and both 026
   indexes: **every paid digest is lost** and a later re-deploy digests the
   backlog again (budget accordingly). Only then redeploy the previous image.
3. **Never `alembic stamp` past 025 by hand.** Stamping back to 024 leaves the
   tables in place, and 025's `create_table` then fails with
   `DuplicateTable` on the next forward deploy — which also refuses to boot.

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

## 8. Retiring the duplicate main-DB telemetry tables

### 8.1 The split

Migration `053_telemetry_ingestion` created `telemetry_devices`,
`telemetry_sessions` and `telemetry_events` on the **main app DB**
(`DATABASE_URL`); `054_widen_telemetry_event_types` widened the
event-type CHECK there. The NEURA-646 cutover (§6) then moved ingestion
to the Timescale instance: `neura.bootstrap` builds
`build_telemetry_pool()` and constructs every telemetry repository
against it, so all ingest writes and the `/api/telemetry/*` reads go to
`TELEMETRY_DATABASE_URL`. When that DSN is unset the repo handles stay
`None` and the routes 503 rather than falling back.

The main-DB copies were left in place. They now confuse anyone who
greps for a telemetry table name and lands on the wrong database.

### 8.2 Blocker: they are not actually dead yet

**Do not drop these tables today.** Verified 2026-09-21 by grepping
`src/neura` and tracing the pool bindings:

`DatabaseViewRepository` is constructed as `DatabaseViewRepository(db_pool)`
— the **main** pool — and its SQL still reads the main-DB copies:

| Site in `src/neura/db/repositories/database_views.py` | Reads |
|---|---|
| `_telemetry_session_base_sql` | `FROM telemetry_sessions` |
| `_telemetry_event_base_sql` | `FROM telemetry_events` |
| `_telemetry_session_evidence` | `telemetry_sessions`, `telemetry_events` |
| `_telemetry_event_evidence` | `telemetry_events`, `telemetry_sessions` |
| `link_telemetry_sessions_to_projects` | `FROM telemetry_sessions` |

These are reachable over HTTP: `list_execution_rows` and
`get_execution_row_evidence` are both called from
`src/neura/server/api_database_views.py`. So the `telemetry_session` /
`telemetry_event` resource families in database views are querying
tables that have received no writes since the cutover — they return
stale or empty rows rather than erroring. Two further notes:

- The same repository's `_telemetry_fact_base_sql` reads
  `telemetry_fact_events`, which only exists on the **Timescale**
  instance — that query cannot succeed on the main pool at all.
- Repointing `DatabaseViewRepository` (or at least its telemetry
  fragments) at the telemetry pool is therefore a **precondition** for
  the drop, and is a live correctness bug independent of it.

### 8.3 Verification SQL

Run every statement below **against `DATABASE_URL` (the main app DB),
NOT the telemetry instance.** Confirm the target first:

```sql
SELECT current_database(), inet_server_addr();
```

Row counts across the three tables:

```sql
SELECT 'telemetry_events'   AS table_name, count(*) FROM telemetry_events
UNION ALL
SELECT 'telemetry_sessions' AS table_name, count(*) FROM telemetry_sessions
UNION ALL
SELECT 'telemetry_devices'  AS table_name, count(*) FROM telemetry_devices;
```

Newest ingest timestamp — must predate the §6 cutover:

```sql
SELECT max(ingested_at) FROM telemetry_events;
```

The real proof that nothing writes them is the **`n_tup_ins` delta**
over a window, not a single count:

```sql
SELECT relname, seq_scan, idx_scan,
       n_tup_ins, n_tup_upd, n_tup_del,
       n_live_tup, last_autoanalyze
FROM pg_stat_user_tables
WHERE relname LIKE 'telemetry\_%';
```

Record the output, wait, and read it again. `n_tup_ins` unchanged
across the two readings means no inserts landed in between. Note that
`seq_scan` / `idx_scan` **will** keep climbing while §8.2 is
unresolved — that is the database-views read path, and it is the signal
to fix that before dropping anything.

### 8.4 Preconditions for the drop

All of the following must hold:

1. §8.2 is resolved — no module reads the main-DB copies. The guard
   test `tests/test_telemetry_main_db_guard.py` no longer allowlists
   `src/neura/db/repositories/database_views.py`.
2. All three counts are `0` — **or** a `pg_dump` of the three tables
   has been archived to R2 and its object path recorded in this
   section.
3. `n_tup_ins` is unchanged across two readings taken **≥ 7 days
   apart**.
4. `tests/test_telemetry_main_db_guard.py` is green on `main`.

### 8.5 Drop-migration plan

A new revision in the **main** Alembic tree
(`src/neura/db/migrations/versions/`, `alembic.ini`), slotted after the
then-current head: use the next free number after whatever
`alembic heads` reports — at the time of writing the head is
`072_gitnexus_snapshots.py`, so currently `073`.

Drop in FK order (children before parents):

```sql
DROP TABLE IF EXISTS telemetry_events;
DROP TABLE IF EXISTS telemetry_sessions;
DROP TABLE IF EXISTS telemetry_devices;
```

**Rollback:** re-run the body of `053_telemetry_ingestion.upgrade()`
(plus `054`'s CHECK widening). The tables come back empty; there is no
data to restore, because precondition 2 is that they were already
empty — or that a dump exists to reload from.

### 8.6 Scope of this workstream

This workstream **deliberately dropped nothing and added no
migration.** Production emptiness is unverified from here, and §8.2
shows the tables are still being read. What shipped is the guard test
and this plan.

## Related

- ADR-0023 ([`docs/decisions/0023-telemetry-analytics-substrate.md`](decisions/0023-telemetry-analytics-substrate.md)) — substrate architecture decisions (statuses, alternatives, tradeoffs)
- Epic NEURA-645 — phase ledger + cleanup tickets
- Daemon: [github.com/abhirupghosh/code-telemetry](https://github.com/abhirupghosh/code-telemetry)
- Dashboards: `/transcripts/analytics`
