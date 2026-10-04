---
doc_id: decisions.0021-agent-workbench-mcp-consolidation
title: 0021 — Consolidated /mcp/agent-workbench MCP server
section: decisions
type: adr
doc_kind: adr_madr
status: accepted
sync_mode: manual
owners:
- team: platform
created_at: '2026-05-28'
last_updated: '2026-05-28'
last_reviewed_at: '2026-05-28'
review_due_at: '2027-05-28'
review_cadence: 365d
human_summary: Replaces the three overlapping agent-state MCP servers (agent-orchestrator, pr-evidence,
  agent-memory) with one /mcp/agent-workbench server whose tools cover claims, progress, linking, learnings,
  and evidence on unified Postgres tables.
machine_summary: ADR-0021 (NEURA-619). Single MCP server POST /mcp/agent-workbench with 13 tools (claim_ticket,
  heartbeat, release_ticket, record_progress, get_context, link, record_learning, evidence tools, ask-user
  long-poll companion) backed by unified agent_workbench learning/link tables; legacy /mcp/agent-orchestrator,
  /mcp/pr-evidence and /mcp/agent-memory are retired.
source_of_truth: markdown_frontmatter
generated_from: null
audiences:
- engineer
- agent
- reviewer
systems:
- mcp
- agent-workbench
- agent-orchestration
related_docs:
  implements: []
  depends_on: []
  governed_by: []
  verified_by: []
  supersedes: []
  superseded_by: []
  related_to:
  - decisions.0001-agent-workbench-mcp
  - decisions.0017-ticket-claim-ownership
disclosure_group: overview
source_paths:
  md: docs/decisions/0021-agent-workbench-mcp-consolidation.md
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
- date: '2026-05-28'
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
date: '2026-05-28'
deciders: Abhirup Ghosh
consulted: []
informed: Neura engineering
linear: NEURA-619
---

# 0021 — Consolidated `/mcp/agent-workbench` MCP server

## Context and problem statement

Neura currently hosts **three** MCP servers covering overlapping
agent-state concerns:

| Server | Tools | Tables | Scope |
|--------|-------|--------|-------|
| `/mcp/agent-orchestrator` | 11 | `agent_orchestrator.{ticket_claim, ticket_repos, ticket_progress, ticket_question, ticket_learning}` | Ticket-scoped: claim / heartbeat / progress / ask-user / ticket-scoped memory + repo linkage |
| `/mcp/pr-evidence` | 7 | `agent_workbench.{pr_link, pr_evidence}` | PR-scoped: PR↔ticket link + evidence uploads |
| `/mcp/agent-memory` | 6 | `agent_workbench.agent_learning` | PR/repo-scoped: agent memory |

The three servers were grown independently (NEURA-535 then NEU-3 → NEU-5)
and the schema reflects that — there are **two parallel "learning"
tables** (`ticket_learning` and `agent_learning`) and **two parallel
"link" tables** (`ticket_repos` and `pr_link`), each with their own
CRUD repo and MCP surface.

Pain symptoms:

- **24 tool descriptions** for what is conceptually 12. Agents reading
  the MCP introspection blob hit ambiguity — "do I call `record_learning`
  or `record_ticket_learning`?".
- **Two schemas to keep in sync** when a learning needs to span a ticket
  *and* a PR. Today you'd have to write two rows.
- **`get_ticket_context` and `get_pr_context` return overlapping
  bundles** — agents that started from a ticket call one, agents that
  started from a PR call the other. Neither closes over both views.
- **CLAUDE.md snippet for downstream repos** grew to ~30 lines of
  per-tool docs that mostly differ in name only.

## Decision

Land a single new MCP server at `POST /mcp/agent-workbench` with **13
tools** (12 task-flow + 1 long-poll companion) backed by **two unified
Postgres tables**:

| New tool | Replaces | Notes |
|---|---|---|
| `claim_ticket` | `agent-orchestrator.claim_ticket` | Same shape. |
| `heartbeat` | `agent-orchestrator.heartbeat` | Same shape. |
| `release_ticket` | `agent-orchestrator.release_ticket` | Same shape. |
| `record_progress` | `agent-orchestrator.post_progress` | Renamed. |
| `get_context` | `agent-orchestrator.get_ticket_context` + `pr-evidence.get_pr_context` | Exactly one of `(linear_issue_id)` OR `(repo, pr_number)`. PR scope resolves the linked ticket. |
| `link` | `agent-orchestrator.link_repo` + `pr-evidence.link_pr_ticket` | `pr_number=None` is the ticket↔repo case. |
| `record_learning` | `agent-orchestrator.record_ticket_learning` + `agent-memory.record_learning` | Nullable scope columns. |
| `search_learnings` | `agent-orchestrator.search_ticket_learnings` + `agent-memory.search_learnings` + `agent-memory.list_learnings_for_pr` | Filters compose. |
| `upload_evidence` | `pr-evidence.upload_evidence` | Same shape. |
| `list_evidence` | `pr-evidence.list_evidence` | Same shape. |
| `get_evidence` | `pr-evidence.get_evidence` | Same shape. |
| `ask_user` | `agent-orchestrator.ask_user_question` | Renamed. |
| `wait_for_answer` | `agent-orchestrator.wait_for_answer` | Same shape. |

**Dropped from the new MCP surface** (moved to a follow-up `uv run
neura workbench ...` CLI subcommand, NOT built in this PR):

- `list_repos` — derivable from `get_context`.
- `list_learnings_for_pr` — equivalent to `search_learnings` with the
  PR filter.
- `get_learning` / `delete_learning` / `tag_learning` — admin verbs
  that don't need MCP cardinality.
- `delete_evidence` — admin verb.
- `unlink_pr_ticket` — admin verb.

### Schema

Two new tables under the existing `agent_workbench` schema:

```sql
CREATE TABLE agent_workbench.learning (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    linear_issue_id TEXT,           -- nullable, scope component
    repo            TEXT,           -- nullable, scope component
    pr_number       INTEGER,        -- nullable, scope component
    agent_id        TEXT NOT NULL,
    kind            TEXT NOT NULL,  -- CHECK in (root_cause, ...)
    severity        TEXT NOT NULL DEFAULT 'info',
    title           TEXT,
    body            TEXT NOT NULL,
    tags            TEXT[] NOT NULL DEFAULT '{}',
    related_evidence_ids UUID[] NOT NULL DEFAULT '{}',
    metadata        JSONB NOT NULL DEFAULT '{}',
    created_by      TEXT,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    search_tsv      TSVECTOR GENERATED ALWAYS AS (...) STORED,
    CHECK (linear_issue_id IS NOT NULL OR repo IS NOT NULL)
);
```

```sql
CREATE TABLE agent_workbench.link (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    linear_issue_id TEXT NOT NULL,
    repo            TEXT NOT NULL,
    pr_number       INTEGER,        -- null = ticket↔repo link
    title           TEXT,
    branch          TEXT,
    base_branch     TEXT DEFAULT 'main',
    pr_url          TEXT,
    pr_state        TEXT,
    metadata        JSONB NOT NULL DEFAULT '{}',
    created_by      TEXT,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE UNIQUE INDEX uq_link_ticket_repo
    ON agent_workbench.link (linear_issue_id, repo)
    WHERE pr_number IS NULL;
CREATE UNIQUE INDEX uq_link_pr
    ON agent_workbench.link (repo, pr_number)
    WHERE pr_number IS NOT NULL;
```

Both tables get the standard idx_* + GIN(tags) + GIN(search_tsv)
coverage.

### Schema-naming non-decision

We considered renaming the `agent_orchestrator` schema and folding
everything under one `agent_workbench` namespace. **Rejected**: the
`agent_orchestrator` schema name is referenced in several adjacent
ADRs (0017, 0018), tests, and Railway monitoring queries, and the
rename buys nothing functional. The unified tables land under
`agent_workbench` because the new MCP server's mount path and its
primary pool already live there — schema names follow the tool.

### Backfill (Alembic 044_workbench_consolidation)

Forward migration copies rows out of the four legacy tables into the
two new ones:

- `agent_orchestrator.ticket_learning` → `agent_workbench.learning`
  (ticket-only rows; `repo`/`pr_number` set to NULL).
- `agent_workbench.agent_learning` → `agent_workbench.learning`
  (PR/repo rows; `linear_issue_id` set to NULL).
- `agent_orchestrator.ticket_repos` → `agent_workbench.link`
  (`pr_number=NULL`).
- `agent_workbench.pr_link` → `agent_workbench.link`. Rows where
  `linear_ticket_id IS NULL` are intentionally **dropped**; the new
  schema requires `linear_issue_id NOT NULL`. The skipped count is
  logged via `RAISE NOTICE` so operators can audit.

Old tables are **NOT** dropped in this migration. Both surfaces (legacy
+ new) coexist during a 4-week deprecation window; a follow-up PR
drops the legacy mounts + four old tables once telemetry confirms no
live traffic.

### Deprecation strategy

Every existing legacy tool's `description` is prefixed with:

```
[DEPRECATED → /mcp/agent-workbench/<new_tool>] This tool will be
removed once telemetry shows no live traffic (targeting ~4 weeks
after the consolidated server ships).
```

Behaviour is unchanged on the legacy servers. Clients reading the MCP
tool list see the move immediately; clients that ignore descriptions
keep working. After 4 weeks a follow-up PR:

1. Unmounts the three legacy servers from `main.py`.
2. Drops the four old tables in a fresh Alembic migration.
3. Removes the legacy modules.

## Consequences

**Positive**

- Tool count: 24 → 13 (1 long-poll companion stays).
- One repo verb per concept. Agents stop asking "which one?".
- Cross-scope learnings: a single row can carry both
  `linear_issue_id` and `(repo, pr_number)`, surfacing in both
  `search_learnings` filter paths.
- Backfill is forward-only — old data is preserved, no destructive
  step in the up migration.

**Negative**

- Temporary write-twice surface area: writes against the legacy
  servers don't propagate to the new tables. Telemetry (per-tool
  call counts) needs to be watched during the deprecation window so
  the cutover doesn't strand active clients.
- A future cleanup migration is required (drop legacy tables + mounts).

## Alternatives considered

1. **Single schema (everything under `agent_workbench`).** Rejected as
   noted above — schema rename ripples through too many places for the
   functional gain.
2. **Drop tools without consolidating schema.** Rejected: half the
   pain is the parallel `ticket_learning` / `agent_learning` divide,
   which is invisible to clients but bites every cross-scope query.
3. **Inline cutover (drop old tables in this PR).** Rejected per the
   brief's deprecation-window mandate. Active clients (the running
   Claude Code sessions, the orchestrator runner, etc.) need a
   gradual transition.

## Related

- NEURA-617 — lazy fan-out deps
- NEURA-618 — claim-history endpoint
- ADR-0017 — ticket-claim ownership (atomic single-active enforcement).
- ADR-0018 — long-running MCP tools (ask-user keep-alive contract).
