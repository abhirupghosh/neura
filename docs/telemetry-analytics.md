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
last_updated: '2026-08-17'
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
| 1 | `telemetry_fact_events`    | Hypertable (derived) | One row per raw event projected onto the OTEL `gen_ai.*` model + tool taxonomy + skill detection. | Per-batch derivation in `EventDerivationService` (same tx). | `telemetry_events` + `tool_taxonomy` (`scripts/backfill_fact_events.py`) |
| 2 | `telemetry_fact_sessions`  | Regular table       | Per-session shape: turn count, tool-call count, error rate, stuck-loop flag.                     | Per-batch UPSERT after fact derivation (same tx). | `telemetry_fact_events` (`scripts/backfill_fact_sessions.py`) |
| 3 | `telemetry_fact_parallelism` | Regular table     | Per-user-per-day session-overlap rollup. Peak concurrent sessions, total overlap minutes.        | Daily cron (`scripts/backfill_fact_parallelism.py`). | `telemetry_sessions` |
| 3 | `telemetry_fact_transitions` | Regular table     | Per-session adjacent-event edges with `gap_seconds` and `is_identical_repeat`.                   | Per-batch fan-out in `EventDerivationService` (same tx). | `telemetry_fact_events` (`scripts/backfill_fact_transitions.py`) |
| 4 | `agg_*_hourly` (5 CAGGs)   | Continuous aggregates | Hour-grain `time_bucket` rollups over `telemetry_fact_events` (sessions, tool_calls, skill_invocations, tokens, failures). | Timescale CAGG refresh policy (every 30 min, lagging the latest hour). | The CAGG materialisation SQL (`scripts/refresh_telemetry_caggs.py` for manual catch-up) |

Read the columns on each `agg_*_hourly` view in
`src/neura/db/migrations_telemetry/versions/005_create_caggs.py` —
they are the dimension/metric contract the `/api/telemetry/agg/*`
endpoints expose.

### Phase ledger (live state)

The five primitives shipped across phases 1-5 of NEURA-645:

| Phase | Linear | Lands |
|---|---|---|
| 1 | NEURA-646 | Cutover plumbing (dual-DB, `TELEMETRY_DATABASE_URL`, `alembic_telemetry.ini`) |
| 2 | NEURA-647 | `fact_events` hypertable, `EventDerivationService`, `scripts/backfill_fact_events.py` |
| 3 | NEURA-648 | `fact_sessions`, `SessionShapeService`, stuck-loop detection |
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
(primitive × dimension × window × bucket × viz) plus a custom
rendering component. The four presets shipped in NEURA-652 are
team-productivity, per-engineer-coaching, tool-skill-roadmap, and
failure-mining.

1. **Define the preset state.** Add an entry to `presetTemplates` in
   `frontend/src/lib/composer.ts`. The state is a typed
   `ComposerState` carrying primitive, dim, dim2, window, bucket, viz,
   repo, user_id, err. The composer reducer treats this as a
   transferable URL state — when a user forks a preset, the URL keys
   drop.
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
`dim2`, `window`, `bucket`, `viz`, `repo`, `user_id`, `err`.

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
    "agg_sessions_hourly":          {"latest_bucket": "2026-05-31T06:00:00Z", "lag_minutes": 29.8},
    "agg_tool_calls_hourly":        {"latest_bucket": "2026-05-31T06:00:00Z", "lag_minutes": 29.8},
    "agg_skill_invocations_hourly": {"latest_bucket": "2026-05-31T06:00:00Z", "lag_minutes": 29.8},
    "agg_tokens_hourly":            {"latest_bucket": "2026-05-31T06:00:00Z", "lag_minutes": 29.8},
    "agg_failures_hourly":          {"latest_bucket": "2026-05-31T06:00:00Z", "lag_minutes": 29.8}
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
- `caggs.<name>.lag_minutes` ≈ 30 (one refresh cycle behind the
  current hour) is healthy. > 90 minutes is the signal that a
  Timescale refresh policy has stalled — run
  `scripts/refresh_telemetry_caggs.py` and check the policy with
  `SELECT * FROM timescaledb_information.continuous_aggregates;`.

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

The combination is sufficient for a team of three; NEURA-650 carries the
admin-override design for when we need cross-team read access to
someone else's substrate slice.

## Related

- ADR-0023 ([`docs/decisions/0023-telemetry-analytics-substrate.md`](decisions/0023-telemetry-analytics-substrate.md)) — substrate architecture decisions (statuses, alternatives, tradeoffs)
- Epic [NEURA-645](https://linear.app/platform/issue/NEURA-645) — phase ledger + cleanup tickets
- Daemon: [github.com/abhirupghosh/code-telemetry](https://github.com/abhirupghosh/code-telemetry)
- Dashboards: `/transcripts/analytics`
