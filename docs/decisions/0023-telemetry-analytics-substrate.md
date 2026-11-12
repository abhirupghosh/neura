---
doc_id: decisions.0023-telemetry-analytics-substrate
title: 'ADR-0023: Telemetry analytics substrate'
section: decisions
type: adr
doc_kind: adr_madr
status: accepted
sync_mode: manual
owners:
- team: platform
created_at: '2026-05-30'
last_updated: '2026-11-12'
last_reviewed_at: '2026-05-30'
review_due_at: '2027-05-30'
review_cadence: 365d
human_summary: 'Locked decisions for the telemetry analytics substrate: an append-only raw event log as
  source of truth, derived per-session facts and continuous aggregates on a separate TimescaleDB, and
  GenAI-OTEL-compatible fact emission.'
machine_summary: 'ADR-0023 (NEURA-645 epic). Five primitives in authority order: telemetry_events (append-only
  raw log), telemetry_sessions, derived telemetry_fact_* tables, continuous aggregates, and MCP/dashboard
  analytics endpoints; telemetry lives on its own TimescaleDB (TELEMETRY_DATABASE_URL, alembic_telemetry.ini)
  separate from the OLTP database.'
source_of_truth: markdown_frontmatter
generated_from: null
audiences:
- engineer
- agent
- reviewer
systems:
- telemetry
- database
- analytics
related_docs:
  implements: []
  depends_on: []
  governed_by: []
  verified_by: []
  supersedes: []
  superseded_by: []
  related_to:
  - docs.telemetry-analytics
  - docs.telemetry-ingest
disclosure_group: overview
source_paths:
  md: docs/decisions/0023-telemetry-analytics-substrate.md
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
  - last_reviewed_at
changelog:
- date: '2026-05-30'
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
- date: '2026-11-12'
  author: claude
  change_type: updated
  summary: Migration 034 compresses telemetry_fact_events chunks after 30 days and moves
    the live CAGG refresh to every 10 minutes.
  content_changed: true
  reviewers: []
  related_pr: null
date: '2026-05-30'
deciders: Abhirup Ghosh
consulted: Neura engineering
informed: Neura organization
linear: NEURA-645, NEURA-646, NEURA-647, NEURA-648, NEURA-649, NEURA-651, NEURA-652, NEURA-653
supersedes: []
superseded_by: []
---

# ADR-0023: Telemetry analytics substrate

## Status

Accepted. All seven phases of the NEURA-645 epic have landed (Phase 7 closed by NEURA-653). The decisions below are the locked-in contract; operational follow-ups (the NEURA-650 cleanup bugs) and future widening (admin override on cross-user reads, server-backed saved presets, Sankey transitions heat-map, PII redaction, cost/latency tracking, agent_context jsonb in 0.4.0) are scoped as separate ADRs or tickets — they do not invalidate this one.

## Context

The `code-telemetry` daemon (github.com/abhirupghosh/code-telemetry) ships parsed Claude Code + Codex CLI events from every employee laptop into Neura via `POST /api/telemetry/events`. Migration `053_telemetry_ingestion` (NEURA-644) landed three ingest tables (`telemetry_devices`, `telemetry_sessions`, `telemetry_events`) on the **main** Neura Postgres. As we move into analytics — per-session signals, agent-level rollups, recurring-bug detection, stuck-loop alerts, GenAI-OTEL compatible fact emission — we needed to decide whether to keep building on the main DB or to split the workload onto purpose-built storage.

This ADR records the locked-in decisions that govern Phase 1 of the substrate (cutover) and frame Phase 2+ (derivation).

## Substrate map — the five primitives

The substrate consists of five primitives, in order of authority:

1. **`telemetry_events`** — the append-only raw event log. Source of truth for everything else. Schema-stable; once a row lands it is never updated. Re-derivation is a function of `(payload, type, session_id, seq, occurred_at)`.
2. **`telemetry_sessions`** — one row per `(user, tool, external_session_id)`. Tracks cwd / repo / branch (NEURA-656). Mutable in narrow ways: `last_event_at` advances, cwd/repo/branch fill in once. Never deleted.
3. **`telemetry_devices`** — one row per `(user, hostname)`. Pure binding; lets ops attribute data when a laptop is swapped.
4. **`fact_*` tables** (Phase 2+) — derived per-session and per-event signals. Recomputable from `telemetry_events` end-to-end. Examples: `fact_session_signals` (turn count, tool-call count, error rate, stuck-loop flag), `fact_tool_calls` (one row per `tool_call` event with extracted tool/args/cost-tokens), `fact_subagent_spawns`.
5. **Continuous aggregates** (Phase 4, NEURA-649 — landed) — Timescale-managed materialized rollups bucketed at the hour grain. Auto-refreshing; refresh policies are part of the migration tree. Day / week rollups are computed as a second-pass `time_bucket` over the hour-grained CAGG at query time, not as additional materialized views. See "Phase 4 implementation notes" below for the SQL that landed and the `/api/telemetry/agg/*` contract.

Phases 2–7 build (4) and (5) on top of (1)/(2)/(3). Phase 1 (this PR) only relocates (1)/(2)/(3) onto the substrate where (4) and (5) will live.

## OTEL `gen_ai.*` alignment

The 12 daemon event types map onto the OpenTelemetry GenAI semantic conventions as follows. Where the OTEL convention doesn't yet cover an event class, we keep the daemon name and add the OTEL mapping when a stable spec lands.

| Daemon event type | OTEL `gen_ai.*` mapping | Notes |
|---|---|---|
| `user_message` | `gen_ai.user.message` | Body in `payload.text`. |
| `assistant_message` | `gen_ai.assistant.message` | Body + tool_calls in `payload`. |
| `system_message` | `gen_ai.system.message` | Includes Claude CLI's "context" injections. |
| `tool_call` | `gen_ai.tool.call` | `payload.tool_name` + `payload.arguments`. |
| `tool_result` | `gen_ai.tool.message` | Paired with the preceding `tool_call` via `payload.tool_use_id`. |
| `subagent_spawn` | `gen_ai.agent.delegate` | Claude Code `Task` tool fan-out. |
| `permission_mode_change` | (no OTEL mapping) | Daemon-only; tracks `--permission-mode` flips. |
| `plan_update` | (no OTEL mapping) | Claude plan-mode artifacts. |
| `interruption` | `gen_ai.session.cancel` | User ESC. |
| `agent_question` | `gen_ai.assistant.question` | Pre-permission "should I proceed?" prompts. |
| `hook_event` | (no OTEL mapping) | Claude hook execution. |
| `tool_denial` | `gen_ai.tool.denied` | Pre-permission "no". |

Phase 2 fact emission will project these onto the OTEL attribute keys (`gen_ai.system`, `gen_ai.request.model`, `gen_ai.usage.input_tokens`, etc.) so downstream consumers (Sentry tracing, Honeycomb, Langfuse) can ingest the signal directly. The fact tables themselves keep the daemon names so the column contract is independent of OTEL spec churn.

## Decisions

### Decision 1: Dedicated TimescaleDB instance for the substrate

**Decision.** Move the `telemetry_*` tables off the main Neura Postgres onto a dedicated TimescaleDB instance (`neura-telemetry-db.railway.internal:5432`, image `timescale/timescaledb:latest-pg17`). The main app DB keeps every other table.

**Why.**

- Phase 2+ workloads (continuous aggregate refreshes, retention reaper, hypertable compression policies) are background jobs that run inside the DB instance. On a shared DB they would contend with the app's connection budget and OLTP latency profile. On a dedicated DB they fall on capacity nobody else competes for.
- Timescale's hypertable / continuous-aggregate / compression machinery is the canonical way to do bounded-retention time-series analytics on Postgres. Bringing it onto the main DB would require enabling the extension org-wide; isolating it scopes the blast radius.
- Neura already speaks one external Postgres via `DESIGN_SYSTEM_DATABASE_URL` + module-scoped pool; we're applying the same pattern (`TELEMETRY_DATABASE_URL` + `neura.db.telemetry_pool`) rather than inventing a new one.

**What we gave up.** Cross-table JOINs to `users` are now logical (no FK). The clean-up path on user-delete becomes an app-level cascade (handled by an admin endpoint), not a DB CASCADE. The substrate-wide GUARANTEE that the `users` row exists is gone — the ingestion layer trusts the per-user API token at write time, and the read layer doesn't expose telemetry for users it can't resolve.

**Alternatives considered.**

- *Same DB, separate schema*: Cleaner from a code-path POV but still contends on the connection pool and shares the WAL with OLTP — defeats the whole point.
- *Logical replication of `users` into the telemetry DB*: Doubles ops complexity for an edge case the app can already handle.
- *MongoDB / ClickHouse*: Would force us to maintain two query languages (Postgres for OLTP, Y for analytics) and rewrite every existing ingest path. Timescale stays inside the Postgres dialect we already speak.

### Decision 2: Two Alembic trees, one repo

**Decision.** Keep `src/neura/db/migrations/` (main app) and add `src/neura/db/migrations_telemetry/` (telemetry DB). Each tree has its own `alembic.ini` and its own `alembic_version` row inside its own database.

**Why.**

- The two databases have independent migration histories. Sharing an `alembic_version` row would break the bidirectional contract: a Phase 2 telemetry-DB-only migration would falsely advance the main DB's pointer.
- The pattern already exists implicitly: `agent_workbench/migrations/` and `agent_orchestrator/migrations/` carry their own SQL. Promoting telemetry to the same shape is the consistent move.

**Day-2 operation.** Production runs both upgrades on deploy:

```bash
infisical run -- uv run alembic -c src/neura/db/migrations/alembic.ini upgrade head     # main DB
infisical run -- uv run alembic -c alembic_telemetry.ini upgrade head                    # telemetry DB
```

Failure of either is independently recoverable.

### Decision 3: Derivation pipeline is synchronous, inside `_insert_session_batch`

**Decision.** Phase 2's per-event `fact_*` writes happen inside the same transaction that ingests the raw event. No background job, no queue, no decoupled worker.

**Why.**

- The derivation function is pure: `(EventInput, SessionRow) → list[FactRow]`. It does not call out to any external service. Cost is bounded (low microseconds per event) and the read amplification is at most 2x (raw row + fact row).
- Failure semantics are crisp: if the derivation raises, the raw insert rolls back and the daemon's all-or-nothing Push (NEURA-655) replays the batch. There is no "raw landed, fact didn't" partial state to reconcile.
- Sentry-on-failure: derivation errors emit a `telemetry.fact.derivation_failed` span with the originating event id + type. The raw row still goes in; the fact row is recomputable on-demand via a `derive-facts` admin endpoint (Phase 2 work).

**Alternatives considered.** Async derivation via arq: rejected because the queue adds an ops surface and a debug story without paying for itself at our event volume (~10–100 events/min/active user, ~3 active users today).

### Decision 4: Backfill strategy — derive-facts-on-demand, not a giant batch

**Decision.** Phase 2 fact tables are populated via two paths:
1. **Forward**, inside `_insert_session_batch` (Decision 3).
2. **Backfill / re-derive**, via an admin endpoint that walks `telemetry_events ORDER BY ingested_at` chunked and idempotent (`ON CONFLICT (event_id) DO UPDATE`). Useful when fact schema evolves; the endpoint takes a `(since, until)` window.

**Why.** A one-shot batch backfill on cutover day was tempting but unnecessary: the substrate carries the raw events, the derivation function is pure, and we can re-derive any window without coordinating downtime. Phase 1 lands zero fact rows; Phase 2's first migration will backfill the existing 5 prod sessions in a single admin call.

### Decision 5: Stuck-loop detection — ≥3 consecutive identical tool calls per ReAct/LangChain lineage

**Decision.** A session is flagged as stuck-loop in `fact_session_signals.stuck_loop_at` when the per-lineage event stream contains three or more consecutive `tool_call` events with byte-identical `(tool_name, arguments)`. Lineage is defined by the ReAct/LangChain `parent_event_id` chain: subagent calls form their own lineage, the parent's tool stream is its own lineage. Both lineages are evaluated independently.

**Why threshold = 3.** Two identical calls in a row is a normal retry pattern (network hiccup, transient API 5xx). Three is the smallest count where the pattern is statistically rare enough to surface as a signal without drowning the inbox in false positives.

**Why per-lineage.** A subagent that loops doesn't necessarily indicate the parent is stuck. Conflating them would attribute the failure to the wrong agent at rollup time. Splitting by lineage means stuck-loop alerts point at the actual agent that needs intervention.

### Decision 6: Subagent rollup — both parent + virtual via `parent_event_id`

**Decision.** Subagent execution rolls up two ways:
1. **Parent attribution**: every event spawned under a subagent (`subagent_spawn` event's children) credits the parent session's totals. From the user's POV, the parent agent's "tool calls" count includes everything subagents did under its delegation.
2. **Virtual subagent rollup**: each `subagent_spawn` event also seeds a virtual session in `fact_subagent_spawns` so we can independently rollup "all Task delegations" or "the `pre-pr-reviewer` subagent's behavior across all parents". Virtual sessions are stitched via `parent_event_id` (the spawn event's id) and never appear in the main sessions list.

**Why both.** UX needs vary. Engineers debugging a stuck pipeline want the parent rollup ("why did my agent take 5 hours"). Platform owners tracking agent quality want the virtual rollup ("`pre-pr-reviewer` has a 12% stuck-loop rate this week"). Storing both is cheap (single boolean column on `fact_session_signals`) and avoids redoing the JOINs at query time.

### Decision 7: No PII redaction in MVP

**Decision.** Phase 1 stores raw event payloads unchanged. No content-class detection, no PII scrubbing, no redaction layer.

**Why.**

- All telemetry data is internal-only (Neura employees). The threat model is "another employee or contractor reads it" — the same threat model as our existing Slack archives, code review history, and Notion. No incremental risk to add.
- Redaction adds (a) compute cost in the hot path, (b) a categorization spec that needs to be maintained, (c) an irreversible information loss if we mis-classify and the data was actually needed. None of those pay back at our current scale.
- When we ship telemetry surfaces outside Neura (customer-facing or partner-shared analytics), we'll add redaction as a separate column / view (`payload_redacted jsonb`) populated by a derivation pass, leaving the raw column intact.

**What we gave up.** Inability to share raw telemetry with anyone outside Neura engineering without a manual redaction pass. Acceptable today.

### Decision 8: No cost / latency tracking in Phase 1; tokens-only later

**Decision.** Phase 1 stores no model cost or latency columns. Phase 2's `fact_tool_calls` and `fact_session_signals` carry `input_tokens` / `output_tokens` extracted from the assistant message payload (when present), but no derived dollar cost.

**Why.**

- Cost is a function of `(model, tokens, pricing tier)`. Pricing tiers change without notice; back-computing historic costs would be wrong. Storing only tokens leaves the cost calculation as a presentation-time function we can update centrally.
- Latency from a daemon-shipped batch is not the same as agent-perceived latency — the daemon batches every ~1 minute, so `ingested_at - occurred_at` is dominated by batch jitter, not by agent wall time. We'd be storing a number that looks measurable but isn't actionable.

**What we gave up.** No instant "this session cost $X" UI. Trade we are happy to make.

### Decision 9: PGDATA inside a sub-directory of the Railway volume mount

**Decision.** The TimescaleDB container is configured with `PGDATA=/var/lib/postgresql/data/pgdata` (a sub-directory of the mount root `/var/lib/postgresql/data`).

**Why.** Railway's persistent volume mount creates `lost+found` at the mount root by default. Postgres's `initdb` refuses to initialize on a non-empty directory:

```
initdb: error: directory "/var/lib/postgresql/data" exists but is not empty
It contains a lost+found directory, perhaps due to it being a mount point.
Using a mount point directly as the data directory is not recommended.
Create a subdirectory under the mount point.
```

Setting `PGDATA` to a sub-directory of the mount sidesteps the check. The image's `docker-entrypoint.sh` runs `initdb` against `$PGDATA` if it doesn't already exist, so the first boot after the env-var is set populates the sub-directory cleanly and every subsequent boot finds it ready.

This is the second time we've hit the `lost+found` gotcha on a Railway-backed Postgres (the first was `agent_workbench`'s separate-DB launch in slice-b). Recording it here so future agents land it right the first time.

### Decision 10: Password not rotated at cutover

**Decision.** The `neura_telemetry` role's password stays as-is across the cutover; rotation is deferred.

**Why.** The telemetry DB has an **internal-only** Railway hostname (`*.railway.internal`) and no public exposure. The threat model that justifies a cutover-day rotation (the password was leaked while the DB was reachable from the public internet) doesn't apply. We can rotate later by updating Infisical's `TELEMETRY_DATABASE_URL` + restarting `neura-api`; no special urgency.

## Phase 4 implementation notes (NEURA-649)

Migration `005_continuous_aggregates` lands five CAGGs over `telemetry_fact_events`, all bucketed at the hour grain. Day / week rollups are computed as a second-pass `time_bucket` over the hour-grained view at query time — the `/api/telemetry/agg/*` route layer splices a SQL interval literal (`INTERVAL '1 hour'` / `'1 day'` / `'1 week'`) based on the request's `bucket` parameter because `time_bucket` cannot accept a parameterised interval.

### CAGG list

```sql
CREATE MATERIALIZED VIEW agg_sessions_hourly
WITH (timescaledb.continuous) AS
SELECT time_bucket(INTERVAL '1 hour', occurred_at) AS bucket,
       user_id, repo_name,
       COUNT(DISTINCT session_id) AS sessions,
       COUNT(DISTINCT user_id) AS distinct_users
FROM telemetry_fact_events
GROUP BY bucket, user_id, repo_name
WITH NO DATA;

CREATE MATERIALIZED VIEW agg_tool_calls_hourly
WITH (timescaledb.continuous) AS
SELECT time_bucket(INTERVAL '1 hour', occurred_at) AS bucket,
       user_id, repo_name, tool_name_canonical,
       COUNT(*) FILTER (WHERE tool_name_canonical IS NOT NULL) AS tool_calls,
       COUNT(*) FILTER (WHERE error_type IS NOT NULL) AS tool_errors
FROM telemetry_fact_events
GROUP BY bucket, user_id, repo_name, tool_name_canonical
WITH NO DATA;

CREATE MATERIALIZED VIEW agg_skill_invocations_hourly
WITH (timescaledb.continuous) AS
SELECT time_bucket(INTERVAL '1 hour', occurred_at) AS bucket,
       user_id, repo_name, skill_name, skill_source,
       COUNT(*) FILTER (WHERE skill_name IS NOT NULL) AS invocations
FROM telemetry_fact_events
GROUP BY bucket, user_id, repo_name, skill_name, skill_source
WITH NO DATA;

CREATE MATERIALIZED VIEW agg_tokens_hourly
WITH (timescaledb.continuous) AS
SELECT time_bucket(INTERVAL '1 hour', occurred_at) AS bucket,
       user_id, repo_name, gen_ai_request_model,
       COALESCE(SUM(input_tokens), 0) AS input_tokens,
       COALESCE(SUM(output_tokens), 0) AS output_tokens,
       COALESCE(SUM(cache_read_tokens), 0) AS cache_read_tokens,
       COALESCE(SUM(cache_create_tokens), 0) AS cache_create_tokens
FROM telemetry_fact_events
GROUP BY bucket, user_id, repo_name, gen_ai_request_model
WITH NO DATA;

CREATE MATERIALIZED VIEW agg_failures_hourly
WITH (timescaledb.continuous) AS
SELECT time_bucket(INTERVAL '1 hour', occurred_at) AS bucket,
       user_id, repo_name,
       COUNT(*) FILTER (WHERE hook_outcome = 'blocking_error') AS hook_blocks,
       COUNT(*) FILTER (WHERE event_type = 'tool_denial') AS tool_denials,
       COUNT(*) FILTER (WHERE event_type = 'interruption') AS interruptions,
       COUNT(*) FILTER (WHERE error_type = 'tool_error') AS tool_errors
FROM telemetry_fact_events
GROUP BY bucket, user_id, repo_name
WITH NO DATA;
```

`WHERE` clauses inside a CAGG SELECT are restricted (no subqueries, no non-immutable functions), so per-row filters are expressed as `COUNT(*) FILTER (WHERE ...)` instead of an outer `WHERE`. `COALESCE(SUM(...), 0)` ensures null token columns don't propagate.

### Refresh policies

Each CAGG gets two policies:

1. **Live window** — `start_offset INTERVAL '7 days'`, `end_offset INTERVAL '1 hour'`, `schedule_interval INTERVAL '1 minute'`. Keeps the last 7 days hot; the 1h end-offset stops Timescale from refreshing the current (still-filling) hour bucket.
2. **Historical backfill** — `start_offset NULL` (all time), `end_offset INTERVAL '7 days'`, `schedule_interval INTERVAL '1 day'`. Catches late-arriving rows older than the live window.

Amendment (2026-11-12, telemetry migration 034): the live policy now runs every 10 minutes. The 1 hour `end_offset` already bounded freshness, so this costs at most 10 minutes of lag for a tenth of the refresh work. The same migration turns on compression for `telemetry_fact_events` (segment by `session_id`, compress after 30 days); see docs/telemetry-analytics.md section 7.6.

### Backfill at deploy

`CALL refresh_continuous_aggregate(name, NULL, NULL)` cannot run inside Alembic's migration transaction (it commits internally per chunk). The migration creates the CAGGs `WITH NO DATA` and registers policies; the operator (or the orchestrator) runs `infisical run -- uv run python scripts/refresh_telemetry_caggs.py` once after the migration applies. The 1-minute live policy keeps the last 7d hot starting immediately; the script seeds the historical window.

### API contract

Five GET endpoints under `/api/telemetry/agg/*` share a single query-parameter envelope and a single response envelope:

| Endpoint | CAGG | Per-row dimensions | Per-row metrics |
|---|---|---|---|
| `/agg/sessions` | `agg_sessions_hourly` | `user_id`, `repo_name` | `sessions`, `distinct_users` |
| `/agg/tools` | `agg_tool_calls_hourly` | + `tool_name_canonical` | `tool_calls`, `tool_errors` |
| `/agg/skills` | `agg_skill_invocations_hourly` | + `skill_name`, `skill_source` | `invocations` |
| `/agg/tokens` | `agg_tokens_hourly` | + `gen_ai_request_model` | `input_tokens`, `output_tokens`, `cache_read_tokens`, `cache_create_tokens` |
| `/agg/failures` | `agg_failures_hourly` | `user_id`, `repo_name` | `hook_blocks`, `tool_denials`, `interruptions`, `tool_errors` |

Query parameters (`AggQuery`, see `src/neura/server/schemas/telemetry_agg.py`):

- `bucket: 'hour' | 'day' | 'week'` (default `'day'`) — output grain, computed via a second-pass `time_bucket` over the hour-grained CAGG.
- `from` / `to: datetime` — time window. Defaults to the last 7 days. `to <= from` returns 400.
- `user_id: str | None` — accepted but **silently ignored**; the route always scopes to the authenticated user (per-user identity is required). NEURA-650 will introduce an admin-scoped variant.
- `repo_name: str | None` — exact-match filter on the CAGG's `repo_name` dimension.
- `group_by: 'user' | 'repo' | 'tool' | 'skill' | 'model' | 'none' | null` — pivot dimension. `null` preserves every natural dimension; `'none'` collapses every dimension to a single row per bucket. Passing a `group_by` key whose column isn't on the target CAGG returns 422.
- `limit: int` (default 1000, max 10000).

Response (`AggResponse`):

```jsonc
{
  "rows": [
    {
      "bucket": "2026-05-29T00:00:00Z",
      "dimensions": {"user_id": "user-1", "repo_name": "neura"},
      "metrics": {"sessions": 6, "distinct_users": 1}
    }
  ],
  "bucket": "day",
  "from": "2026-05-22T00:00:00Z",
  "to": "2026-05-29T00:00:00Z",
  "total_buckets": 1,
  "total_dimensions": 1
}
```

`COUNT(DISTINCT user_id)` / `COUNT(DISTINCT session_id)` at the CAGG layer can't be re-aggregated losslessly across hourly buckets — the downstream `SUM(sessions)` returns "active session-hours", not "distinct sessions in the window". The Phase 5 dashboard labels these columns accordingly. If a future requirement needs true distinct counts at the day grain, the path is a second CAGG bucketed at the day grain, not a clever rewrite of this one.

## Consequences

### Positive

- Phase 2+ analytics workloads have their own compute / connection budget; OLTP latency on the main DB is unaffected.
- Timescale features (hypertables, continuous aggregates, compression policies) become first-class without a one-off extension flag on the main DB.
- The two-Alembic-trees pattern is documented and repeatable for the next external DB (the next one likely being `events_warehouse` if we ever land a long-retention archive).

### Negative

- Cross-DB FKs are gone. `users` cascade-delete is now an app-level cascade.
- Day-2 deploy runs two `alembic upgrade head` commands instead of one. Operator runbook updated.
- A second pool to monitor in production dashboards. Acceptable; we already monitor 4 (main + design_system + agent_workbench + agent_orchestrator).

### Mitigations

- The repository layer is unchanged by the cutover (Phase C of this PR is a constructor swap, not a code rewrite). The blast radius of the substrate move ends at `bootstrap.py` and the new `telemetry_pool.py`.
- `TELEMETRY_DATABASE_URL` unset gracefully degrades to 503 on the `/api/telemetry/*` routes (existing `_*_repo` getters in `api_telemetry`). No new failure mode.
- The cutover script (`scripts/move_telemetry_to_timescale.py`) is idempotent and dry-run capable; the orchestrator can re-run it without risk.

## Phase 6 — Analytics frontend (NEURA-652)

Frontend surface for the substrate this ADR establishes. The
substrate side is unchanged in Phase 6; the contract that landed in
NEURA-649 (`/api/telemetry/agg/*` with `AggResponse` envelope) and
NEURA-651 (`/parallelism`, `/transitions*`) is consumed verbatim by
the new `/transcripts/analytics` route.

### Surface shape

```
/transcripts                       ← existing repo-grouped landing
/transcripts/analytics             ← new, composer-driven (this phase)
/transcripts/[id]                  ← existing event timeline + new Gantt at top
```

Tab navigation (Repos | Analytics) sits under the top-level
`/transcripts` heading via a shared `TranscriptsTabs` component.
Detail and per-repo routes do not show tabs — the navigation is
intentionally scoped to the two top-level views.

### Composer state model

`ComposerState` = `(primitive, dimension, secondary_dimension?,
window, bucket, viz, filters{repo,user,error})`. The shape is
fully URL-serializable via:

```
?preset=<key>&primitive=<…>&dim=<…>&window=<…>&bucket=<…>&viz=<…>
  &repo=<…>&user_id=<…>&err=1
```

Windows are *relative* strings (`24h`, `7d`, `30d`, `90d`),
resolved to absolute `from`/`to` at fetch time. A shared link sent
yesterday keeps meaning "the last 7 days from when the recipient
opens it" — not a frozen window. Absolute windows are reserved for
chart-bar drilldown state in a later phase.

### Four locked presets (Phase 5.5 sign-off)

| Key                     | Primitive             | Default window | Viz                           | Source files |
|------------------------|----------------------|----------------|-------------------------------|---|
| `tool-skill-roadmap`   | `tool_calls`         | 30d            | Stacked bar + growth rail     | `presets/tool-skill-roadmap.tsx` |
| `team-productivity`    | `sessions`           | 7d (default)   | Line + parallelism + tokens   | `presets/team-productivity.tsx` |
| `failure-mining`       | `failures`           | 24h            | Stacked bar + table + heatmap | `presets/failure-mining.tsx` |
| `per-engineer-coaching`| `sessions` (by user) | 30d            | Line + P50 ghost overlay      | `presets/per-engineer-coaching.tsx` |

The default preset when a user lands cold on `/transcripts/analytics`
is `team-productivity`.

### Chart library

In-repo SVG, no external chart dependency. Recharts was considered
and rejected — every required visual lever (concentric stack radii,
ghost P50 overlays, nested Gantt rows, click-to-filter on bar
segments, error markers) would have forced raw SVG anyway.

The chart palette is keyed off CSS custom properties so dark/light
mode inherits without conditional code paths:

```css
--chart-1 … --chart-6     /* series palette */
--chart-error             /* failure semantics */
--chart-ghost             /* P50 overlay */
```

Each chart implements:
- Width-responsive via a single `ResizeObserver` (`use-resize-width.ts`).
- Tabular-nums on every numeric label so dynamic refresh doesn't
  shift layout.
- `cubic-bezier(0.2, 0, 0, 1)` cross-fades on hover; never
  `transition: all`.
- Hover-dim on non-focused series (opacity-only — composites on the
  GPU without `will-change`).
- `make-interfaces-feel-better` principles: concentric corner radii
  on top stack segments, shadows-over-borders for card depth,
  text-wrap balance on titles + pretty on body copy.

### Gantt — session timeline

`/transcripts/[id]` gains a Gantt at the top of the page (below the
header, above the event stream). The Gantt is built from the
existing `useTelemetryEvents(sessionId)` SWR hook (no new endpoint
required for Phase 6 — `/api/telemetry/transitions?session_id=...`
becomes useful when we add the dependency-arrow overlay in Phase 7).

#### Traversal algorithm

```
depth(e):
  if e.payload.parentUuid is null → 0
  let parent = byId[e.payload.parentUuid]
  if parent is missing             → 0
  if parent.type == "subagent_spawn" → min(MAX_DEPTH, depth(parent) + 1)
  else                              → depth(parent)
```

`MAX_DEPTH = 4` to keep pathological chains readable on the smallest
viewport (iPhone SE, 320px). Each row carries bars that span from
one event's `occurred_at` to the next event in the same
`(type, depth)` bucket. Errors are flagged at the bar level (red
dot + white outline) when any of these is true:
`type == tool_denial`, `type == interruption`,
`payload.is_error == true`, `payload.error` set, or
`type == hook_event && payload.outcome == "blocked"`.

### URL params introduced this phase

| Key        | Type      | Notes |
|------------|-----------|-------|
| `preset`   | enum      | One of the four locked preset keys; omitted when state has been forked from a preset. |
| `primitive`| enum      | `sessions`, `tool_calls`, `skill_invocations`, `tokens`, `failures`, `parallelism`. |
| `dim`      | enum      | Pivot dimension. `time` is implicit and maps to `group_by=undefined`. |
| `dim2`     | enum      | Reserved for heatmap two-axis case. |
| `window`   | enum      | `24h`, `7d`, `30d`, `90d`. |
| `bucket`   | enum      | `hour`, `day`, `week`. |
| `viz`      | enum      | `stacked-bar`, `line`, `area`, `heatmap`, `gantt`, `table`. |
| `repo`     | string    | Maps to backend `repo_name` filter. |
| `user_id`  | string    | Maps to backend `user_id` filter. |
| `err`      | bool/`1`  | Composer "errors only" toggle. |

### What we did NOT ship in Phase 6 (deferred)

- **Sankey transitions heat-map.** Phase 5.5 sign-off marked it a
  stretch; the failures preset ships without it. Will likely land
  as a stand-alone preset in a later phase using
  `/api/telemetry/transitions/aggregated`.
- **Server-side saved presets.** Saved + recent presets live in
  `localStorage` for v1; a server-backed table can move them
  cross-device when there's demand.
- **Admin-override of `user_id` in the analytics URL.** NEURA-650
  carries the admin-override design; today the backend silently
  honors the query param (team-of-3, see-anyone trust model).

## Phase 7 implementation notes (NEURA-653)

Phase 7 is the observability + documentation pass that closes the
NEURA-645 epic. It is intentionally small — no schema changes, no
behaviour changes to the derivation pipeline, no UI changes. The
substrate established in Phases 1–6 is locked.

### `GET /api/telemetry/health`

A single round-trip substrate freshness probe. Lives in
`src/neura/server/api_telemetry.py` under the same
`telemetry_router` (bearer-auth via the shared `API_AUTH_TOKEN`, no
per-user identity required because the response carries only
aggregate plumbing metrics — row counts and timestamps, not
user-scoped rows). Backed by
`TelemetryAggregateRepository.get_substrate_health`, which fires
four cheap queries:

1. `count(*)` on the five primitive tables (`telemetry_events`,
   `telemetry_fact_events`, `telemetry_fact_sessions`,
   `telemetry_fact_parallelism`, `telemetry_fact_transitions`) —
   bounded by chunk count on the hypertables.
2. `now() - max(ingested_at)` on `telemetry_fact_events` — the
   derivation lag. Healthy < 60s; a value growing past 60s for more
   than a minute is the signal that
   `_derive_and_insert_fact_events` is failing per batch.
3. Trailing-24h count of raw events without a paired fact row by
   `source_event_id` — the derivation gap. Non-zero is the cue to
   run `scripts/backfill_fact_events.py` (per Decision 3, the raw
   insert always wins; derivation is the catch-up path).
4. `max(bucket)` on each of the five `agg_*_hourly` CAGGs — the
   refresh-policy freshness. Healthy < 60 min (one schedule_interval
   behind the current hour).

Walks `_CAGG_SPECS` so a future CAGG addition lands in the JSON
without a code change. Returns 503 cleanly when
`TELEMETRY_DATABASE_URL` is unset (same contract as every other
`/agg/*` route).

### Sentry breadcrumbs — deferred (not Phase 7)

Earlier drafts of Phase 7 called for promoting the
`telemetry.fact.*` / `telemetry.session_shape.*` structlog warnings
to `sentry_sdk.capture_exception` breadcrumbs so a paging alert
triggers without a log-scrape. `sentry_sdk` is not currently a
dependency of `neura` (no import anywhere in `src/`, no
entry in `pyproject.toml`). We deliberately did not install it just
for this. Reasons:

- Adding the SDK ripples beyond the telemetry path — it needs a
  DSN, an init in `main.py`, a release/environment tagging
  convention, sampling rates, and a decision about which subsystems
  to instrument (FastAPI app, arq worker, MCP servers, cron jobs).
- The structlog warnings already capture the failure mode the
  Sentry breadcrumb would carry — every signal in the
  `_derive_and_insert_fact_events` / `_update_session_shape` paths
  fires with `exc_info=True` and full context fields.
- The `/health` endpoint plus its lag thresholds give an external
  uptime monitor (Better Stack, Pingdom) the same alerting surface
  without an SDK dependency.

We will ship Sentry as a platform-wide ADR when the request shows
up from a non-telemetry subsystem — until then, structlog +
`/health` are sufficient.

### Documentation

* `docs/telemetry-analytics.md` — operator runbook (substrate map,
  add-a-metric / add-a-preset playbook, OTEL alignment, 7
  operational scars, cutover playbook, observability + Sentry
  deferral). Pairs with this ADR (architecture) — the runbook
  records how to operate and extend what these decisions produced.
* `CLAUDE.md` — Quick Reference now lists the
  `alembic -c alembic_telemetry.ini upgrade head` command, the
  Project Structure tree now lists `src/neura/telemetry/`, and the
  dual-DB callout makes the three-Postgres pattern (main app,
  design-system, telemetry Timescale) explicit for anyone reading
  cold.

## Links

- Parent epic: NEURA-645 — Telemetry analytics substrate
- Phase 1: NEURA-646 — Migrate telemetry_* to Timescale + multi-DB plumbing
- Phase 2: NEURA-647 — fact_events hypertable + EventDerivationService + backfill
- Phase 3: NEURA-648 — fact_sessions + SessionShapeService + stuck-loop detection
- Phase 4: NEURA-649 — Continuous aggregates + `/api/telemetry/agg/*`
- Phase 5: NEURA-651 — fact_parallelism + fact_transitions + endpoints
- Phase 6: NEURA-652 — Analytics frontend (composer + presets + Gantt)
- Phase 7: NEURA-653 — Observability + docs + epic close **(closes this ADR)**
- Operator runbook: [`docs/telemetry-analytics.md`](../telemetry-analytics.md)
- Prior context: NEURA-644 — Telemetry ingestion (the original `053_telemetry_ingestion` migration)
- Daemon: [github.com/abhirupghosh/code-telemetry](https://github.com/abhirupghosh/code-telemetry)
- ADR-0021 (sibling pattern, separate `agent_workbench` schema on the same instance): `0021-agent-workbench-mcp-consolidation.md`

---

*Closed by NEURA-653 (Phase 7) on 2026-05-31. All seven phases of the NEURA-645 epic landed; future widening rides on separate ADRs or tickets.*
