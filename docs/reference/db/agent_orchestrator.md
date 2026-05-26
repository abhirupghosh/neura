---
doc_id: reference.db.agent-orchestrator
title: "`agent_orchestrator` Schema Reference"
section: reference
type: schema-reference
doc_kind: schema_reference
status: current
sync_mode: manual
owners:
- team: platform
created_at: '2026-05-26'
last_updated: '2026-05-26'
last_reviewed_at: '2026-05-26'
review_due_at: '2026-08-26'
review_cadence: 90d
human_summary: Per-table reference for the agent_orchestrator Postgres schema — ticket_claim, ticket_repos, ticket_progress, ticket_question, ticket_learning — including columns, indexes, constraints, and the unique partial index that enforces single-active-claim per ticket.
machine_summary: Schema reference. Tables ticket_claim (uq_ticket_claim_active partial unique on linear_issue_id WHERE released_at IS NULL), ticket_repos (unique linear_issue_id+repo_full_name), ticket_progress (FK claim_token ON DELETE SET NULL, JSONB evidence_refs, index on linear_issue_id+created_at DESC), ticket_question (FK claim_token, partial index on open questions, unique question_id), ticket_learning (generated tsvector tsv with weighted title A / body B, GIN tsv + tags, BTREE recency). All created by Alembic migration 037_agent_orchestrator.
source_of_truth: markdown_frontmatter
generated_from: null
audiences:
- engineer
- agent
- reviewer
systems:
- agent-orchestration
- database
related_docs:
  implements: []
  depends_on: []
  governed_by:
  - decisions.0017-ticket-claim-ownership
  verified_by: []
  supersedes: []
  superseded_by: []
  related_to:
  - projects.013-mcp-ticket-orchestration
  - encyclopedia.agent-orchestration
disclosure_group: reference
source_paths:
  md: docs/reference/db/agent_orchestrator.md
  html: docs/reference/db/agent_orchestrator.html
metadata_quality:
  state: human_reviewed
  inferred_from: []
  review_required_fields: []
changelog:
- date: '2026-05-26'
  author: database-agent
  change_type: created
  summary: Authored alongside NEU-2 (Phase 1 of project 013) — schema + repos.
  content_changed: true
  reviewers: []
  related_pr: null
---

# `agent_orchestrator` Schema Reference

> **Companion HTML:** [agent_orchestrator.html](agent_orchestrator.html)

The Postgres schema that owns ticket-claim, progress-feed, ask-user-question, and ticket-scoped-learning state for project [013 — MCP Ticket Orchestration](../../projects/013-mcp-ticket-orchestration/spec.md). Created by Alembic migration [`037_agent_orchestrator`][mig].

Five tables, all under the `agent_orchestrator` schema namespace; no FKs cross the schema boundary; no RLS in v1 (`tenant_id` columns are present but unenforced — see project 013 non-goals).

## `ticket_claim`

One row per claim attempt. At most one row per `linear_issue_id` has `released_at IS NULL`, enforced by the `uq_ticket_claim_active` unique partial index.

| Column | Type | Nullable | Default | Purpose |
|---|---|---|---|---|
| `id` | `UUID` | not null | `gen_random_uuid()` | Synthetic PK |
| `tenant_id` | `UUID` | nullable | — | Reserved for RLS in a later revision; unused in v1 |
| `linear_issue_id` | `TEXT` | not null | — | Linear issue identifier (e.g. `NEURA-101`) |
| `claim_token` | `UUID` | not null, unique | `gen_random_uuid()` | The credential agents present back for heartbeat/post/release |
| `claimed_by_user_id` | `UUID` | not null | — | User who claimed the ticket (loose FK to `users.id`) |
| `claimed_at` | `TIMESTAMPTZ` | not null | `now()` | When the claim was inserted |
| `last_heartbeat_at` | `TIMESTAMPTZ` | not null | `now()` | Updated by `heartbeat`; drives the reaper |
| `released_at` | `TIMESTAMPTZ` | nullable | — | NULL = active; set by `release` / reaper |
| `released_reason` | `TEXT` | nullable | — | One of `manual_release` / `heartbeat_timeout` / `workflow_terminal` / `client_disconnect` (CHECK) |
| `claim_ttl_seconds` | `INTEGER` | not null | `1800` | Per-claim TTL the reaper uses |
| `metadata` | `JSONB` | not null | `'{}'::jsonb` | Open-ended caller-supplied metadata |

**Indexes**

- `ticket_claim_pkey` — PK on `id`.
- `ticket_claim_claim_token_key` — UNIQUE on `claim_token`.
- `uq_ticket_claim_active` — **UNIQUE partial** on `(linear_issue_id) WHERE released_at IS NULL`. This is the atomic single-claim guarantee (ADR-0017). Production runbooks should rebuild this as `CONCURRENTLY` when applied to a hot DB.
- `idx_ticket_claim_issue` — BTREE on `(linear_issue_id)` for lookups regardless of release state.
- `idx_ticket_claim_heartbeat` — BTREE partial on `(last_heartbeat_at) WHERE released_at IS NULL` to keep the reaper scan tight.

**Constraints**

- `ck_ticket_claim_released_reason` CHECK enforces the four-value enum.

## `ticket_repos`

Many-to-one mapping from a Linear ticket to the repositories its agents may touch.

| Column | Type | Nullable | Default | Purpose |
|---|---|---|---|---|
| `id` | `UUID` | not null | `gen_random_uuid()` | Synthetic PK |
| `linear_issue_id` | `TEXT` | not null | — | Linear issue identifier |
| `repo_full_name` | `TEXT` | not null | — | `owner/repo` form (e.g. `abhirupghosh/neura`) |
| `added_at` | `TIMESTAMPTZ` | not null | `now()` | When the link was added |
| `added_by_user_id` | `UUID` | nullable | — | User who linked the repo (loose FK to `users.id`) |

**Indexes**

- `ticket_repos_pkey` — PK on `id`.
- `uq_ticket_repos_issue_repo` — UNIQUE on `(linear_issue_id, repo_full_name)`.
- `idx_ticket_repos_issue` — BTREE on `(linear_issue_id)` for the kanban "repos touched" badge.

## `ticket_progress`

Append-only structured progress updates. PR 3 fans each row out to a Linear comment + Slack DM to the assignee.

| Column | Type | Nullable | Default | Purpose |
|---|---|---|---|---|
| `id` | `UUID` | not null | `gen_random_uuid()` | Synthetic PK |
| `claim_token` | `UUID` | nullable | — | FK to `ticket_claim.claim_token` (ON DELETE SET NULL); nullable so progress can be posted after release |
| `linear_issue_id` | `TEXT` | not null | — | Linear issue identifier |
| `agent_user_id` | `UUID` | not null | — | User identity of the posting agent (loose FK to `users.id`) |
| `summary` | `TEXT` | not null | — | One-line headline rendered in Slack + Linear |
| `details` | `TEXT` | nullable | — | Optional long-form body |
| `evidence_refs` | `JSONB` | not null | `'[]'::jsonb` | Array of pointer dicts, e.g. `{"kind":"pr_evidence","id":"abc-123"}` |
| `created_at` | `TIMESTAMPTZ` | not null | `now()` | When the row was inserted |

**Indexes**

- `ticket_progress_pkey` — PK on `id`.
- `idx_ticket_progress_issue_recent` — BTREE on `(linear_issue_id, created_at DESC)` to power the per-ticket progress feed.

## `ticket_question`

Blocking `ask_user_question` rows. PR 4 owns the lifecycle: created → Slack modal posted (`slack_message_ts`) → answered (or released).

| Column | Type | Nullable | Default | Purpose |
|---|---|---|---|---|
| `id` | `UUID` | not null | `gen_random_uuid()` | Synthetic PK |
| `question_id` | `UUID` | not null, unique | `gen_random_uuid()` | Caller-facing identifier (the MCP tool returns this and the answer waiter keys off it) |
| `claim_token` | `UUID` | nullable | — | FK to `ticket_claim.claim_token` (ON DELETE SET NULL) |
| `linear_issue_id` | `TEXT` | not null | — | Linear issue identifier |
| `asker_user_id` | `UUID` | not null | — | User identity of the asking agent |
| `prompt` | `TEXT` | not null | — | The natural-language question rendered in the Slack modal |
| `options` | `JSONB` | nullable | — | Optional Block Kit `input`/`options` payload for structured replies |
| `slack_message_ts` | `TEXT` | nullable | — | Slack message timestamp once the modal is posted |
| `answered_at` | `TIMESTAMPTZ` | nullable | — | Set by `answer(question_id, ...)` |
| `answer` | `TEXT` | nullable | — | The human's reply text |
| `answered_by_user_id` | `UUID` | nullable | — | User identity of the answerer |
| `released_at` | `TIMESTAMPTZ` | nullable | — | Set by `release(question_id, reason)` for explicit cancellation |
| `released_reason` | `TEXT` | nullable | — | Free-form reason captured on release |
| `created_at` | `TIMESTAMPTZ` | not null | `now()` | When the row was inserted |

**Indexes**

- `ticket_question_pkey` — PK on `id`.
- `ticket_question_question_id_key` — UNIQUE on `question_id`.
- `idx_ticket_question_issue` — BTREE on `(linear_issue_id)` for the kanban open-question count.
- `idx_ticket_question_open` — BTREE partial on `(created_at) WHERE answered_at IS NULL` to keep the reminder cron's scan tight.

## `ticket_learning`

Ticket-scoped agent memory. Mirrors the `agent_workbench.agent_learning` shape but keyed by `linear_issue_id` (not `(repo, pr_number)`) so a multi-PR stack on one ticket shares decisions.

| Column | Type | Nullable | Default | Purpose |
|---|---|---|---|---|
| `id` | `UUID` | not null | `gen_random_uuid()` | Synthetic PK |
| `linear_issue_id` | `TEXT` | not null | — | Linear issue identifier |
| `agent_user_id` | `UUID` | not null | — | User identity of the recording agent |
| `kind` | `TEXT` | not null | — | One of `root_cause`/`pattern`/`surprise`/`gotcha`/`decision`/`reference` (CHECK) |
| `severity` | `TEXT` | not null | `'info'` | One of `info`/`warn`/`blocker` (CHECK) |
| `title` | `TEXT` | nullable | — | Optional short label rendered in the kanban learning list |
| `body` | `TEXT` | not null | — | Long-form learning content |
| `tags` | `TEXT[]` | not null | `'{}'::text[]` | Free-form tags for filtering |
| `created_at` | `TIMESTAMPTZ` | not null | `now()` | When the row was inserted |
| `tsv` | `TSVECTOR` | not null (generated) | — | Generated column: `setweight(to_tsvector('english', coalesce(title,'')), 'A') \|\| setweight(to_tsvector('english', coalesce(body,'')), 'B')` |

**Indexes**

- `ticket_learning_pkey` — PK on `id`.
- `idx_ticket_learning_tsv` — GIN on `(tsv)` to back `ts_rank_cd` ranked search.
- `idx_ticket_learning_issue_recent` — BTREE on `(linear_issue_id, created_at DESC)` for the kanban learning feed.
- `idx_ticket_learning_tags` — GIN on `(tags)` to back `&&` (any) and `@>` (all) tag filters.

**Constraints**

- `ck_ticket_learning_kind` CHECK enforces the six-value kind enum.
- `ck_ticket_learning_severity` CHECK enforces the three-value severity enum.

## RLS posture

No `ENABLE ROW LEVEL SECURITY` on these tables in v1. The `tenant_id` column on `ticket_claim` is reserved for a future RLS policy. Single-tenant for v1 per project 013 non-goals.

## Migration history

- `037_agent_orchestrator` — created the schema, all five tables, the unique partial index, the generated tsvector column, and every index above. Reversible via `op.drop_table(...) + DROP SCHEMA ... CASCADE`.

[mig]: ../../../src/neura/db/migrations/versions/037_agent_orchestrator.py
