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
last_updated: '2026-11-12'
last_reviewed_at: '2026-05-31'
review_due_at: '2026-08-30'
review_cadence: 90d
human_summary: How the telemetry analytics substrate is laid out, how to extend it
  (new metrics, new presets), the OTEL gen_ai.* mapping, the seven operational scars
  worth keeping, the cutover playbook, where the health endpoint lives, and how session
  text, session digests, the company-brain digest export and the jev repository
  attribution are run.
machine_summary: Operational guide to the substrate's five primitives, derivation
  pipeline, continuous aggregates, MCP analytics endpoints, and dashboard composer.
  Pairs with ADR-0023 (architecture) and NEURA-645 epic (ledger).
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
- date: '2026-11-12'
  author: claude
  change_type: updated
  summary: Added 7.6, migration 034 (telemetry_fact_events compression after 30 days,
    two redundant indexes dropped, live CAGG refresh every 10 minutes), the late-write
    analysis and the decompress path.
  content_changed: true
  reviewers: []
  related_pr: null
- date: '2026-10-13'
  author: claude
  change_type: updated
  summary: 8.2 resolved, database views read the telemetry families on the telemetry
    pool (two-database composition, merged pages, keyset cursor, roots-only sessions,
    orphans behind the lineage filter, child_runs); nothing reads the main-DB copies,
    so the drop is unblocked (8.4, 8.6). Costs at 810k sessions in 8.2.
  content_changed: true
  reviewers: []
  related_pr: null
- date: '2026-10-13'
  author: claude
  change_type: updated
  summary: Added 9.11, agent runs live on their parent's page (roots-only session list by
    default, structural links only, migration 031 as two ADD COLUMNs with the backfill in
    the unflagged id-ranged hourly sweep, bounded ingest refresh, the orphans view and its
    count endpoint, search root lift, cost and timings at 780k rows).
  content_changed: true
  reviewers: []
  related_pr: null
- date: '2026-10-11'
  author: claude
  change_type: updated
  summary: 9.9 repair re-review, a stable pre-image prefix (--preimage-prefix), the
    parallelism refresh read from the pre-image with a refresh-only mode and the
    1970 delete last, the exclusive backfill --until, and the coverage branch arms.
  content_changed: true
  reviewers: []
  related_pr: '447'
- date: '2026-10-11'
  author: claude
  change_type: updated
  summary: Added 9.9, epoch-0 session starts (ingest rule, API null, one-off repair script) and the search branch facet matching the session record.
  content_changed: true
  reviewers: []
  related_pr: null
- date: '2026-10-10'
  author: devin
  change_type: updated
  summary: Documented neutral family-read ownership and the behavior-preserving digest version bump.
  content_changed: true
  reviewers: []
  related_pr: null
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
- date: '2026-10-04'
  author: abhirup
  change_type: updated
  summary: Added session text, session digests and the company-brain digest export.
  content_changed: true
  reviewers: []
  related_pr: null
- date: '2026-10-04'
  author: abhirup
  change_type: updated
  summary: Added the jev repository attribution (migration 028) — the attribution source
    ladder, flags, backfill and evaluation commands, rollback.
  content_changed: true
  reviewers: []
  related_pr: null
- date: '2026-10-05'
  author: abhirup
  change_type: updated
  summary: Repository attribution v2 — the canonical repo catalog, non-catalog values
    as unattributed, --normalize-only, catalog-grouped readers, evaluation labels,
    threshold sweep and --rescore.
  content_changed: true
  reviewers: []
  related_pr: null
- date: '2026-10-05'
  author: abhirup
  change_type: updated
  summary: Claude workflow runs reclassified as workflow_run (migration 029) — what reads
    the kind, what the derived tables do, rollback.
  content_changed: true
  reviewers: []
  related_pr: null
- date: '2026-10-12'
  author: abhirup
  change_type: updated
  summary: Task notifications get their own event speaker (migration 030), the fact-row
    re-stamp script, and rollback.
  content_changed: true
  reviewers: []
  related_pr: null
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
| 4 | `agg_*_hourly` (5 CAGGs)   | Continuous aggregates | Hour-grain `time_bucket` rollups over `telemetry_fact_events` (sessions, tool_calls, skill_invocations, tokens, failures). | Two Timescale policies per CAGG: a **live** one (`start_offset` 7 days, `end_offset` 1 hour, `schedule_interval` **10 minutes** since migration 034, 1 minute before) and a **historical** one (`start_offset` NULL, `end_offset` 7 days, `schedule_interval` 1 day). | The CAGG materialisation SQL (`scripts/refresh_telemetry_caggs.py` for manual catch-up) |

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
  every 10 minutes (migration 034) but deliberately never materialises the most recent
  hour, so the latest bucket trails `now` by roughly 60–120 minutes
  even when everything is healthy. Sustained lag well past ~120
  minutes is the signal that a Timescale refresh policy has stalled —
  run `scripts/refresh_telemetry_caggs.py` and check the policies with
  `SELECT * FROM timescaledb_information.continuous_aggregates;` and
  `SELECT * FROM timescaledb_information.jobs;` (expect **two** policy
  rows per CAGG: the 10-minute live one and the 1-day historical one).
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

### 7.6 Migration 034: fact compression and index trim (operator steps)

**What it changes.** Telemetry revision `034_fact_compression`
(file `034_fact_compression_and_index_trim.py`):

* enables Timescale compression on `telemetry_fact_events`
  (`compress_segmentby = 'session_id'`, `compress_orderby = 'occurred_at
  DESC, source_event_id'`) and adds a compression policy that compresses
  weekly chunks once they are older than **30 days**;
* moves the live refresh policy of the five `agg_*_hourly` CAGGs from every
  minute to every **10 minutes** (the daily historical policies are
  unchanged; freshness was already bounded by the 1 hour `end_offset`);
* drops `ix_telemetry_events_session_seq` (1.4 GB, a duplicate of the
  unique index behind `uq_telemetry_events_seq`) and
  `ix_telemetry_fact_transitions_node_pair_time` (323 MB, never scanned),
  `CONCURRENTLY`, bounded and non-fatal like 014.

The ALTER, the policy and the `alter_job` calls are catalog changes. The
compression itself happens in the background job, one chunk per
transaction, after the deploy. Expected effect: the two drops return about
1.7 GB at once; compression shrinks the ~10 GB of fact chunks older than 30
days to a fraction of that (Timescale typically reaches several-fold on
this kind of low-cardinality data, and compressed chunks do not carry the
6.3 GB of row indexes). Measure it rather than trusting the estimate:

```sql
SELECT pg_size_pretty(before_compression_total_bytes) AS before,
       pg_size_pretty(after_compression_total_bytes)  AS after
FROM hypertable_compression_stats('telemetry_fact_events');
```

**Before the deploy.** 034 was rehearsed on 2026-11-12 against the
production schema and Timescale catalog (same image, extension 2.27.1) with
sampled and synthetic fact rows: the ALTER is accepted with the stored
generated column `is_error`, the policy compressed a 1.2M-row weekly chunk
from 602 MB to 70 MB in about 7 s (its rows were copies of two real
sessions, so expect a lower ratio on production data), and the downgrade and a second upgrade
round trip cleanly. Two things the rehearsal changed: the revision id is
`034_fact_compression` (alembic's `version_num` is `varchar(32)`), and the
live CAGG jobs are found by the CAGG view name.

**The first compression run.** A new compression policy runs as soon as it
commits, which would put the first pass (every chunk older than 30 days,
roughly 10 GB of reads and writes) at deploy time. 034 therefore creates the
policy on a fixed daily schedule at 04:00 UTC, with its first run the next
04:00 UTC after the deploy, inside the quiet 03:00 to 16:00 UTC window. No
pause is needed. To watch the first pass, run it by hand earlier in the
window instead:

```sql
SELECT job_id, next_start FROM timescaledb_information.jobs
WHERE proc_name = 'policy_compression' AND hypertable_name = 'telemetry_fact_events';
CALL run_job(<job_id>);  -- in the 03:00 to 16:00 UTC window
```

**Late writes.** Facts can land in compressed chunks: a laptop's daemon
uploads its whole history on first run and catches up after being offline,
and repository attribution re-stamps a session's facts
(`UPDATE … WHERE session_id = …`). Timescale 2.11+ handles both; the update
filters on the `segmentby` column, so only that session's batches are
decompressed. The insert is the weaker case: neither unique key
(`(event_id, occurred_at)`, `(source_event_id, occurred_at)`) contains
`session_id`, so the uniqueness check can only narrow compressed batches by
their `occurred_at` range, and a history walk over a busy old window may need
more than `timescaledb.max_tuples_decompressed_per_dml_transaction` (100000)
decompressed rows. A fact insert that fails there stays inside its SAVEPOINT:
the raw event still lands, `telemetry.fact.insert_failed` is logged and
`/health` shows `derivation_gap_count`. Watch for that after a new laptop or
a reinstall starts uploading; close the gap by decompressing the affected
window (below) and running `scripts/backfill_fact_events.py --since … --until …`.
In the rehearsal a 1000-fact batch spread over a compressed 1.2M-row week, and its full `ON CONFLICT` replay, each took about 0.5 s and stayed under the limit. Bulk rewrite scripts over old windows
(`rederive_token_usage.py`, `restamp_task_notification_speaker.py`,
`backfill_telemetry_repo_attribution.py`) should decompress the window
first, or set `timescaledb.max_tuples_decompressed_per_dml_transaction = 0`
for their session:

```sql
SELECT decompress_chunk(c, if_compressed => true)
FROM show_chunks('telemetry_fact_events', newer_than => '<from>', older_than => '<to>') c;
```

The policy recompresses them on its next run.

**Deleting old sessions.** No application path deletes `telemetry_sessions`
or `telemetry_events` rows, but an operator purge cascades into the facts on
`source_event_id`, which is not the `segmentby` column, so it decompresses the
session's whole chunk. In the rehearsal deleting one old session failed at the
100000 limit (also after deleting its facts by `session_id` first); with the
limit at 0 it took about two minutes and left the chunk decompressed until
the next policy run. Purge in the quiet window:

```sql
BEGIN;
SET LOCAL timescaledb.max_tuples_decompressed_per_dml_transaction = 0;
DELETE FROM telemetry_sessions WHERE id = '<session id>';
COMMIT;
```

A future CHECK widening on
`telemetry_fact_events` (the 030 pattern) must be tried on a copy with
compressed chunks first.

**After the deploy.** The migration logs a warning when it re-times other
than five live jobs. Check by hand that each view has one 10 minute and one
1 day refresh job:

```sql
SELECT c.view_name, j.schedule_interval FROM timescaledb_information.jobs j
JOIN timescaledb_information.continuous_aggregates c
  ON c.view_schema = j.hypertable_schema
 AND c.view_name = j.hypertable_name
WHERE j.proc_name = 'policy_refresh_continuous_aggregate' ORDER BY 1, 2;
```

Also check the boot log for `telemetry migration 034: could not drop`; a
skipped drop is finished by hand with `DROP INDEX CONCURRENTLY IF EXISTS`.

**Rollback.** The cheap one is pausing the compression job
(`alter_job(<job_id>, scheduled => false)`). The full one is
`alembic -c alembic_telemetry.ini downgrade 033_efficiency_inputs` from the
current release, by hand, not at boot: it restores the 1 minute cadence,
decompresses every chunk (needs free disk about the size of the uncompressed
table, and time), turns compression off and rebuilds both indexes
`CONCURRENTLY` with no lock or statement timeout (minutes on a 21M-row
table). It can be rerun after a partial run.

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

### 8.2 Resolved: nothing reads them any more (2026-10-13)

Until 2026-10-13 one reader was left: `DatabaseViewRepository`
(`/api/database-views`, `/api/database-rows/*`, the "Open as table"
surface at `/transcripts/all`) was constructed on the main pool and its
`telemetry_session` / `telemetry_event` / `telemetry_fact` fragments,
evidence reads and project-link materialization selected the main-DB
copies, so that surface showed stale rows (and `telemetry_fact`, whose
table exists only on Timescale, could not run at all).

Now:

- `neura.bootstrap` builds `DatabaseViewRepository(db_pool,
  telemetry_db=telemetry_db_pool)`. Every telemetry SQL fragment lives in
  `src/neura/db/repositories/database_views_telemetry.py`
  (`DatabaseViewTelemetrySource`), constructed only from that pool;
  `database_views.py` names no telemetry table. With
  `TELEMETRY_DATABASE_URL` unset the telemetry families list nothing;
  they never fall back to the copies.
- **Composition.** The families of one view are split by database. Each
  database runs the same candidate CTE, compiled filter, `ORDER BY` and
  `LIMIT n + 1`, plus its own count, group and facet queries,
  concurrently. Pages are merged in Python on the sort-key values each
  database ordered by (`_sort_<n>` columns; text sorts compare under
  `COLLATE "C"` on both databases, which is Python's code-point order),
  so the merged page is exactly the first `n` rows of the combined order.
  Totals, groups and facets are summed. `next_cursor` is an opaque keyset
  position (sort values, family, id, and the sort it was taken under); the
  next request asks each database for rows strictly after it. Cursor pages
  return rows and `total` only; facets and groups came with the first page.
- **Scope.** Personal: the owner's `user_id` on the telemetry DB.
  Project: the project's linked `telemetry_session` ids are read on the
  main DB first (the 50,000 most recently linked; past that the response
  carries a notice instead of failing), and the telemetry DB admits the
  **family root** of every linked session
  (`s.id IN (SELECT COALESCE(lineage_root_id, id) ... WHERE id = ANY(linked))`),
  the transcripts list's family match. An orchestrator started outside the
  repository whose subagents worked inside it is the project's row; its
  events and facts are the project's too. **Decision:** a project admits
  the whole family of any linked session. A family never crosses owners
  (lineage is matched within one user and tool), so this only ever adds
  the linked session's own owner's launcher and siblings, which the
  project could already see as team-readable telemetry (D2). Evidence uses
  the same scope (a root reached through a linked descendant is
  readable). Link materialization writes each repo-attributed session's
  own id and its family root (so a child that later detaches keeps its
  own link), and it skips unchanged rows (`IS DISTINCT FROM`) so ingest
  does not rewrite them.
  Annotations stay on the main DB and attach to the merged page (under the
  row's canonical id).
- **Agent runs.** `telemetry_session` rows are roots only by default,
  with the predicate `GET /api/telemetry/sessions` uses
  (`is_top_level_sql` and `NOT launched_sql`, no `memory:` rows). A view
  that filters on `lineage` (`root` / `orphan`) or `orphan_reason` sees
  orphans; on the SQL path the `lineage` facet always reports the orphan
  count so the filter is discoverable (the annotation path, which filters
  in Python, does not add it). `child_runs` counts each root's direct
  lineage children for the page. Events are kept and attributed to the
  session whose page shows them: `session_id` is the family root
  (`COALESCE(lineage_root_id, id)`), so a saved view filtering on a
  subagent's own id now matches nothing; filter on its root. Fact rows
  are hourly aggregates with no session identity and keep every session's
  work. **Filters match the root's own row**: unlike the transcripts list,
  whose facets match a family when any member matches, a database-view
  filter on `telemetry_session` (repository, status, dates) tests the
  root's own values only.
- **Redaction (D2).** Rows and evidence are team-readable, so every
  payload goes through the transcripts API's redaction for every viewer,
  the owner included. An event's `payload_summary` is computed for the
  returned page only, redacted key-aware before it is cut
  (`neura.database_views.telemetry_redaction`); it is not filterable,
  sortable or faceted, so no query reads raw payload text. A payload over
  64 KiB is summarised from a bounded structural projection built in SQL
  (first 50 top-level keys; nested objects, arrays and strings over 240
  characters as placeholders; a pair-name-shaped string under a `...name`
  / `...key` key is kept whole up to 2048 characters), never from a raw
  text head, so a secret is still recognised by its key or sibling. A pair
  whose name the projection hid (a placeholder, or a key past the limit)
  fails closed: its value is redacted. A parity test holds the summary of
  every projected corpus payload to hide each secret the whole-payload
  redactor removes. Evidence payloads are redacted
  whole, at most 20 events per session (the transcripts API's
  full-payload cap); evidence returns named columns (no first-prompt
  preview, no idempotency key).
- **Protecting ingest.** The telemetry pool is the ingest pool. View reads
  on it run in a read-only transaction under `SET LOCAL
  statement_timeout` (20 s; the API answers 503 with a hint to narrow the
  view), at most 3 at a time per process (waiting at most 10 s for a
  slot), and a whole rows request has 25 s; each limit answers 503.
  Evidence reads are gated the same way and answer 503 when the telemetry
  DB is unreachable. Event and fact rows are bounded on indexed columns
  before any row is built: by a pinned session (`session_id` eq / in),
  else by the filter's top-level date conjuncts (Occurred, Bucket,
  Started or Created, Finished or Last Event; after sets the lower bound,
  before the upper, equality both; each pushed down as a superset), and
  with no lower bound by a 7-day window ending at the upper bound or now,
  which the notice names. Date filter values must be ISO dates or times
  (`epoch`, `today` and the like are refused with 422).
  Unique-valued text fields (name, external id, base commit, payload) are
  no longer faceted. A failure on one database cancels the other's query.
  If the telemetry DB is down the view returns its other rows with
  `partial: true` and a notice (no `next_cursor`).
- `materialize_telemetry_session_project_links` reads candidate sessions
  on the telemetry DB and matches/upserts them on the main DB. Before
  this, sessions uploaded since the NEURA-646 cutover were never linked to
  projects; `scripts/backfill_database_view_project_links.py` links them
  (keyset over session ids, idempotent, resumable with `--after-id`):

  ```bash
  railway ssh -s neura-api -- /app/.venv/bin/python \
      scripts/backfill_database_view_project_links.py --dry-run
  railway ssh -s neura-api -- /app/.venv/bin/python \
      scripts/backfill_database_view_project_links.py
  ```

Cost on a synthetic 810k-session telemetry DB (the 780k shape from
section 9.11 plus 30k orphans and `codex exec` runs; ~370k extra events
for the measured user; 5k browser runs per user on the main DB; JIT off;
best of 3). Default view: `telemetry_session` + `browser_run`, newest
first, 100 rows.

| View | Shape | First page | Load more |
|---|---|---|---|
| Default `/transcripts/all` (stale main copy before: 428 ms) | one of 30 users (~16k sessions) | 264 ms | 120 ms |
| Orphans (`lineage = orphan`) | same | 87 ms | |
| Events, default 7-day window (unbounded before: 3.8 s) | same user, 370k events | 0.53 s | 0.29 s |
| Default view (stale main copy before: 9.7 s) | one user owning all 810k (320k roots) | 7.4 s | 3.1 s |
| Orphans | same | 1.4 s | |
| Project view, 100k links (50k read) | | 2.0 s | 1.1 s |

The two databases answer concurrently, so a first page costs about the
slower partition. Cost is linear in the view's candidate rows: every
candidate's `row_values` is built to sort and facet it (inherited from
the single-database design); the facet query dominates very large first
pages. Telemetry fragments are fenced (`OFFSET 0`) so the view's own
filter runs after the scope and lineage column predicates (without that
the orphans view of the 810k-session owner took 12.5 s). Capping facet
buckets in SQL is a possible follow-up.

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
across the two readings means no inserts landed in between. Since §8.2
was resolved, `seq_scan` / `idx_scan` should stop climbing once the
release is deployed; a climb after that means a reader this repository
does not know about (a script, a BI tool), and is the signal to find it
before dropping anything.

### 8.4 Preconditions for the drop

All of the following must hold:

1. §8.2 is resolved: no module reads the main-DB copies. **Met on
   2026-10-13:** the guard test `tests/test_telemetry_main_db_guard.py`
   no longer allowlists `src/neura/db/repositories/database_views.py`,
   and it pins that bootstrap hands `DatabaseViewRepository` the
   telemetry pool. The drop is unblocked on the code side; preconditions
   2 and 3 are production checks still to run after that release deploys.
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
migration.** Production emptiness is unverified from here. What shipped
first was the guard test and this plan; the 2026-10-13 change (§8.2)
removed the last reader. The drop migration (§8.5) is a separate change,
to be written once preconditions 2 and 3 are confirmed in production.

## 9. Session knowledge: session text, digests and the brain export

Three derived layers sit on top of the raw event log and turn coding sessions
(Claude Code, Codex, Grok) into something a teammate, an agent or the company
brain can read. Each is recomputable from the layer under it; none is a
source of truth.

```
telemetry_events (L0, raw)
  └─ hourly :57 projection ──► telemetry_session_text      (L1, migration 024)
       ├─ hourly :07 digests ──► telemetry_session_digests  (L2, migrations 025-027)
       │    ├─ search, GET …/digest, get_session_digest, /transcripts UI
       │    └─ GET /api/telemetry/export/digests ──► company-brain collector
       └─ hourly :12 jev ──► repo attribution (§9.7, migration 028)
```

### 9.1 Decisions this follows (locked 2026-10-03)

| # | Decision | What it means here |
|---|---|---|
| D1 | Summaries are team-visible automatically | Every digest shows in the team view and goes to the company brain. No opt-out. |
| D2 | The team sees everything — summaries, redacted session text **and raw transcripts** | Transcript reads (`/sessions*`, the conversation view, search, the workbench MCP) are open to every active user; writes and admin routes are unchanged. No private toggle, opt-out or share links until the team is 10+. The `visibility` column on 024 / 025 (default `'team'`) is reserved for those controls and is **not read anywhere** — do not mistake it for enforcement. |
| D5 | Coding sessions only | Neura's own `/chat` is out of scope. |
| — | The brain gets summaries only, never transcripts | Signal, not privacy: about 97% of raw bytes are tool output and duplicate streams. The export serves digests and nothing else. |
| — | Redaction is mandatory on everything derived | L1 text, digests and the export are redacted (`neura.telemetry.redaction`, `[REDACTED:<kind>]`), and raw tool output rendered to any viewer goes through the same redactor. Scrubbing stored L0 rows and rotating leaked credentials is a separate task — nothing here rewrites `telemetry_events`. |

D3 (customer data in digests is allowed; the brain is internal) and D4
(headless `codex exec` / `grok_agent` runs are not digested unless spawned
inside a human family) stand as recommended.

### 9.2 L1 session text (migration 024)

`telemetry_session_text` holds one row per natural-language unit — a human
prompt, a parent agent's brief to a subagent, assistant text, a Claude
compaction summary, readable reasoning (`speaker`) — redacted, with a stored
`tsvector` behind a GIN index. Tool output, harness metadata, injected
context and the duplicate streams (Claude `toolUseResult`, Codex
`item_completed` and `replacement_history`) are dropped; encrypted reasoning
is skipped. `telemetry_session_text_state` is the per-session watermark,
family root and retry queue. Rows carry the rule version that produced them
(`EXTRACTION_VERSION` + `REDACTION_VERSION`); rows under an older version are
never served and are re-projected.

- **Job:** `process_session_text`, hourly at :57, behind
  `TELEMETRY_ROLLUPS_ENABLED`.
- **Backfill (resumable):**

  ```bash
  infisical run -- uv run python scripts/backfill_session_text.py                 # everything not yet current
  infisical run -- uv run python scripts/backfill_session_text.py --since 2026-09-01
  infisical run -- uv run python scripts/backfill_session_text.py --incremental   # what the cron does
  infisical run -- uv run python scripts/backfill_session_text.py --rebuild       # force a re-projection
  ```

  Run a plain backfill right after deploying a release that bumps
  `EXTRACTION_VERSION` or `REDACTION_VERSION`; until it finishes, search
  answers `body_scan="partial"` with a `stale_sessions` count.
- **Readers:** `GET /api/telemetry/sessions/search` (family-level full-text
  search, `scope=team` by default, filters for user, repo, branch, tool,
  speaker, date and has-PR), `GET /api/telemetry/sessions/{id}/search`, and
  the workbench MCP's `search_transcripts`.

### 9.3 Digests (migrations 025, 026)

Digest and repository-attribution loaders share the bounded L1 read primitives in
[`session_family_read.py`](../src/neura/telemetry/session_family_read.py): the
read-only transaction with a 60-second statement timeout, family-index readiness,
projection catch-up filtering and ordered head/tail text window. `UnitWindow`
records both the number of unread units and where the gap belongs. Consumers
still own membership queries, evidence/facts, redaction, prompts and persistence.
The window loader uses the caller's read transaction; catch-up filtering owns its
own bounded transaction, as before.

Digest prompt version **2** records this ownership refactor in the source-based
fingerprint contract; selection limits, SQL clipping and rendered input semantics
are unchanged. Both the prompt and input fingerprints remain pinned by tests,
including the shared loader and its limits/types. The version bump does not
request regeneration: existing eligibility and explicit regeneration controls
still apply. No backfill or regeneration is part of this refactor.

`telemetry_session_digests` holds one LLM-written page per human session
family (a root and every subagent under it), keyed by the family root: title,
goal, outcome, decisions, dead ends, gotchas, follow-ups, artifacts (repos,
branches, PRs, commits, files — from the fact tables, never from the model)
and the rendered `summary_md`. The model's answer is validated and redacted
again before it is stored. A family is digested once it has been idle for
`TELEMETRY_DIGEST_IDLE_MINUTES` and holds text the stored digest did not
cover, so a family that resumes is digested again. Calls go through the
Vercel AI Gateway with zero data retention.

| Setting | Default | Service | Effect |
|---|---|---|---|
| `TELEMETRY_ROLLUPS_ENABLED` | off | `neura-worker` | Gate for both hourly jobs (L1 projection and digests). |
| `TELEMETRY_DIGESTS_ENABLED` | **off** | `neura-worker` | Digest generation. **Spends money.** While off, the hourly tick still re-redacts stored digests and drops orphaned ones (no model calls). |
| `AI_GATEWAY_API_KEY` | — | `neura-worker` | Gateway key; without it generation reports `gateway_unconfigured`. |
| `TELEMETRY_DIGEST_MODEL` | `moonshotai/kimi-k3` | `neura-worker` | Model id on the gateway. |
| `TELEMETRY_DIGEST_IDLE_MINUTES` | 120 | `neura-worker` | How long a family must be quiet. |
| `TELEMETRY_DIGEST_DAILY_TOKEN_BUDGET` | 4,000,000 | `neura-worker` | Input + output tokens per UTC day, shared by the job and the backfill. |
| `TELEMETRY_EXPORT_TOKEN_HASH` | empty (export off) | `neura-api` | SHA-256 hex of the collector's bearer (§9.4). |
| `APP_PUBLIC_BASE_URL` | `https://neura.abhirupghosh.com` | `neura-api` | Base of the Neura URLs in the export and the MCP. |

- **Job:** `process_session_digests`, hourly at :07 (ten minutes after the
  projection it reads). At most 40 families per run, 4 calls at a time,
  under the daily cap; failures back off exponentially and the job gives up
  on a family after 6 attempts until it has new activity.
- **Backfill** (refused unless `TELEMETRY_DIGESTS_ENABLED` is set, except
  `--dry-run`):

  ```bash
  infisical run -- uv run python scripts/backfill_session_digests.py --dry-run   # families + token estimate, no calls
  infisical run -- uv run python scripts/backfill_session_digests.py --limit 20
  infisical run -- uv run python scripts/backfill_session_digests.py --max-tokens 50000000
  infisical run -- uv run python scripts/backfill_session_digests.py --retry-failed
  infisical run -- uv run python scripts/backfill_session_digests.py --regenerate  # older prompt versions too
  ```

  Exit 3 means the token budget stopped the run (re-run to continue); exit 1
  a family failed, the lock is held, the gateway refused or stayed down, a
  read timed out, or the 026 index is missing.
- **Readers:** `GET /api/telemetry/sessions/{id}/digest` (any member resolves
  to the family root), cross-session search (a digest's title replaces the
  preview, and its `tsv` takes part in ranking), the workbench MCP's
  `get_session_digest`, the digest panel on the session page and digest
  titles in session lists.
- **Operating 026 and rolling back 025 / 026:** §7.4.

### 9.4 The digest export feed (migration 027)

`GET /api/telemetry/export/digests` is how the company brain pulls digests.
The collector (`company-brain/tools/code_sessions_ingest.py`, run by Hermes)
keeps a cursor, asks for what changed since, and writes one source record per
family under `01-sources/code-sessions/`. Code:
`src/neura/server/api_telemetry_export.py`.

**Auth.** A dedicated service bearer — not a person's API token and not the
shared `API_AUTH_TOKEN`, both of which get 401 here. The API holds only the
token's SHA-256 hex digest in `TELEMETRY_EXPORT_TOKEN_HASH`; the request's
bearer is hashed and compared in constant time. While the setting is empty
the route answers 503, so it ships dormant. Mint a token and store its hash
without printing either. The `nte_` prefix (not hex) keeps a token from ever
looking like the 64-hex hash it is stored as:

```bash
token="nte_$(openssl rand -base64 32 | tr '+/' '-_' | tr -d '=')"
infisical secrets set --env=prod \
  TELEMETRY_EXPORT_TOKEN_HASH="$(printf '%s' "$token" | sha256sum | cut -d' ' -f1)"
# Put $token in the collector's secret store as NEURA_TELEMETRY_EXPORT_TOKEN, then:
unset token
```

Then redeploy `neura-api`; the setting is read once at process start, so
setting, changing or unsetting it does nothing until that redeploy.
**Rotation:** the setting takes a comma-separated list — add the new hash next
to the old one (`TELEMETRY_EXPORT_TOKEN_HASH="$old,$new"`, not the `set`
above, which would replace the old hash mid-rotation), switch the collector,
then remove the old hash. Redeploy `neura-api` after each change; the old
token stays valid until that redeploy. An entry that is not 64 hex characters
is ignored and never compared, with one warning per process:
`telemetry_export.plaintext_token_in_hash_setting` when it starts with `nte_`
(the token itself pasted where its hash belongs — rotate it, since it now sits
in a setting nobody treats as secret), `telemetry_export.malformed_token_hash`
otherwise. A token minted without the prefix (an older `openssl rand -hex 32`
one) is 64 hex characters, so pasted by mistake it is taken for a hash and the
collector gets 401 with no warning; mint replacements with the recipe above.

**Request.** `since` is the opaque cursor from the previous page (omit it, or
send it empty, to start from the beginning); `limit` is 1–200 (default 50). One collector is
expected; the route allows 120 requests a minute.

```bash
curl -fsS -H "Authorization: Bearer $NEURA_TELEMETRY_EXPORT_TOKEN" \
  "https://api.neura.abhirupghosh.com/api/telemetry/export/digests?limit=50&since=$CURSOR"
```

**Response.**

```jsonc
{
  "items": [
    {
      "kind": "digest",
      "family_root_session_id": "0b4f3a52-3c35-4f3e-9d63-6b8f0c1d2e3a",
      "changed_at": "2026-10-04T09:12:31.204118Z",
      "cursor": "…",
      "url": "https://neura.abhirupghosh.com/transcripts/0b4f3a52-3c35-4f3e-9d63-6b8f0c1d2e3a",
      "digest": {
        "title": "…", "goal": "…",
        "outcome": "shipped",  // shipped | partial | abandoned | exploratory | unknown
        "summary_md": "# …",
        "decisions": [{"what": "…", "why": "…", "alternatives_rejected": ["…"]}],
        "dead_ends": [{"tried": "…", "why_failed": "…"}],
        "gotchas": [{"symptom": "…", "cause": "…", "fix": "…"}],
        "follow_ups": ["…"],
        "artifacts": {
          "repos": ["abhirupghosh/neura"], "branches": ["…"],
          "prs": [{"repo": "abhirupghosh/neura", "number": 412,
                   "url": "https://github.com/abhirupghosh/neura/pull/412",
                   "confidence": "high"}],
          "commits": [{"sha": "abc1234", "repo": "…", "branch": "…"}],
          "files_touched": ["…"]
        },
        "owner": {"user_id": "…", "name": "…", "email": "…@abhirupghosh.com"},
        "tool": "claude", "repo": "abhirupghosh/neura",
        "repo_owner": "abhirupghosh", "repo_name": "neura", "branch": "…",
        "model": "…", "prompt_version": "1", "generated_at": "…",
        "source_watermark": "…", "source_sessions": 3,
        "family_started_at": "…", "family_last_activity_at": "…"
      }
    },
    {
      "kind": "deleted",
      "family_root_session_id": "8d0e6a1b-7a5c-4f1d-b2e3-9c4d5e6f7a8b",
      "changed_at": "2026-10-04T09:40:02.517730Z",
      "cursor": "…",
      "url": "https://neura.abhirupghosh.com/transcripts/8d0e6a1b-7a5c-4f1d-b2e3-9c4d5e6f7a8b",
      "digest": null
    }
  ],
  "next_cursor": "…",
  "rewind_cursor": "…",
  "has_more": false,
  "horizon": "2026-10-04T09:45:00.000000Z"
}
```

**Semantics the collector relies on.**

- **Change order, not generation order.** Items are ordered by
  `(changed_at, family_root_session_id)`. `changed_at` is stamped by a
  trigger on *every* write to a digest row: a re-digest, and also the hourly
  re-scrub after a redaction rule change — so text a newer rule removes
  reaches the brain too. `generated_at` is when the model wrote the page.
- **Upsert by `family_root_session_id`.** A family appears again whenever its
  digest changes; replace the page, never append a second one.
- **Tombstones.** `kind: "deleted"` means the family's digest was removed —
  its root turned out to be another session's child, and that family's
  digest now covers it, or the substrate purge wiped it (below). Drop the
  page. Writing a digest for the root again removes the tombstone, so a
  family is never both live and deleted.
- **Content is redacted and digest-only.** A row still stored under an
  older redaction version is redacted again on the way out, and the
  top-level `repo_owner`, `repo_name`, `branch` and `repo` are redacted
  structurally, as `artifacts` are. Neither L1 text nor raw events are ever
  exported.
- **`outcome` is a closed vocabulary:** `shipped`, `partial`, `abandoned`,
  `exploratory` or `unknown`. It is typed as a string so an unexpected stored
  value cannot fail the page; treat anything else as `unknown`.
- **Owner name and email are a snapshot, not change-tracked.** `owner.name`
  and `owner.email` are looked up in the main DB when the page is served;
  a rename does not move `changed_at`. It reaches the brain only when the
  family's digest next changes, and re-reading the same item later can
  return newer owner details under the same `changed_at`.
- **Settle window.** Only changes stamped at least 300 s
  (`SETTLE_SECONDS`) before the database clock are served (`horizon`), and
  both tables are read in one snapshot. 300 s is a margin, not a guarantee:
  every digest and tombstone write is bounded after its stamp (30 s per
  statement, 60 s idle between statements or before `COMMIT`, past which
  Postgres rolls it back — 180 s at worst), except the substrate purge,
  whose `TRUNCATE` holds `ACCESS EXCLUSIVE` on the digest table from before
  its tombstones are stamped until it commits, so no later-stamped change
  can commit ahead of them. Nothing on the server bounds the `COMMIT`
  itself (`statement_timeout` is disarmed before it runs), so a `COMMIT`
  stalled past the window (synchronous replication, a slow fsync) can still
  land behind a cursor already handed out. `rewind_cursor` (next bullet)
  widens the margin by one more settle window past the last item; a
  `COMMIT` stalled longer than that is still missed, and only a periodic
  re-read from an older cursor or from the beginning picks it up. Expect a
  fresh digest in the feed about five minutes after it is written.
- **Resuming.** Cursors are opaque; never build or edit one. Within a run,
  follow `next_cursor` while `has_more` is true (an empty page returns the
  `since` it was given; `null` on a first run). At the end of a run persist
  the last page's `rewind_cursor` alongside its `next_cursor`, and start the
  next run from `rewind_cursor`: it is `next_cursor` moved back one settle
  window, so each run re-reads the five minutes before its last item and
  picks up a write whose `COMMIT` landed behind the cursor by less than
  that. It is one more bounded window, not a guarantee: as a backstop,
  re-read periodically (say daily) from an older cursor or from the
  beginning. An empty page asked from a rewind cursor returns that same
  rewind cursor, so quiet runs do not walk the resume point back.
- **One collector run at a time.** Runs must be single-flight (for
  example `flock` on the cursor file). For one reader applying pages in
  order, the repeats are idempotent (an upsert or a delete by key), and
  re-reading from an older cursor, or from the beginning, is safe: each
  family appears once, in its current state, at its latest change. Two
  overlapping runs break that: one can apply a stale digest after the other
  applied that family's newer tombstone, bringing back a purged page the
  feed never retracts. A re-read restores content, but it cannot retract a
  page for a delete the feed never recorded: digests deleted while 027 was
  downgraded (§9.6) leave no tombstone, so recovering from that needs the
  brain's pages cleared too.

**Errors.** Branch on the `X-Neura-Export-Error` header, never on the
`detail` wording. Every error the route raises carries it; the retryable
ones also carry `Retry-After` (seconds). Nothing is ever skipped on an
error, so retrying from the same cursor loses nothing.

| Status | `X-Neura-Export-Error` | `Retry-After` | Meaning | Collector |
|--------|------------------------|---------------|---------|-----------|
| 400 | `invalid_cursor` | — | `since` is not a cursor this feed issued | Fix the stored cursor |
| 401 | `unauthorized` | — | Missing or wrong service bearer | Page an operator |
| 422 | (none) | — | `limit` out of range (request validation) | Fix the request |
| 429 | `rate_limited` | 60 | Past the request cap | Retry after the delay |
| 503 | `not_configured` | — | Export token hash unset, telemetry DB not wired, or the main-DB owner lookup not wired | Page an operator |
| 503 | `unavailable` | 60 | Telemetry DB unreachable or out of connections/resources, a read timeout, migration 027 not applied yet, or the owner lookup failed | Retry after the delay |
| 503 | `row_unservable` | — | One stored digest blocks the feed (below) | Page an operator |

A `row_unservable` 503 (detail `Digest <root> cannot be served; see logs`)
is not transient: that family's stored digest will not decode, re-scrub or
validate, and the feed stops at it rather than skip it (the cursor would
pass it for good) or serve it unredacted. The API logs
`telemetry_export.row_unservable` with the root, its `changed_at` and the
error type. It needs an operator: delete that family's row from
`telemetry_session_digests`. The delete leaves a tombstone, so the feed moves
on and the brain drops the page, and the family is eligible for the digest
job again.

**Substrate purge.** The purge (`POST /api/telemetry/admin/purge`)
`TRUNCATE`s the digest table through `CASCADE`. `TRUNCATE` fires no row
trigger, so a `BEFORE TRUNCATE` statement trigger (027) tombstones every
digest first; the tombstone table is not truncated and has no foreign key,
so those tombstones survive. The collector therefore sees a `deleted` item
for every pre-purge family and drops its page, including content purged
because it leaked something. The re-ingested history gets new session ids
and comes back as new families; no manual reset of the brain is needed.

### 9.5 Turning it on

1. Deploy; `alembic -c alembic_telemetry.ini upgrade head` (run by the boot
   command) applies 024–027. For a large L1 corpus pre-build the 026
   indexes first (§7.4).
2. Run the L1 backfill (§9.2), then set `TELEMETRY_ROLLUPS_ENABLED` on
   `neura-worker` if it is not already on.
3. `backfill_session_digests.py --dry-run` to see the bill; set
   `AI_GATEWAY_API_KEY`, then `TELEMETRY_DIGESTS_ENABLED` on `neura-worker`
   (and optionally a bounded `--limit` backfill).
4. Mint the export token and set `TELEMETRY_EXPORT_TOKEN_HASH` on
   `neura-api` (§9.4); check with the curl above.
5. Install the collector's cron on the Hermes host — a separate,
   human-approved step in the `company-brain` repo.

### 9.6 Rolling back 027

Unset `TELEMETRY_EXPORT_TOKEN_HASH` and redeploy `neura-api` to stop the feed
(503) without touching the schema; until that redeploy the old token still
works. To remove 027 itself, downgrade **from the current image first**
(the previous image does not know the revision and its boot would fail, as in
§7.4), then redeploy the previous one:

```bash
infisical run -- uv run alembic -c alembic_telemetry.ini downgrade 026_session_digest_indexes
```

This drops `changed_at`, the tombstone table and the four triggers; digests
stay. While 027 is down the hourly job keeps deleting orphaned digests (and a
purge keeps truncating them) with nothing recording it, and the tombstones
already recorded are lost. A re-read alone cannot retract those pages, so
when 027 comes back reset both sides: clear the brain's
`01-sources/code-sessions/` pages **and** the collector's cursor, then let the
collector re-read from the beginning, which rebuilds exactly the families
that still have a digest.

### 9.7 Repository attribution with jev (migration 028)

Deterministic attribution names a session's repository from where it ran and
what it touched. It cannot name one for a session started in a multi-repo
root (`~/code`, `~`, `~/data/code`, `/tmp`) or one whose events carry no cwd —
on 2026-10-04 that was 767 of 1,061 human root Claude sessions, and the
deterministic backfill (`scripts/backfill_telemetry_repo_attribution.py`)
recovered none of them. The transcript still says what was worked on, so the
jev evaluation model (`typesafe-ai/jev`, $0.042 / 1M input tokens, always zero
data retention) is asked once per human session family. Code:
`src/neura/telemetry/repo_attribution.py` (state, candidates, questions,
decision), `repo_attribution_derivation.py` (job, writes, normalization,
evaluation), `repo_catalog.py` (the canonical repository catalog, §9.7.1).

**The attribution ladder** (`REPO_SOURCE_RANKS`): a strictly higher rank
replaces a stored value, so jev only ever fills an empty slot and anything
deterministic that arrives later replaces it.

| Rank | `repo_source` | Evidence |
|---|---|---|
| 4 | `git_remote`, `git_context` | Git's own answer: the payload remote, or the daemon-resolved toplevel (017). |
| 3 | `cwd_heuristic`, `mcp` | The launch directory's shape; an MCP-supplied repo. |
| 2 | `file_paths` | The repo most of the session's touched files sit under. |
| 1 | `jev` | Read from the transcript and the evidence below (028). |

**What jev reads.** One state per family (about 7k tokens): an evidence block
(launch directories, matched git checkouts with remote and branch, PRs /
commits / branches with their repositories, deterministic attributions other
members already have, the most-touched file paths with home directories
shortened to `~`), the family digest's title and goal when there is one, and
the redacted L1 transcript — human prompts, subagent briefs, compaction
summaries and final assistant messages first. It is asked one versioned
question set (`repo_attribution.v3`): `primary_repo`, a `choice` over at most
15 candidates plus `none`, and `touched::<owner/name>`, a `boolean` per
candidate. Candidates come **only from the catalog** (§9.7.1): every catalog
repository with an evidence hit (a name mentioned in the text counts only for a
catalog name or alias, on word boundaries, never a generic word) and then the
owner's most-used catalog repositories, each with a one-line description.
Evidence naming no catalog repository (`workspace`, `i-n`) is dropped from the
candidates; its raw line stays in the state.

**Decision rule** (constants in `repo_attribution.py`, re-tunable against the
stored probabilities without new calls): primary = the top choice when its
probability is ≥ `PRIMARY_MIN_P` = 0.95 and it is not `none`; secondaries =
candidates whose `touched` probability is ≥ `SECONDARY_MIN_P` = 0.95, the
primary excluded. (v1 used 0.6 / 0.75; v2 raised both because the families jev
fills are the evidence-poor ones the v1 *blind* evaluation models, 74 %
precision when decided at 0.6. Re-tune with `--evaluate` / `--rescore`.)

**Writes — never over evidence.** Family sessions with no repository, a `jev`
one, or a deterministic one naming no catalog repository and not verified by
git (`workspace` from the cwd heuristic; a `git_remote` / `git_context` value,
or a touched path one of the host's git roots names, is kept even outside the
catalog) get the primary with `repo_source='jev'` and a
`telemetry_session_repos` row `role='primary'`, `source='jev'`,
`confidence=p`. Those sessions and the root get one `role='secondary'` row per
secondary (and the root, when its own deterministic repo differs, jev's
primary as a secondary). A repository that already has a row from any other
source is skipped; deterministic rows are never removed, and changed only when
jev replaced a non-catalog value: that row becomes `role='extra'` and the value
is recorded in the inference row's `decision.replaced` (kept across
re-inferences). A `none` answer leaves a non-catalog value in place. Earlier
`jev` rows are replaced when a family is asked again. The digest's repo
columns follow a root whose repo jev filled. The answer, every probability,
the candidates and the coverage watermark are kept in
`telemetry_session_repo_inference` (one row per family root and question-set
version). Ingest treats a `jev` value as replaceable by every git answer and
every catalog repository from the cwd heuristic or the `file_paths` fallback —
not by a launch-directory or touched-path name outside the catalog, which is
what jev replaced — and a path-prefix `extra` takes over a `jev` secondary row.

**Readers.** The repo facet (`GET /repos`), the session list's `?repo_key=`,
the repo hub and team search count a session under every repository in
`telemetry_session_repos` (any role, any source), **grouped by catalog
repository**: every spelling of one (`pepper`, `neura-worktrees`) counts
under its catalog name, and a session whose repository is not in the catalog
(or none) is "unattributed" (`__none__`); a fan-out row naming no catalog
repository counts nowhere. A `?repo_key=` outside the catalog (an old link)
still matches its stored spelling. The `/agg/*` repo filter and repo
dimension (`group_by=repo` or the default) follow the same rule over
`telemetry_fact_events.repo_name`; a name outside the catalog is `null` there,
the unattributed row. "Also touched" lists catalog
repositories only, once each. `GET /sessions/{id}` returns
`repo_source` and `also_touched` (non-primary repos with role, source and
confidence); the session header shows "also touched …" and marks a `jev` repo
"inferred". Not covered: `telemetry_fact_events.repo_name` (the `/agg/*`
analytics), `telemetry_fact_sessions.repo_name` and knowledge-touch namespaces
never carry a `jev` repository — ingest stamps them only from deterministic
evidence, so a session jev filled keeps `NULL` there until ingest learns its
repo.

| Setting | Default | Service | Effect |
|---|---|---|---|
| `TELEMETRY_REPO_INFERENCE_ENABLED` | **off** | `neura-worker` | The hourly job and the backfill. **Spends money.** While off the tick still runs the free upkeep. |
| `TELEMETRY_REPO_INFERENCE_DAILY_TOKEN_BUDGET` | 2,000,000 | `neura-worker` | jev input tokens per UTC day, shared by the job and the backfill (≈ $0.08). |
| `TELEMETRY_REPO_INFERENCE_MAX_FAMILIES` | 200 | `neura-worker` | Families per hourly run. |
| `TELEMETRY_REPO_INFERENCE_IDLE_MINUTES` | 120 | `neura-worker` | How long a family must be quiet. |
| `AI_GATEWAY_API_KEY`, `JEV_MODEL` | —, `typesafe-ai/jev` | `neura-worker` | Gateway key and model. |

- **Job:** `process_repo_inference`, hourly at :12, behind
  `TELEMETRY_ROLLUPS_ENABLED` and `TELEMETRY_REPO_INFERENCE_ENABLED`.
  Eligibility is the digest job's (§9.3): a final, human-driven, idle family,
  fully projected. A family is asked once per question-set version and again
  only when L1 text arrives past its watermark. A rejected request backs off
  exponentially (6 attempts until new activity); a refused key or a
  gateway-wide outage stops the run without blaming anyone.
- **Normalize, measure, then backfill** (one script; the backfill is refused
  unless the flag is set, except `--dry-run`, `--normalize-only`, `--evaluate`
  and `--rescore`):

  ```bash
  # Catalog spellings: counts first, then apply (no model calls; also hourly while on).
  infisical run -- uv run python scripts/backfill_session_repo_attribution.py --normalize-only --dry-run
  infisical run -- uv run python scripts/backfill_session_repo_attribution.py --normalize-only
  # Accuracy on N git-attributed families, jev with the evidence vs blind
  # (transcript only). Writes nothing to the database. 2 calls per family.
  infisical run -- uv run python scripts/backfill_session_repo_attribution.py --evaluate 100 \
      --answers-out /tmp/repo-eval.json
  # Re-threshold the saved answers: no database, no calls.
  uv run python scripts/backfill_session_repo_attribution.py --rescore /tmp/repo-eval.json \
      --primary-min-p 0.8 --secondary-min-p 0.9
  infisical run -- uv run python scripts/backfill_session_repo_attribution.py --dry-run
  infisical run -- uv run python scripts/backfill_session_repo_attribution.py --only-unattributed --limit 200
  infisical run -- uv run python scripts/backfill_session_repo_attribution.py --max-tokens 30000000
  infisical run -- uv run python scripts/backfill_session_repo_attribution.py --retry-failed
  ```

  `--normalize-only` reports the sessions and fan-out rows it moved
  (`renamed`: `old -> new` counts) and the names left outside the catalog
  (`noncanonical_remaining`: how many sessions, how many jev may fill, the
  commonest names). `--evaluate` prints primary top-1 / top-2 accuracy, how
  often the threshold decided and how precisely, primary recall, and
  multi-repo precision / recall against the catalog labels, for both states
  (the full state withholds the "already attributed" line and any digest
  title / goal that names a repository; labels outside the catalog are
  ignored, a family with none is skipped), plus a `sweep` at p ∈ {0.6, 0.7,
  0.8, 0.9, 0.95} — the primary columns move `PRIMARY_MIN_P`, the multi-repo
  columns `SECONDARY_MIN_P`. `--primary-min-p` / `--secondary-min-p` override
  the thresholds; `--answers-out` keeps the raw answers (ids, repository
  names, probabilities — no text) for `--rescore`. Exit 3 means the budget
  stopped the run; exit 1 a failure, the lock, a gateway refusal or a read
  timeout.
- **Rolling back 028:** unset `TELEMETRY_REPO_INFERENCE_ENABLED` to stop
  spending. To remove 028 (from the current image first, as in §7.4):

  ```bash
  infisical run -- uv run alembic -c alembic_telemetry.ini downgrade 027_digest_export_feed
  ```

  The downgrade first removes everything the job wrote — `jev` session repos
  go back to NULL, `jev` and `secondary` fan-out rows are deleted — then
  narrows the CHECKs and drops the table and the `confidence` column.
  Deterministic attribution is untouched (a non-catalog value jev replaced
  stays as its `extra` fan-out row; normalized spellings stay normalized); a
  re-upgrade plus a backfill recreates the rest.

#### 9.7.1 The canonical repository catalog (question set v2)

The 2026-10-05 production evaluation (200 git-attributed families) put
primary attribution with full evidence at 96 % top-1, but blind multi-repo
precision at 11–15 %: candidates and labels were polluted by names telemetry
mints that are not repositories — `can`, `help`, `workspace`, `worksheets`,
`i-n`, worktree containers (`neura-worktrees`, `di-worktrees`) — 15.5k of
27.8k `telemetry_session_repos` rows. `src/neura/telemetry/repo_catalog.py`
is now the authority: a checked-in list of real repositories (the
`abhirupghosh` organisation's from `gh repo list abhirupghosh --limit 200`,
minus the `bayestree-*` GitLab mirrors and archived repos, plus the personal /
third-party ones team sessions work in with git evidence — except repositories
named after the agent substrates the backend must not name, which
`tests/test_neura_interface_copy_guard.py` forbids in `src/neura`; their
git-verified sessions keep that attribution), each with its owner,
a one-line description and **aliases** that provably name it (`pepper`,
`pepper-worktrees` → `platform`; `di`, `document-intelligence-staging` →
`document-intelligence`; `neura-worktrees` → `neura`). The worktree
conventions `<repo>-worktrees`, `<repo>-wt` and `<repo>-wt-<topic>` fold onto
`<repo>` when it is in the catalog. `canonicalize(owner, name)` returns the
catalog `RepoRef` or `None` (not a repository); SQL twins
(`canonical_name_sql`, `is_canonical_sql`, `matches_repo_sql`) apply the same
mapping in the readers and the job.

- **Adding a repository:** add a `RepoRef` (owner, name, description, aliases;
  `generic=True` when the bare name is an everyday word such as `UI`). Until
  then its sessions read as unattributed. Editing the module changes the
  question fingerprint, so bump `QUESTION_SET_VERSION` (a test pins it): every
  family is re-asked once.
- **Normalization** keeps the evidence's `repo_source` and only moves its
  spelling: `telemetry_sessions` (and the owner, when none was observed), the
  `primary` fan-out row, `telemetry_fact_events.repo_name`, the family digest;
  the L1 text rows follow on the projection's next pass. Non-primary fan-out
  rows under another spelling fold onto the catalog name (two spellings of
  one repository become one row; the observed row takes over a `jev`
  secondary). Writes are optimistic: a session a concurrent ingest moved is
  left to ingest (`raced`). A spelling one of the host's git roots carries (an
  old clone whose remote is still `abhirupghosh/pepper`) is left as git spells
  it: ingest and the git-context sweep would write it straight back.
- The `/agg/*` repo filter and per-repository breakdown read every spelling
  as its catalog repository, so normalizing needs no continuous-aggregate
  refresh for them.

### 9.8 Claude workflow runs are `workflow_run` (migration 029)

A Claude workflow's directory
(`~/.claude/projects/<proj>/<session>/subagents/workflows/wf_<id>/`) is one
telemetry session named `wf_<id>`: its `journal.jsonl` (`started` / `result`
/ `launched` / `failed` lines), `state.json` and `wf_<id>.json`. Ingest used
to decide `kind` from line content only, and no journal line names a run, so
these landed as `human_root` sessions with no parent, no repository and no
conversation — counted as human sessions, listed at the top of the session
list and in "Unattributed". Ingest now classifies a Claude `wf_` session as
`workflow_run` by its external id (telemetry-ingest §3); the agents' own
`agent-<id>.jsonl` transcripts are untouched.

- **Migration 029** sets `kind = 'workflow_run'` on every stored Claude
  session named `wf_*` whose kind is `human_root` (or unset), in one bounded
  statement (5 s lock timeout, 60 s statement timeout), and records each
  corrected row and its previous kind in `telemetry_session_kind_corrections`.
- **Readers.** The rolled-up session list (`GET /sessions`, rolled up by
  default) and the repository rail's `root_session_count` leave workflow runs
  (and the agents a run spawned) out; a run with no captured parent is listed
  by `orphans=true` and counted in `orphan_root_count` (§9.11), and
  `roll_up_children=false` and `session_count` still include every one of
  them. Team search, digests and jev repo
  inference read L1 text and require a `human` unit, which a journal never
  yields, so they never included these sessions.
- **Derived tables need no rewrite.** No table copies `kind`. L1 state rows
  re-project to nothing on the session's next activity (its speaker context
  changed); the family-root walk treats a Claude `wf_` run as a final root
  rather than a provisional one, so it never joins the `refresh_family_roots`
  queue. The productivity and prompt-quality facts class these sessions
  `interactive_no_prompt`, which no human-only reader counts, and re-deriving
  them yields the same class.
- **Rolling back 029** (from the current image first, as in §7.4):

  ```bash
  infisical run -- uv run alembic -c alembic_telemetry.ini downgrade 028_session_repo_inference
  ```

  The downgrade restores the recorded kind on exactly the rows 029 corrected
  (when they are still `workflow_run`) and drops the audit table. `wf_`
  sessions ingested after the upgrade stay `workflow_run`: the previous
  release never lowers a kind either, and nothing it reads breaks on them.

### 9.9 Session starts never read 1970, and the search branch facet

**Epoch-0 starts.** The code-telemetry daemon stamps a line without a
timestamp with the nearest timestamp in its upload chunk, and with the unix
epoch when the chunk has none (`finalizeEvents` in the daemon's
`internal/parser/parser.go`). Claude writes untimestamped bookkeeping lines
(`mode`, `permission-mode`, `atis-latch`, `bridge-session`,
`file-history-snapshot`, `last-prompt`, `ai-title`) ahead of the first prompt,
so the daemon's first chunk of a live session is often only those. Ingest
used to take the `min` of every `occurred_at` as `started_at` and the session
upsert keeps the `LEAST` it ever saw, so the session read
`1970-01-01T00:00:00Z` for good, and its `telemetry_fact_sessions` row (which
copies the start on insert) a ~56-year `duration_sec`.

- **Ingest** (`neura.telemetry.timestamps`): any `occurred_at` at or before
  `1970-01-02` is "unknown". It is left out of `started_at` (a batch of only
  placeholders leaves the start `NULL`); a stored placeholder start heals on
  the session's next batch from its stored events' earliest real time. The
  rollup row starts at the placeholder only while the session has no real
  start, takes the first real one, and measures no duration from a
  placeholder. A batch that derives no facts (a dedup-only re-send, or no
  projectable event) still carries a healed session start onto a rollup row
  that holds the placeholder.
- **API.** `SessionRow` / `SessionSummaryRow` (list, search, detail, tree)
  report a placeholder `started_at` / `last_event_at` as `null`. The rollup's
  `duration_sec` is reported only when it was measured from a real start:
  the session's `started_at` and the rollup's own `started_at`
  (`fact_started_at` in the read) must both be real, and it must not exceed
  `last_event_at - started_at` plus an hour. The two rows heal separately
  (between repair pass 1 and pass 2, after a failed pass 2), so the session
  start alone proves nothing. `GET /sessions/{id}` carries the rollup
  (`duration_sec`, `turn_count`, `tool_call_count`, `child_count`) the list
  rows carry; it used to read the bare row and answer `null`.
- **Backfill.** `scripts/backfill_fact_sessions.py` never takes a placeholder
  as a start either: the session row's start when real, else the earliest
  real fact time, else the placeholder with no duration.
- **Repair of stored rows** (run once after the deploy that ships the ingest
  fix; not a migration, because migrations run at container boot under
  `timeout 90`). Dry run by default: it prints the target host and database
  and the counts, and writes nothing without `--apply` (alias `--yes`):

  ```bash
  infisical run -- uv run python scripts/repair_session_start_times.py
  infisical run -- uv run python scripts/repair_session_start_times.py --apply \
      --refresh-parallelism
  ```

  With `--apply` it first copies every row it can touch into the pre-image,
  `<prefix>_sessions` (`id, started_at`) and `<prefix>_fact_sessions`
  (`session_id, started_at, duration_sec`); the first capture of a row wins,
  so a re-run never overwrites an original. The prefix is stable across
  runs: the earliest existing `telemetry_start_repair_preimage_<yyyymmdd>`,
  or one dated today when there is none, or `--preimage-prefix <name>`. A
  resume on a later day therefore adds to the first capture instead of
  opening a new table that would only hold post-repair values. Every run
  (the dry run too) prints the prefix it uses. Pass 1
  sets each placeholder session start to the earliest real event time (or
  `NULL`), reading the times in one short read-only transaction and writing
  them in another so `telemetry_sessions` row locks are held only for the
  UPDATE. Pass 2 copies the start onto the rollup row and recomputes
  `duration_sec`; rollup rows of sessions with no real event keep the
  placeholder (the column is NOT NULL) with no duration, are then settled
  and are skipped, so a re-run reports 0 updated. Every transaction runs
  with a 5 s lock timeout and a 60 s statement timeout; a batch that hits
  either is retried at half the size (down to 1), and the cursor is logged
  after every batch. Any other error (including a lost connection) stops the
  run with the command that resumes it, for example
  `--apply --pass facts --start-after <id>`. The run ends by printing the
  earliest and latest start it repaired, and the repaired range across every
  run, read back from the pre-image (every repaired row is in it).

  To restore a row (rollback), use the pre-image the runs printed, which is
  the earliest `telemetry_start_repair_preimage_<yyyymmdd>` unless
  `--preimage-prefix` named another:

  ```sql
  UPDATE telemetry_sessions s SET started_at = p.started_at
  FROM <prefix>_sessions p WHERE s.id = p.id;
  UPDATE telemetry_fact_sessions f
  SET started_at = p.started_at, duration_sec = p.duration_sec
  FROM <prefix>_fact_sessions p
  WHERE f.session_id = p.session_id;
  ```

  Drop the pre-image tables once the repair is verified and the parallelism
  refresh below has finished: the refresh reads its range from them.

- **Parallelism after the repair.** `telemetry_fact_parallelism` keys a
  session on its start day, so a session stored at the placeholder was
  counted on `1970-01-01`, and its real day lacks it. `--refresh-parallelism`
  recomputes every `(user_id, day)` from the earliest to the latest repaired
  start (read from the pre-image, so a re-run whose passes repair nothing
  still finds the range), then deletes the `1970-01-01` rows. The delete goes
  last, so a refresh that stops part way leaves every row recomputable.
  Before the refresh starts (and in its place, without the flag) the script
  prints the range and both ways to run it, dates filled in. A refresh that
  stops exits 1; finish it with the refresh-only mode, which runs no pass
  and needs no pre-image (both days inclusive):

  ```bash
  infisical run -- uv run python scripts/repair_session_start_times.py --apply \
      --refresh-parallelism --since <min repaired day> --until <max repaired day>
  ```

  or by hand (the backfill's `--until` is exclusive, so it is the day after
  the last repaired one):

  ```bash
  infisical run -- uv run python scripts/backfill_fact_parallelism.py \
      --since <min repaired day> --until <max repaired day + 1>
  psql "$TELEMETRY_DATABASE_URL" -c \
    "DELETE FROM telemetry_fact_parallelism WHERE day = '1970-01-01'"
  ```

**Branch facet.** `GET /sessions/search?branch=` (and the MCP
`search_transcripts`) finds a unit when its session or its family root was
ever on the branch. `telemetry_sessions.branch` is first-write-wins, so a
session that started on `staging` and then ran `git checkout -b fix/x` (the
usual PR pattern) keeps `staging` on its record; matching the record alone
loses it under `fix/x`. A unit is in when any of these is the value:

- its own copy `telemetry_session_text.branch` (the event's `gitBranch` where
  it named one, else the session's branch when the unit was projected, never
  refreshed);
- the record branch of its session or of its family root (the one each hit
  is labelled with; finds units whose own copy is a stale `NULL`);
- a `telemetry_session_branches` row of its session or family root (telemetry
  migration 019: every branch the session was on, from per-event `gitBranch`
  values and successful `checkout -b` style commands, filled by the hourly
  session-PR job, which is why the two arms above stay).

The set of sessions on the branch (record or `telemetry_session_branches`) is
built once per search, and the ranking unions three capped scans of the GIN
matches: the unit's own copy, its session in the set, its root in the set. Each
session-level arm is a plain semi-join, so a rare branch walks its few
sessions through the text table's primary key and family index instead of
every GIN match, and a common one hashes the set. On a seeded 1M-unit,
200k-session database (2026-10-11) a rare branch under a term in a third of the
units ranks in about 0.2 s; one correlated probe per GIN match took 3 to 5 s,
and an uncorrelated `IN (SELECT ...)` under `OR` cannot be a semi-join (once
its hashed subplan outgrows `hash_mem` it is rescanned per candidate). The
candidate cap stays exact: a cut arm makes the union reach the cap. The
digest side probes the root's record and branch rows per digest.

The coverage count (stale and pending sessions, which make a scan
`partial`) judges each session by the same three arms: it hash-joins the
set for the session and its family root, and probes the session's units for
their own copy only when the session is otherwise off the branch and
pending under the current rules (a small set; after a rule bump every
session is stale, so probing stale ones would read the whole text table).
Where it is still narrower than what the ranking will find once the
projection catches up:

- a session with no state row has no family root yet (it is resolved at
  projection), so it counts by its own record and branch rows only;
- a stale session counts by its record and branch rows, not its units'
  copies (the ranking serves none of its units anyway);
- text past a projection is not read for its `gitBranch`, so a session that
  moved onto the branch after its last projection counts once the hourly
  session-PR job records the branch.

`GET /sessions` has no `branch` filter: an unknown query parameter is
ignored, so `?branch=` there returns the unfiltered list.

### 9.10 Task notifications are not human prompts (migration 030)

Claude Code writes a background task's completion notice (a background
command, a monitor event, a subagent finishing) into the transcript as a
`type: "user"` line whose text opens with `<task-notification>`, with
`userType: "external"` exactly like a person's line. Codex has
`<subagent_notification`. `classify_speaker` called them `human`, so the
transcript rendered them as prompts the user typed and counted them as turns.

- **Classifier** (`neura.telemetry.chat_network.is_task_notification`): a user
  line is `task_notification` when it carries `origin.kind ==
  "task-notification"` (Claude Code 2.1.28x and later; any other `origin.kind`
  is trusted the other way), or, for lines with no `origin` (older transcripts,
  Codex), when its text opens with `<task-notification>` /
  `<subagent_notification` (optionally behind the `[SYSTEM NOTIFICATION - NOT
  USER INPUT]` preamble a subagent's notice carries). `turnOrigin` is not a
  signal: it marks the whole turn a notification started, compaction summary
  included. It wins over `isMeta`; `synthetic_reason` still wins over it. A
  prompt that only mentions the tag mid-text stays `human`.
- **Readers.** `GET /sessions/{id}/events` classifies from the payload on every
  read, so the transcript is right as soon as the code ships. The conversation
  view folds a notification into the running turn as a `Task notification`
  marker (status, summary, raw envelope behind the chevron); it is not a prompt
  and not in the header's turn count. A stored `first_prompt_preview` holding a
  notification is hidden at read time.
- **Migration 030** widens `ck_telemetry_fact_events_speaker` to admit
  `task_notification` (`NOT VALID`, then `VALIDATE` after commit, as 017 / 028).
  It rewrites no rows. `first_speaker` stays narrow: ingest never writes a
  notification there.
- **Do not run the re-stamp in production unless a reader appears.** The fact
  rows written before 030 keep their old stamp, and nothing reads the
  fact-table speaker today (the events API classifies from the payload on
  every read, the transcript included). `scripts/restamp_task_notification_speaker.py`
  exists for the day something does. Its cost: every `UPDATE` on
  `telemetry_fact_events` logs a continuous-aggregate invalidation for the
  updated row's time range (confirmed on Timescale 2.30.1, although no CAGG
  reads `speaker`), and notifications are spread over the whole history, so the
  next refresh of every `agg_*_hourly` CAGG recomputes all of it. If you run
  it, do it in a quiet window and accept that one-time full refresh. Dry run
  first; it walks 7-day windows in 2,000-row keyset pages, one short
  transaction each, re-classifying with the ingest function, and touches only
  `user_message` rows stamped `human`, `injected` or `unknown`:

  ```bash
  infisical run -- uv run python scripts/restamp_task_notification_speaker.py
  infisical run -- uv run python scripts/restamp_task_notification_speaker.py --apply
  ```

- **Locks.** On the hypertable the CHECK swap takes ACCESS EXCLUSIVE on the
  parent and on every chunk, each under the 5 s `lock_timeout`. A continuous
  aggregate refresh or a long read holding a chunk can make the boot-time
  upgrade fail with `LockNotAvailableError`; the container then refuses to
  start, the previous one keeps serving, and the next deploy retries. If it
  keeps losing, run the upgrade out of band in a quiet minute.
- **Rolling back 030.** The downgrade narrows the CHECK first (`NOT VALID`, so
  no writer can add a `task_notification` row from then on), sets every
  `task_notification` stamp back to NULL (an unstamped user message, as every
  pre-010 row is) in the same transaction, and validates after commit. Order
  matters, because the two halves cannot be swapped:
  - The previous image cannot boot against a database at 030: its telemetry
    alembic run fails with `Can't locate revision` and the container refuses
    to start. So the downgrade has to run while this release is still serving.
  - From the moment the narrowed CHECK lands, this release's ingest gets a
    CHECK violation on any batch holding a notification, and the fact insert
    is one multi-row statement behind a savepoint
    (`TelemetryEventRepository._derive_and_insert_fact_events`): the WHOLE batch's fact
    rows are dropped (the raw events and the session shape still land).

  So:

  1. Downgrade:

     ```bash
     infisical run -- uv run alembic -c alembic_telemetry.ini downgrade 029_workflow_run_kind
     ```

  2. Redeploy the previous image immediately, to keep the gap short.
  3. Re-derive the fact rows dropped in the gap (raw events are intact; the
     backfill only inserts what is missing):

     ```bash
     infisical run -- uv run python scripts/backfill_fact_events.py \
       --since <downgrade start, ISO-8601 UTC> --until <previous image live, ISO-8601 UTC>
     ```

### 9.11 Agent runs live on their parent's page (migration 031)

The transcripts pages list the sessions people started. A session another
agent or a program launched (a subagent, a workflow run or one of its agents,
a Codex guardian review) is never a row of the session list or a card of the
search results; it is reached from the page of the session that launched it
(`neura.telemetry.session_lineage`).

- **Only structural links fold.** `telemetry_sessions.parent_via` records
  where a session's `parent_external_id` came from (the `via` of
  `parent_id_from_payload`, ingest contract §3). A transcript field
  (`parent_thread_id`, `parentAgentId`, `isSidechain`, `parent_session_id`,
  a Codex `thread_spawn` source) makes a *lineage* parent. Two links do not:
  a `<source_thread_id>` read from free text (a quoted fixture or a
  teammate's thread pasted into a prompt; assistant lines are never read for
  it) and a Codex `forked_from_id` (a person continuing a conversation, so a
  fork is a sibling root listed by its own activity). Both are still stored,
  with their edge, for search families and Codex copy detection. On the
  session upsert a structural link replaces a text, fork or
  unknown-provenance link, and a text link replaces nothing. On the edge
  upsert a structural `via` is never relabelled by a later text one for the
  same pair. A `NULL` `parent_via` reads as lineage until it is recovered.
- **Three populations.** *Folded*: the lineage parent is a captured session
  (same owner and tool, not a `memory:` row). *Orphan*: launched, but the
  launcher was never captured: `orphan_reason = parent_not_captured` when the
  session names a lineage parent that is not on record, `automated` when it
  names none but is a launched kind (`spawned_subagent`, `workflow_agent`,
  `workflow_run`; every Claude `wf_` run, every Codex `session_meta.source`
  of `{"subagent": ...}` or `{"internal": ...}` such as `guardian`,
  `memory_consolidation`, `review`, `compact`) or has an automated originator
  (`codex_exec`, `Claude Code`, `agent-orchestrator`). *Root*: everything
  else.
- **Materialized root.** `telemetry_sessions.lineage_root_id` is a function
  of the session's own chain of lineage parents, walked at most 32 hops
  (`MAX_WALK_DEPTH`): the top it reaches; for a cycle, the cycle's least
  member id; and when a captured parent is still above after the last hop,
  the session itself. Each of those is listed (a cycle once, as an orphan; a
  session more than 32 below its top as an orphan), so nothing drops out of
  both views. Reads never walk; a row with no root yet falls back to a live
  parent probe.
- **Keeping it current.** Ingest, after the session upsert, in one
  transaction with a 5 s statement timeout (best effort: a failure is logged
  and never fails the upload): reclassifies Codex agent runs an older
  release stored as `human_root`, recovers a blank `parent_via` (evidence in
  order: the child's own `session_meta` `thread_spawn` naming the same
  parent, a structural edge, a launched kind (`kind.launched`), a text
  edge), re-roots the batch, and re-roots the descendants of any session
  whose root changed (at most 32 levels, 5,000 rows). The hourly
  `process_lineage_roots` job (minute 52) is not behind
  `TELEMETRY_ROLLUPS_ENABLED`: it runs the same three steps over the whole
  table in id order, 2,000 sessions per committed transaction (30 s
  statement timeout), keeps its last committed cursor in Redis between
  ticks, also when a batch fails (10 minute budget per tick; a cursor that
  is not a session id is dropped) and starts over after the last batch. A
  row it cannot repair costs one look per pass and never holds the rest
  back.
- **Migration 031 is two `ADD COLUMN`s** (nullable, no default, no rewrite,
  no index): about 1 s for the whole `alembic upgrade` at 780k sessions and
  2.34M events, a concurrent reader's worst query 10.7 ms. Every telemetry
  revision runs in one transaction, so the backfill is the sweep's, and it
  runs **automatically when the worker starts**: the job's cron runs at
  worker start, and while any session has no `lineage_root_id` the run
  ignores its time budget and finishes the table (`mode=backfill`). Until it
  finishes, rows the previous release stored with a parent read from a
  quoted thread id, or from a fork of an uncaptured original, list as
  orphans, and the lists are about twice as slow (each unrooted row probes
  its parent). At 780k sessions the pass took 68 s in 391 commits (143k
  kinds, 429k `parent_via`, 780k roots), a concurrent reader's worst query
  10.7 ms; a steady-state pass takes about 39 s. **Verify it finished:** the
  worker logs `telemetry.lineage_roots.swept` with `mode=backfill` and
  `pass_complete=True`, and `SELECT count(*) FROM telemetry_sessions WHERE
  lineage_root_id IS NULL` is 0 (or a handful of sessions mid-upload).
  Fallback if the worker cannot run it: `process_lineage_roots({},
  force=True)` from a shell with the worker's environment.
- **`GET /sessions`** defaults to `roll_up_children=true`: roots only, every
  facet matched by family (the root, or one session below it, satisfies all
  the facets together), keyset-paged on the root's own
  `(last_event_at, id)`. `orphans=true` lists the orphans instead (rows
  carry `orphan_reason`); `roll_up_children=false` is the flat opt-out,
  children included.
- **`GET /sessions/count`** counts what `GET /sessions` would list for the
  same parameters (same WHERE). The rail's "No captured parent" toggle uses
  it with `orphans=true` and the page's facets, so its number is the length
  of the list it opens.
- **`GET /repos`** counts what each view lists: `root_session_count` and
  `orphan_root_count` are distinct family roots with a member in the repo,
  grouped on the materialized root.
- **Search** lifts a hit whose family root has a captured parent (a subagent
  projected before its parent was uploaded, until the hourly refresh moves
  it) to the root the list shows, merging it with that root's own hit. The
  transcripts page dedupes families across offset pages; an MCP caller
  paging `/sessions/search` by offset can see a root twice in that window.
- **Cost.** The family match is one uncorrelated set (`s.id IN` the root of
  every session in scope that satisfies the facets), so Postgres hashes it
  once; the page's ids are chosen first and the fact join, child count and
  parent probe run for those rows alone. On the reviewer's 780k-session
  synthetic team (JIT on / off, ms; origin/main against this change): team
  30-day landing 617 / 614 against 303 / 292, all time 3048 / 2745 against
  626 / 139, "Has errors" 1181 / 530 against 172 / 140, owner-scoped 30-day
  57 / 53 against 23 / 23, team repo rollup 4545 / 3555 against 4337 / 3074,
  owner repo rollup 295 / 239 against 366 / 292, the orphan count 269 / 288.
  An ingest refresh: a 20-session batch 6 ms; a hub parent arriving after
  20,000 children 309 ms (5,000 re-rooted, the sweep does the rest), 6 ms
  once settled; the top of a 1,010-deep chain 14 ms.
- **Not linked yet** (listed as orphans, `automated`): Codex launched by
  Claude Code (`originator = "Claude Code"`; the Claude transcript names the
  thread only in `codex exec` output, a cross-tool link nothing structural
  carries), `codex exec` from scripts, and Claude `wf_` runs (the daemon
  could name the launching session from the directory path). **Listed as
  roots:** `claude -p` / Agent SDK runs. Claude's `entrypoint` (`sdk-cli`,
  `sdk-ts`, `sdk-py`) describes how one line was sent, not who started the
  session: `claude -p --resume <id>` continues a person's interactive
  session, and SDK-based front-ends are driven by people, so it is not read
  as automation.


## Related

- ADR-0023 ([`docs/decisions/0023-telemetry-analytics-substrate.md`](decisions/0023-telemetry-analytics-substrate.md)) — substrate architecture decisions (statuses, alternatives, tradeoffs)
- Epic NEURA-645 — phase ledger + cleanup tickets
- Daemon: [github.com/abhirupghosh/code-telemetry](https://github.com/abhirupghosh/code-telemetry)
- Dashboards: `/transcripts/analytics`
