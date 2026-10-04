---
doc_id: projects.014-automations
title: "014 — Automations Primitive"
section: projects
type: spec
doc_kind: project_spec
status: draft
sync_mode: manual
owners:
- team: platform
created_at: '2026-05-27'
last_updated: '2026-10-04'
last_reviewed_at: '2026-05-27'
review_due_at: '2026-06-26'
review_cadence: 30d
human_summary: Automations primitive — scheduled, agent-driven workflow harness in Neura. Each Automation binds an AutomationKind (versioned Python class under src/neura/automations/kinds/) to inputs, schedule, model, and tool grants stored as a DB row. Railway cron pings POST /automations/tick every minute; due automations enqueue onto Redis; a new worker service consumes the queue and runs the agent loop. Every AutomationRun is backed by a Chat row — tool calls and results are persisted as real chat messages, the final structured brief is a single assistant message with typed JSON blocks, and follow-up chat replies inherit the full run context for free. Brief block schema is extensible per kind via a frontend BriefBlockRegistry with deploy-skew-safe fallback. Langfuse traces span the entire chat (run + follow-ups) tagged by automation_id, kind, kind_version, run_id, scope, owner, and phase. Canary is a daily org-wide GitHub ship brief that uses the existing GitHub App installation.
machine_summary: "Automations data model: automations(id, kind, scope, owner_user_id, schedule_cron, schedule_tz, next_run_at, inputs jsonb, model_config jsonb, tool_grants jsonb, fan_out jsonb, kind_version int, paused bool); automation_runs(id, automation_id, parent_run_id, scheduled_for, started_at, finished_at, status, chat_id FK, langfuse_trace_id, inputs_resolved jsonb, fan_out_context jsonb, cost_usd, error jsonb, UNIQUE(automation_id, scheduled_for, fan_out_key)). Execution: Railway cron -> POST /automations/tick (HMAC) -> select automations WHERE next_run_at <= now() AND NOT paused -> advance next_run_at via croniter in schedule_tz -> XADD to Redis stream 'automations:queue'. Worker: new Railway service running neura.automations.worker:main, XREADGROUP loop, instantiates AutomationKind subclass, executes ctx.run() which streams messages to the linked Chat, validates final assistant message as Brief (Pydantic discriminated union per kind), persists structured_brief content_type. Brief blocks declared per kind via AutomationKind.block_types ClassVar; frontend BriefBlockRegistry keyed by (kind, version, type) renders with unknown-block fallback. Langfuse trace per chat with tags automation_id, automation_kind, kind_version, automation_run_id, scope, owner_user_id, fan_out_person_id, phase. Canary kind: GitHubShipBrief in src/neura/automations/kinds/github_ship_brief.py, inputs ShipBriefInputs(repos: list[str], lookback_hours: int=24), default tool grants {mcp_servers: ['github'], dollar_cap: 1.0}, GitHub App installation auth via existing src/neura/github/ client."
source_of_truth: markdown_frontmatter
generated_from: null
audiences:
- engineer
- agent
- reviewer
systems:
- automations
- agents
- orchestrator
- frontend
- observability
related_docs:
  implements: []
  depends_on:
  - decisions.0019-automation-run-is-a-chat
  - decisions.0020-hybrid-automation-recipe-storage
  governed_by:
  - decisions.0007-langfuse-observability-and-chat-feedback
  - decisions.0016-github-app-auth-model
  - decisions.0009-fastmcp-mounted-inside-fastapi
  verified_by: []
  supersedes: []
  superseded_by: []
  related_to:
  - projects.005-observability
  - projects.009-langfuse-integration
  - projects.011-prd-orchestration
disclosure_group: overview
source_paths:
  md: docs/projects/014-automations/spec.md
metadata_quality:
  state: human_reviewed
  inferred_from: []
  review_required_fields: []
changelog:
- date: '2026-10-04'
  author: vercel-gateway-gpt6
  change_type: updated
  summary: Default automation model is now GPT-6 Luna on the Vercel AI Gateway (ADR-0029).
  content_changed: true
  reviewers: []
  related_pr: null
- date: '2026-05-27'
  author: plan-skill
  change_type: created
  summary: Authored full spec via /plan after locked design conversation with @abhirup. Resolves 8 open questions inline.
  content_changed: true
  reviewers: []
  related_pr: null
order: 14
summary: Automations primitive — hybrid AutomationKind code+config, Railway-cron tick, Redis-worker execution, run-is-a-chat persistence, extensible brief blocks. Canary is the daily GitHub ship brief.
---

# 014 — Automations Primitive

> **Governing ADRs:** [0019 — Run = Chat](../../decisions/0019-automation-run-is-a-chat.md), [0020 — Hybrid recipe storage](../../decisions/0020-hybrid-automation-recipe-storage.md)
> **Historical epic:** NEURA-611 — child phase tickets NEURA-612, NEURA-613, NEURA-614, NEURA-615

## Problem

The team needs **repeatable, scheduled, agent-driven workflows** that produce useful daily artifacts and surface them in Neura. Today every such workflow is hand-rolled — there is no shared primitive for "run an agent on a cron, with a configurable model, against a configurable set of tools, and render the output to the user." Concretely, three classes of work are blocked or underserved:

1. **Daily org-wide briefs** — what shipped on GitHub yesterday, what changed in Notion, what got decided in meetings. Today these are either someone's manual end-of-day write-up or they don't happen at all.
2. **Per-employee personalized briefs** — the same meeting-notes-from-yesterday digest, but personalized per attendee from the Notion "Product Meetings" database. Requires fan-out over a person list, per-user context, and per-user delivery.
3. **Event-driven reflective workflows** — e.g., after a PR merges, look at the back-and-forth with reviewers and propose updates to the team's memory files so future agents avoid the same mistakes. Requires webhook triggers + write-with-approval gates. Deferred to a later phase; the primitive must accommodate it.

There is no shared substrate today. Project 011 (PRD-to-PR Orchestrator) is the closest pattern in-tree but is single-shot and human-invoked, not scheduled. Project 005 / 009 (Langfuse + chat feedback) gives us the observability layer to plug into. Project 016 (GitHub App auth) gives us the credential model the canary needs. The gap is the **primitive itself** — the data model, the lifecycle, the execution surface, the rendering contract.

## Goal

Ship a complete Automations primitive whose first instance is a working **daily GitHub ship brief**:

- An `Automation` row binds an `AutomationKind` (versioned Python class) to inputs, schedule, model, and tool grants.
- Railway cron pings `POST /automations/tick` every minute. Due automations enqueue onto Redis. A new worker service consumes the queue and runs the agent loop.
- Each `AutomationRun` is a `Chat` from row one. Tool calls, results, and reasoning are real chat messages; the final brief is a single assistant message with typed JSON blocks.
- The Neura frontend renders structured briefs via an extensible per-kind block registry. Users can reply to a brief and the existing chat agent continues with the full run context inherited automatically.
- Langfuse traces span the entire chat (run + follow-ups) with `automation_id`, `automation_kind`, `kind_version`, `run_id`, `scope`, `owner_user_id`, `phase` tags.
- The daily GitHub ship brief runs at 09:00 UTC, authenticated via the existing GitHub App installation, and produces a brief with `ship_summary` + `pr_card` + `author_tally` blocks.

The end-state is implementation-ready for three follow-on automations (Notion daily digest, per-employee meeting brief, post-merge PR retrospective) without primitive changes.

## Non-goals

- **Webhook-triggered automations in v1.** The trigger surface is cron + manual ("Run now") only. Webhook triggers and chained automations land in a later phase, after the parallel GitHub-webhook improvements on this branch ship.
- **Approval gates / write-capable automations in v1.** The primitive is read-only. Briefs are observations, not commits. Write-with-approval (PR retrospective proposing memory edits, automations that mutate Notion/Linear) is deferred to a later phase.
- **A no-code recipe builder.** Per [ADR-0020](../../decisions/0020-hybrid-automation-recipe-storage.md), recipes are typed Python classes. Users tweak schedule, model, inputs, and tool grants from the UI; new recipe shapes are an eng-authored PR. We do not build a prompt-only data-driven recipe path.
- **Fan-out execution in v1.** Fan-out is part of the data model (so a future MeetingBrief is a one-line config flip) but the v1 worker executes leaf runs only. Fan-out resolver lands in phase 4.
- **A calendar view.** The frontend ships a list view + detail page. Calendar view is deferred.
- **Cross-region scheduling.** Schedules are per-automation IANA-tz strings, but only one cron service runs (Railway-hosted in our default region). Multi-region replicas are not a v1 concern.

## Locked design decisions (from /plan conversation)

| Decision | Choice | Where it's recorded |
|---|---|---|
| Recipe storage | Hybrid: kinds in code, instances in DB | [ADR-0020](../../decisions/0020-hybrid-automation-recipe-storage.md) |
| Scheduler | Railway cron → `POST /automations/tick` → Redis enqueue | This spec, §Pipeline |
| Run executor | New Redis-worker service (`neura-worker`) | This spec, §Worker deployment |
| Run = Chat | `AutomationRun.chat_id` → existing `chats` table; tool calls persisted as messages | [ADR-0019](../../decisions/0019-automation-run-is-a-chat.md) |
| GitHub auth (canary) | Existing GitHub App installation, no new credentials | [ADR-0016](../../decisions/0016-github-app-auth-model.md) (reused) |
| Brief block schema | Extensible per kind; frontend `BriefBlockRegistry` keyed by `(kind, version, type)` with unknown-block fallback | This spec, §Brief blocks |
| Trace storage | Both: messages in DB (replayability), Langfuse for structured observability | [ADR-0007](../../decisions/0007-langfuse-observability-and-chat-feedback.md) (reused) |
| Scope model | `scope: 'org' \| 'user'` on each automation; fan-out is a separate property | This spec, §Data model |
| Default model | **GPT-6 Luna** (`openai/gpt-6-luna` via the Vercel AI Gateway; was DeepSeek until [ADR-0029](../../decisions/0029-vercel-ai-gateway-gpt6.md)). Per-kind `default_model_config` and per-instance `model_config` may override with a catalog model. | This spec, §Default model |

## Default model

The org-wide default `model_config` for every new automation is **GPT-6 Luna** (`openai/gpt-6-luna`), the background model in the gateway catalog ([ADR-0029](../../decisions/0029-vercel-ai-gateway-gpt6.md); the original default was DeepSeek V4 Pro on OpenRouter). Rationale: daily briefs don't need top-tier reasoning, and Luna is the cheapest catalog model. Stored configs that still name DeepSeek fall back to Luna when read; the API rejects non-catalog models on create and patch.

- `AutomationKind.default_model_config` may override per-kind (e.g., a kind that genuinely benefits from Opus reasoning can default itself to it).
- Per-instance `model_config` on an `automations` row always wins.
- The follow-up chat does *not* inherit the run's model — the user picks it per turn from the same picker, with GPT-6.1 Sol selected by default.
- Token-cost accounting in `automation_runs.cost_usd` uses the provider's published rates for the model actually invoked.

## Scope

| Layer | What lands | Source paths |
|---|---|---|
| Data | `automations`, `automation_runs` tables; Alembic migration `041_automations.py`; columns `automation_run_id` + `automation_id` added to `chats` (the `conversations` table) for back-reference | `src/neura/db/models/automation.py`, `src/neura/db/repositories/automation_repo.py`, `src/neura/db/repositories/automation_run_repo.py`, `src/neura/db/migrations/versions/041_automations.py` |
| Backend — base | `AutomationKind` ABC, `RunContext`, `Brief` discriminated-union validator, registry of kinds | `src/neura/automations/base.py`, `src/neura/automations/registry.py`, `src/neura/automations/types.py` |
| Backend — canary kind | `GitHubShipBrief` with `ShipBriefInputs`, `ShipSummaryBlock`, `PRCard`, `AuthorTally` block types | `src/neura/automations/kinds/github_ship_brief.py` |
| Backend — tick + worker | `POST /automations/tick` (HMAC-auth via shared `AUTOMATIONS_TICK_SECRET`), `next_run_at` advancement via croniter in `schedule_tz`, Redis stream `automations:queue`, worker `neura.automations.worker:main` consuming `XREADGROUP automations:queue automations-workers <consumer>` | `src/neura/server/routes/automations.py`, `src/neura/automations/scheduler.py`, `src/neura/automations/worker.py` |
| Backend — execution loop | Agent loop streams messages to linked Chat (existing chat infra), validates final brief, persists `content_type='structured_brief'` assistant message, updates run row with cost/status/finished_at | `src/neura/automations/runner.py` |
| Backend — chat continuation | When a Chat with `automation_run_id != null` receives a user reply, the existing chat agent resumes with the full message thread as context (no new agent path needed); model + tool grants are inheritable from the run unless the user switches them mid-thread | `src/neura/agents/chat_agent.py` (small extension), `src/neura/server/routes/chats.py` |
| Backend — Langfuse | One trace per chat (lifetime of run + follow-ups); trace tags `automation_id`, `automation_kind`, `kind_version`, `automation_run_id`, `scope`, `owner_user_id`, `fan_out_person_id`, `phase`; per-tool-call nested spans | `src/neura/automations/observability.py`, integration with `src/neura/observability/langfuse.py` |
| Backend — API | `GET /automations`, `GET /automations/{id}`, `POST /automations` (admin), `PATCH /automations/{id}` (pause/edit), `POST /automations/{id}/run` ("Run now"), `GET /automations/{id}/runs`, `GET /automations/runs/{run_id}` (resolves to chat); all SSE-streamable via existing chat SSE pipe | `src/neura/server/routes/automations.py` |
| Frontend — block registry | `BriefBlockRegistry` keyed by `(kind, version, type)`; unknown-block fallback renderer | `frontend/src/components/brief/registry.tsx`, `frontend/src/components/brief/fallback.tsx` |
| Frontend — canary blocks | `ShipSummary`, `PRCard`, `AuthorTally` React components | `frontend/src/components/brief/kinds/github_ship_brief/` |
| Frontend — chat upgrades | Tool-call message variant rendering (expand/collapse, expanded-by-default for automation chats), `structured_brief` message variant routing to the registry, run metadata pill at thread top | `frontend/src/app/chat/`, `frontend/src/components/chat/message-renderers/` |
| Frontend — automations page | `/automations` list (scope badge, last/next run, success sparkline, model, cost), detail page (run history, "Run now", "Pause" toggle, edit form) | `frontend/src/app/automations/page.tsx`, `frontend/src/app/automations/[id]/page.tsx` |
| Ops | Railway cron config (one-minute ping), new `neura-worker` Railway service (same image, different start command), Procfile entry, env var `AUTOMATIONS_TICK_SECRET` (Infisical `prod`) | `Procfile`, `railway.json`, Infisical `prod/AUTOMATIONS_TICK_SECRET` |
| Docs | This spec, ADR-0019, ADR-0020, encyclopedia entries for `automations` + `automation_runs` tables, reference doc for `AutomationKind` interface | `docs/projects/014-automations/`, `docs/decisions/0019-*`, `docs/decisions/0020-*`, `docs/encyclopedia/db/automations.md`, `docs/encyclopedia/db/automation_runs.md`, `docs/reference/automations/kind-interface.md` |

## CONSTITUTION-equivalent checklist

| Principle | How this project honors it |
|---|---|
| Async-first | Tick endpoint, scheduler, worker, and runner are all `asyncio`. Worker uses `XREADGROUP BLOCK 5000` to yield. GitHub App token mint is async via the existing client. |
| Tenant isolation | `automations.owner_user_id` + `scope` + `chats.tenant_id` (existing RLS) gate all reads. Tick endpoint runs as a service identity but only emits run rows; run rows are read through normal RLS-aware repos. Org-scope automations write briefs into Chats owned by a designated `org_service_user` and visibility is opened via an `org_visible` flag on the chat row. |
| Reversibility | All migrations are reversible (Alembic downgrade). Recipe-version bumps don't retro-affect historical runs (`kind_version` pinned per run). A bad tick can be replayed by truncating `automation_runs` rows for an `(automation_id, scheduled_for)` and re-POSTing the tick — `UNIQUE(automation_id, scheduled_for, fan_out_key)` guards duplicates. |
| Observability | Langfuse per-chat trace with seven tags + nested tool-call spans; `automation_runs` row carries `langfuse_trace_id` for deep-link; `phase` span updated per macro step (`gathering`, `summarizing`, `emitting`). |
| ADR cited | [ADR-0019](../../decisions/0019-automation-run-is-a-chat.md) (Run = Chat), [ADR-0020](../../decisions/0020-hybrid-automation-recipe-storage.md) (hybrid recipe storage). Reused governance: ADR-0007, ADR-0009, ADR-0016. |
| Trust boundary | Tick endpoint authed via HMAC `AUTOMATIONS_TICK_SECRET` shared between Railway cron and Neura. Worker accepts no inbound traffic. Per-run cost cap is hard-enforced at the agent-loop boundary (see §Cost cap). |
| Idempotency | `UNIQUE(automation_id, scheduled_for, fan_out_key)` on `automation_runs`; tick endpoint upserts. Re-running the same tick at the same minute is a no-op. |
| Process boundary | Worker is a separate Railway service. A runaway agent loop in the worker cannot DOS the API. Cost cap kills the run, not the worker. |

## Pipeline shape

```
Railway cron (every minute)
        │
        ▼
POST /automations/tick (HMAC auth)
        │
        ▼
scheduler.tick()
  - SELECT automations WHERE next_run_at <= now() AND NOT paused
  - For each: advance next_run_at via croniter(schedule_cron, schedule_tz)
  - INSERT automation_runs(status='queued', scheduled_for=now)
  - XADD automations:queue {run_id}
        │
        ▼
neura-worker (separate Railway service)
  XREADGROUP automations:queue automations-workers <consumer>
        │
        ▼
runner.execute(run_id)
  - Create Chat row, link both ways (run.chat_id, chat.automation_run_id)
  - Start Langfuse trace, tag with seven dimensions
  - Instantiate AutomationKind subclass by `kind` field
  - Build RunContext(inputs, model, tools, chat, state, langfuse_span)
  - kind.run(ctx):
        * agent loop writes tool_use / tool_result / assistant messages
          directly to Chat via existing chat persistence
        * each tool call wraps a nested Langfuse span
        * cost cap checked between turns; over-cap finalizes with
          partial brief + cost_cap_hit block
        * final assistant message has content_type='structured_brief'
          and Pydantic-validated Brief JSON payload
  - Update automation_runs.status='succeeded' / 'failed' / 'succeeded_with_truncation' / 'succeeded_with_fallback'
        │
        ▼
Frontend
  GET /automations/runs/{run_id} → { chat_id, ... }
  GET /api/proxy/chats/{chat_id}/messages → renders thread with:
    - tool_use / tool_result blocks (expanded by default for automation chats)
    - structured_brief block → BriefBlockRegistry by (kind, version, type)
    - run metadata pill at top (kind name, scheduled_for, model, cost, Langfuse link)
  User replies → existing chat agent continues with full message thread
                 (Langfuse trace extends; tags inherited; phase='follow_up')
```

## Data model

```sql
CREATE TABLE automations (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    kind            TEXT NOT NULL,                       -- e.g. 'github_ship_brief'
    kind_version    INTEGER NOT NULL,                    -- pinned at create-time; bumped on breaking recipe edit
    scope           TEXT NOT NULL CHECK (scope IN ('org','user')),
    owner_user_id   UUID NOT NULL REFERENCES users(id),
    name            TEXT NOT NULL,
    description     TEXT,
    schedule_cron   TEXT NOT NULL,                       -- crontab string (5-field)
    schedule_tz     TEXT NOT NULL DEFAULT 'UTC',         -- IANA tz
    next_run_at     TIMESTAMPTZ NOT NULL,                -- maintained by tick endpoint
    paused          BOOLEAN NOT NULL DEFAULT FALSE,
    inputs          JSONB NOT NULL DEFAULT '{}'::jsonb,
    model_config    JSONB NOT NULL,                      -- {provider, model_id, reasoning_effort, max_tokens, fallback}
    tool_grants     JSONB NOT NULL,                      -- {mcp_servers, per_server_budget, dollar_cap}
    fan_out         JSONB,                               -- {strategy, var, source} or NULL
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    deleted_at      TIMESTAMPTZ
);
CREATE INDEX ix_automations_next_due ON automations (next_run_at) WHERE deleted_at IS NULL AND NOT paused;

CREATE TABLE automation_runs (
    id                  UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    automation_id       UUID NOT NULL REFERENCES automations(id),
    parent_run_id       UUID REFERENCES automation_runs(id),
    fan_out_key         TEXT,                                       -- '' for leaf runs, $person_id for fan-out children
    scheduled_for       TIMESTAMPTZ NOT NULL,
    started_at          TIMESTAMPTZ,
    finished_at         TIMESTAMPTZ,
    status              TEXT NOT NULL DEFAULT 'queued',
    chat_id             UUID REFERENCES chats(id),                  -- created by worker on pickup
    langfuse_trace_id   TEXT,
    inputs_resolved     JSONB NOT NULL DEFAULT '{}'::jsonb,
    fan_out_context     JSONB,                                      -- {person: user_ref, ...}
    cost_usd            NUMERIC(12,6) NOT NULL DEFAULT 0,
    tokens_in           BIGINT NOT NULL DEFAULT 0,
    tokens_out          BIGINT NOT NULL DEFAULT 0,
    error               JSONB,
    UNIQUE (automation_id, scheduled_for, fan_out_key)
);
CREATE INDEX ix_automation_runs_recent ON automation_runs (automation_id, scheduled_for DESC);

-- Back-references on chats (additive; nullable)
ALTER TABLE chats
    ADD COLUMN automation_run_id UUID REFERENCES automation_runs(id),
    ADD COLUMN automation_id     UUID REFERENCES automations(id),
    ADD COLUMN org_visible       BOOLEAN NOT NULL DEFAULT FALSE;

CREATE INDEX ix_chats_automation_run ON chats(automation_run_id) WHERE automation_run_id IS NOT NULL;
```

Status values: `queued`, `running`, `succeeded`, `failed`, `cancelled`, `succeeded_with_truncation` (cost cap hit), `succeeded_with_fallback` (brief markdown coerced).

## AutomationKind interface

```python
# src/neura/automations/base.py
class AutomationKind(ABC):
    name: ClassVar[str]
    version: ClassVar[int]
    inputs_schema: ClassVar[type[BaseModel]]
    block_types: ClassVar[list[type[BriefBlock]]]      # Pydantic discriminated union members
    default_model_config: ClassVar[ModelConfig]
    default_tool_grants: ClassVar[ToolGrants]
    default_schedule_cron: ClassVar[str] = "0 9 * * *"  # daily 09:00
    default_schedule_tz: ClassVar[str] = "UTC"

    @abstractmethod
    async def run(self, ctx: RunContext) -> Brief: ...

# src/neura/automations/types.py
class RunContext(BaseModel):
    inputs: BaseModel
    model: ModelConfig
    tools: ToolBudget               # wraps MCP clients with budget enforcement
    chat: ChatHandle                # write tool_use/tool_result/assistant messages to the linked Chat
    state: KVStore                  # automation-scoped persistent scratchpad (e.g. last_seen_pr_id)
    langfuse_span: LangfuseSpan     # tag/score the macro span; nested spans are auto-created
    fan_out_context: dict | None    # populated only for fan-out children

class Brief(BaseModel):
    blocks: list[Annotated[BriefBlock, Field(discriminator='type')]]
```

## Brief blocks

Per-kind extensibility: each `AutomationKind` declares its block types via the `block_types` ClassVar. The kind's `kinds/<kind>/__init__.py` registers them in `BLOCK_REGISTRY` keyed by `(kind_name, kind_version, block_type)`. The frontend mirrors this with a TypeScript registry generated from a `GET /automations/block-schemas` endpoint (or a tiny build-step generator — see §Open questions).

Validation: when the agent finalizes the brief, the runner attempts `Brief.model_validate(...)` against the union of `block_types` for the run's `(kind, kind_version)`. On failure, the runner sends a single corrective system message to the agent ("Your brief did not validate. Errors: ..."). If the second attempt also fails, the brief is coerced to a single `paragraph` block containing the raw markdown and the run is marked `succeeded_with_fallback`. (See §Resolution of open questions, item 8.)

Canary blocks (Phase 2 lands these in the frontend):

```python
# src/neura/automations/kinds/github_ship_brief.py
class ShipSummaryBlock(BriefBlock):
    type: Literal['github_ship_brief.ship_summary']
    headline: str                  # "12 PRs merged across 3 repos"
    window_hours: int
    pr_count: int
    repo_count: int
    contributor_count: int

class PRCard(BriefBlock):
    type: Literal['github_ship_brief.pr_card']
    repo: str
    pr_number: int
    title: str
    author: str
    merged_at: datetime
    additions: int
    deletions: int
    summary_one_line: str          # agent-written, not GH-API
    notable: bool                  # flagged by agent as worth attention

class AuthorTally(BriefBlock):
    type: Literal['github_ship_brief.author_tally']
    rows: list[AuthorTallyRow]     # author, pr_count, additions, deletions
```

## Resolution of open questions (locked at /plan)

1. **Fan-out concurrency** — Bounded parallel. Default semaphore = 8 child runs concurrent per parent. Per-child cost cap = parent's `dollar_cap / max(1, expected_children)`. Configurable via `fan_out.concurrency` and `fan_out.per_child_cap_usd`. Serial fallback flag for kinds that need strict ordering. Phase 4 implementation.
2. **Identity-link UX** — Self-serve. New `/settings/identities` page where each user links their Notion person ID once (read from the Notion API after a one-click "test the link" flow). Admin bulk-import CSV is a future-phase nice-to-have, not v1. Storage: new `user_identity_links` table (`user_id`, `provider`, `external_id`, `verified_at`) — added in Phase 4.
3. **Brief schema versioning** — `kind_version` is pinned per run row. The `BLOCK_REGISTRY` (backend) and the frontend `BriefBlockRegistry` are both keyed by `(kind_name, kind_version, block_type)`. Old renderers are never removed when a new version ships; deprecation only happens after a manual sweep. The fallback renderer kicks in if a registered triple is missing for a historical run — deploy-skew-safe.
4. **Cost cap enforcement** — Hard cap at the agent-loop boundary. After each turn the runner sums actual + estimated next-turn cost against `tool_grants.dollar_cap`. If projected next-turn cost would exceed, the runner finalizes the brief with a `system.cost_cap_hit` block prepended, status = `succeeded_with_truncation`. The agent never sees a partial cap warning — it sees a clean shutdown signal between turns.
5. **Worker process deployment** — New Railway service `neura-worker` from the same Docker image as `neura-api`. Different start command (`uv run python -m neura.automations.worker`). Shares the Redis + Postgres infrastructure. Two replicas at launch, autoscaled by queue depth later.
6. **Schedule timezone semantics** — Per-automation `schedule_tz` (IANA string, default `UTC`). `next_run_at` is computed via `croniter(schedule_cron, base=now_in_tz, ret_type=datetime)` then stored as UTC. DST transitions handled by croniter; the scheduler advances `next_run_at` after every successful tick claim. Edge case: if a daily-9am schedule's "9am" falls into a non-existent DST hour, croniter picks the next valid instant.
7. **Permissions** — Org-scope automations: create requires `user.role == 'admin'`; pause and edit-recipe require `user.role == 'admin' OR user.id == owner_user_id`. User-scope automations: all operations are owner-only. The org "service user" identity (used to own org-wide chats) is created by migration `041` with role=`system`.
8. **Brief markdown vs blocks fallback** — Two-strike retry. Strike 1: validation failure → corrective system message + retry once. Strike 2: failure again → coerce assistant message to a single `paragraph` block with the raw markdown; mark run `succeeded_with_fallback`; emit a Langfuse score `brief.fallback=1` for alerting. The Chat thread reflects the corrective turn so the user can see what happened.

## Phased delivery

| Phase | Scope | Linear ticket (placeholder) | Exit signal |
|---|---|---|---|
| 1 | DB schema + Alembic, `AutomationKind` base + registry, `GitHubShipBrief` kind, `POST /automations/tick`, Redis queue, `neura-worker` service, runner agent loop, Langfuse wiring, `POST /automations/{id}/run` "Run now" API. Brief renders as raw JSON in the existing chat UI until phase 2. | TBD-1 | Run-now produces a valid Brief JSON for the canary against a real GitHub App installation. |
| 2 | Frontend `BriefBlockRegistry`, three canary block React components, tool-call message variant in chat (expanded by default for automation chats), run metadata pill, structured-brief message variant. | TBD-2 | Brief renders as rich cards in chat; replying continues the agent loop with full context. |
| 3 | `/automations` list page (scope badge, last/next, success sparkline, model, cost), `/automations/[id]` detail page (run history, "Run now", "Pause", edit form). Permissions enforced. | TBD-3 | Admin can create/pause/edit org-wide automations from the UI. |
| 4 | Fan-out resolver in scheduler + worker; `user_identity_links` table + `/settings/identities` page; `MeetingBrief` kind reading the Notion "Product Meetings" database; sibling-switcher UI on fan-out child briefs; Notion daily digest kind (org-wide, no fan-out — comes nearly free). | TBD-4 | Per-employee meeting brief lands a personalized brief in each user's chat list at 09:00 UTC; Notion daily digest lands in the org-visible chat. |
| Later | Calendar view, PR-merge retrospective kind with approval-gated memory edits (depends on parallel webhook work), chained automations, Slack/email delivery, cost alerts. | — | — |

## Tests / verification

| Gate | How |
|---|---|
| Unit — `AutomationKind` registry | `uv run pytest tests/test_automation_registry.py` — registration, `(kind, version)` resolution, missing-kind error. |
| Unit — scheduler | `uv run pytest tests/test_automation_scheduler.py` — `next_run_at` advancement in DST, paused-skip, idempotent re-tick, IANA-tz parsing. |
| Unit — runner | `uv run pytest tests/test_automation_runner.py` — brief validation, two-strike fallback, cost-cap shutdown between turns, status transitions. |
| Unit — `GitHubShipBrief` | `uv run pytest tests/test_github_ship_brief.py` — fixture GitHub-App response → fixture brief; deterministic with `respx`. |
| Integration — tick → queue → worker | `uv run pytest tests/test_automations_e2e.py` — POST `/automations/tick` with HMAC, observe Redis enqueue, run worker against fixture kind, assert Chat row with brief message. |
| Integration — chat continuation | `uv run pytest tests/test_automation_chat_continuation.py` — assert a reply to an automation chat reuses the existing chat agent and inherits trace + tools. |
| Frontend — block registry | `frontend/src/components/brief/registry.test.tsx` — unknown `(kind, version, type)` triple renders fallback; known triple renders correct component. |
| E2E — canary | Manual: paused new `github_ship_brief` row, "Run now", verify brief renders in `/automations/{id}` with three block types. Promote to automated e2e in phase 3. |
| Ops | `uv run neura docs check --format json` passes; `neura-worker` Railway service health = green; tick endpoint returns 200 on Railway-cron ping. |

## Exit criteria

- [ ] Alembic migration `041_automations` lands on `main` with downgrade.
- [ ] `AutomationKind` ABC, `GitHubShipBrief`, runner, scheduler, worker, tick endpoint all merged behind a feature flag `AUTOMATIONS_ENABLED`.
- [ ] One real `Automation` row for `github_ship_brief` running daily at 09:00 UTC in production.
- [ ] One full week of green runs (7 consecutive `succeeded` status) without manual intervention.
- [ ] Phase 2 ships the rich brief renderer + chat upgrades; the daily brief renders as cards, not JSON.
- [ ] Phase 3 ships the `/automations` page; admins can pause/edit from the UI.
- [ ] Phase 4 ships `MeetingBrief` against the Notion "Product Meetings" database with fan-out per attendee; per-employee briefs land in each user's chat list.
- [ ] [ADR-0019](../../decisions/0019-automation-run-is-a-chat.md) and [ADR-0020](../../decisions/0020-hybrid-automation-recipe-storage.md) merged with `status: accepted`.
- [ ] Encyclopedia entries for `automations`, `automation_runs`; reference doc for `AutomationKind` interface.
- [ ] Tracking GitHub Issue + four phase issues exist on `abhirupghosh/neura` with this spec linked.

## Open questions (deferred — not blocking v1)

1. **TypeScript types for blocks** — generate from a JSON schema endpoint at build-time, or hand-author + lint for parity? Phase-2 implementation detail; doesn't affect v1.
2. **Cost forecasting for the cap** — projected-next-turn cost is currently a heuristic (last-turn cost × 1.2). If runs routinely overshoot the cap by one turn, switch to model-side budget enforcement (e.g., Anthropic `max_tokens` derived from remaining budget). Track after one week of canary data.
3. **Brief diffing across runs** — should yesterday's brief inform today's prompt to surface deltas only? Phase-4+ concern.
4. **User-scope automations** — the data model supports them, but no v1 use case. Wait for a real user request before exposing the create flow to non-admins.

## References

- ADR: [decisions/0019-automation-run-is-a-chat.md](../../decisions/0019-automation-run-is-a-chat.md) — Run = Chat
- ADR: [decisions/0020-hybrid-automation-recipe-storage.md](../../decisions/0020-hybrid-automation-recipe-storage.md) — hybrid recipe storage
- ADR: [decisions/0007-langfuse-observability-and-chat-feedback.md](../../decisions/0007-langfuse-observability-and-chat-feedback.md) — Langfuse trace + chat feedback (reused)
- ADR: [decisions/0016-github-app-auth-model.md](../../decisions/0016-github-app-auth-model.md) — GitHub App installation auth (reused)
- ADR: [decisions/0009-fastmcp-mounted-inside-fastapi.md](../../decisions/0009-fastmcp-mounted-inside-fastapi.md) — MCP server hosting model (reused for the tool layer)
- Related project: [005-observability/spec.md](../005-observability/spec.md) — Langfuse + chat feedback substrate.
- Related project: [009-langfuse-integration/spec.md](../009-langfuse-integration/spec.md) — Langfuse SDK wiring deep-dive.
- Related project: [011-prd-orchestration/spec.md](../011-prd-orchestration/spec.md) — adjacent agent-loop pattern (one-shot, human-invoked).
- Architecture (to be updated): `docs/architecture/agents.md` (new "Automations" section), `docs/architecture/observability.md` (extend "Langfuse traces" with automation tags).
- Encyclopedia (to be created): `docs/encyclopedia/db/automations.md`, `docs/encyclopedia/db/automation_runs.md`.
- Reference (to be created): `docs/reference/automations/kind-interface.md`.

## Documentation impact

Per [ADR-0012](../../decisions/0012-three-layer-docs-schema-rule.md) (three-layer docs schema), every schema change must ship with column comments + generated reference + encyclopedia index. Phase 1 must include:

- `docs/encyclopedia/db/automations.md` and `docs/encyclopedia/db/automation_runs.md` (new tables).
- Update to `docs/architecture/agents.md` adding an "Automations" section.
- Update to `docs/architecture/observability.md` extending the Langfuse-tags table with automation dimensions.
- New `docs/reference/automations/CLAUDE.md` router and `docs/reference/automations/kind-interface.md`.
- Update the docs router `docs/CLAUDE.md` table to include automations reference.
- Update the projects router `docs/projects/CLAUDE.md` with project 014.

These are tracked as scope items in Phase 1, not deferred.
