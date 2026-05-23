---
doc_id: projects.012-documentation-overhaul
title: 012. Documentation Overhaul (Diátaxis + agent-readable)
section: projects
type: spec
doc_kind: project_spec
status: in-progress
sync_mode: manual
owners:
  - team: platform
    name: docs-overhaul
created_at: '2026-05-23'
last_updated: '2026-05-23'
last_reviewed_at: '2026-05-23'
review_due_at: '2026-06-23'
review_cadence: 30d
human_summary: Exhaustive documentation overhaul that adopts pepper's Diátaxis layout, frontmatter contract, paired MD/HTML surfaces, and agent index — applied to every source surface in neura (api, db, flows, mcp, tools, skills, memory, agents, webhooks) plus a ~15-ADR backfill and runbook/project/encyclopedia coverage.
machine_summary: Two-phase docs overhaul. Phase 1 (single Opus scaffolder, PR1) reshapes folders, writes per-directory CLAUDE.md routers, scaffolds every planned doc with valid frontmatter + paired HTML stubs + regenerated agent index. Phase 2 dispatches five parallel Opus content-filler agents per Diátaxis quadrant landing as PR2–PR6. Phase 3 single Opus polish agent runs the docs check gate + cross-link verification + embeddings rebuild (PR7).
source_of_truth: markdown_frontmatter
generated_from: null
audiences: [engineer, agent]
systems: [docs-platform]
related_docs:
  implements: []
  depends_on: []
  governed_by: []
  verified_by: []
  supersedes: []
  superseded_by: []
  related_to: []
disclosure_group: projects
source_paths:
  md: docs/projects/012-documentation-overhaul/spec.md
  html: docs/projects/012-documentation-overhaul/spec.html
metadata_quality:
  state: human_reviewed
  inferred_from: []
  review_required_fields: []
changelog:
  - date: '2026-05-23'
    author: docs-overhaul-orchestrator
    change_type: created
    summary: Initial spec for the documentation overhaul project (Diátaxis layout adoption, ~15 ADR backfill, exhaustive reference coverage, agent index regeneration).
    content_changed: true
    reviewers: []
    related_pr: null
order: 12
summary: Documentation overhaul project spec — north star for the scaffolder + content-filler + polish agents.
---

# 012. Documentation Overhaul (Diátaxis + agent-readable)

> **Companion HTML:** [docs.html/projects/012-documentation-overhaul/spec.html](../../../docs.html/projects/012-documentation-overhaul/spec.html)

## Problem

Today's `docs/` tree has 61 files, with strong governance scaffolding (frontmatter contract, doc CLI, paired MD/HTML, `_agent/` index) but near-zero coverage of the actual code surface. Audit findings (full report in agent context):

- **Zero docs** across 18 FastAPI routers, 8 flows, 34 Alembic migrations, agent backends, tools/skills/memory subsystems, the org-brain stack (autolink/brainstorm/entities/identity/ingest/retrieval/crons/queue/meetings/notion/outlook/teams/figma), webhook adapters (GitHub, Linear, Slack), Better Auth surface, and production deployment.
- **1 of ~15 shipped architectural decisions** has an ADR (`decisions/0001-agent-workbench-mcp.md`).
- **Two parallel ops folders** (`docs/ops/` and `docs/operations/`) need unification.
- **Top-level planning docs** (`DESIGN.md`, `ORCHESTRATION_PLAN.md`, `NEURA_COMPLIANCE_REPORT.md`, `claude_code_and_codex_streaming_plan.md`) live in the repo root with no frontmatter — should be `docs/projects/NNN-slug/` entries.

Pepper's `docs-enhancements` worktree is the exemplar: 146 .md files, `.docs-pairs.yaml` manifest, `_agent/` index (`index.v1.json`, `graph.v1.json`, `questions.v1.json`, `embeddings.v1.jsonl`, `staleness.v1.json`, per-doc `chunks/*.jsonl`), per-directory CLAUDE.md routers, runbook 4-section template, MADR ADRs with inline `> Amended YYYY-MM-DD` blockquotes.

## Goal

Bring neura to pepper-grade docs coverage: every public surface has reference docs, every shipped architectural decision has an ADR, every operational procedure has a runbook, every shipped initiative has a project spec, and agents can navigate the tree via the `neura docs plan/explain/read` CLI without scanning files.

## Non-goals

- HTML revamp (`/html-doc-revamp` skill) — keep paired HTML stubs minimal; no Astro/Pretext visual treatment in this overhaul. Pair parity is enforced; visual polish is a future project.
- Frontend doc tree (`frontend/`) — scope limited to backend (`src/neura/`) + ops. Frontend gets one architecture overview but not per-component reference.
- Tutorials beyond a single "first contribution" entry — out of scope for first-pass exhaustive coverage.

## Scope

| Quadrant | Location | What lands |
|---|---|---|
| Reference | `docs/api/`, `docs/encyclopedia/`, `docs/reference/` | 18 routers, 40+ db models, 8 flows, 3 hosted + 9 consumed MCPs, tools/skills/memory/agents/webhooks |
| Explanation | `docs/architecture/`, `docs/encyclopedia/` | System overview, request lifecycle, agent backends, flow runner, MCP transport, org-brain, tenant context, observability, memory, tool budget |
| Decisions | `docs/decisions/` | ~15 backfilled ADRs (MADR format, accepted, dated to shipped commits) |
| How-to | `docs/runbooks/` | Deploy, rollback, secret rotation, RLS verify, mobile E2E, Greptile loop, Langfuse debug, smoke MCP, seed preview Postgres, migration rollback |
| Projects | `docs/projects/` | Per-initiative specs (postgres-cutover, agent-workbench, design-system, mobile-first, observability, orchestrator, streaming, plus this overhaul) |
| Integrations | `docs/integrations/` | Drop-in snippets per consumed MCP server |
| PR retros | `docs/pr/` | Keep as-is; Neura-specific genre |

## Folder migration map

```
docs/designs/*                   → docs/architecture/*
docs/ops/*  +  docs/operations/* → docs/runbooks/*
docs/api/admin.yaml              → keep (will be one of many)
docs/integrations/               → keep
docs/pr/                         → keep
docs/decisions/                  → keep + backfill 14 ADRs
docs/_agent/                     → keep + regenerate after every phase
docs/_assets/                    → keep
docs/index.md                    → rewrite as Diátaxis entry router

# new dirs
docs/encyclopedia/               → new (domain glossary + per-model db ref)
docs/projects/                   → new (absorb root-level planning docs)
docs/runbooks/                   → new (was ops/ + operations/)
docs/reference/                  → new (flows, mcp, tools, skills, memory, agents, webhooks)

# root planning docs migrated
/DESIGN.md                       → docs/projects/004-design-system/spec.md
/ORCHESTRATION_PLAN.md           → docs/projects/007-orchestrator/spec.md
/NEURA_COMPLIANCE_REPORT.md      → docs/projects/010-compliance-audit/spec.md
/claude_code_and_codex_streaming_plan.md → docs/projects/008-agent-streaming/spec.md
```

## Frontmatter contract (from md-doc-author skill)

Every authored doc carries the full frontmatter block defined in `~/.claude/skills/md-doc-author/SKILL.md` §3. Required fields: `doc_id` (format `area.slug`), `title`, `section`, `type`, `doc_kind`, `status`, `sync_mode`, `owners`, `created_at`, `last_updated`, `last_reviewed_at`, `review_due_at`, `review_cadence`, `human_summary`, `machine_summary`, `source_of_truth`, `generated_from`, `audiences`, `systems`, `related_docs` (with typed sub-keys), `recommended_next_docs` (when natural next-hops aren't in `related_docs`), `disclosure_group`, `source_paths.md` + `source_paths.html`, `metadata_quality`, `changelog`, `order`, `summary`.

Type vocab: `system | module | concept | term | runbook | adr | spec | api-route | schema-table | index`.
Doc-kind vocab: `architecture_overview | architecture_detail | encyclopedia_concept | encyclopedia_index | runbook | adr_madr | project_spec | project_phase | api_reference`.

## Three-layer rule for DB changes

Per `md-doc-author` skill §4: every Alembic migration that lands a schema change moves all three layers in the same PR.

1. **Source of truth** — every `mapped_column` carries `comment=...`; every model docstring references the governing ADR (`ADR-NNNN`, `§Decision`); migration header includes `Tenant scope: Yes|No`.
2. **Generated reference** — `docs/architecture/schema/` or `docs/reference/db/<table>.md` (auto-generated from SQLAlchemy comments).
3. **Domain index** — `docs/encyclopedia/<area>.md` indexes tables by area; new table must appear as `` `table_name` ``.

This overhaul backfills layer 3 (encyclopedia) for the existing 34 migrations. Layer 1 backfill (column comments) is deferred to a follow-up.

## Cross-reference discipline

Two-layer cross-refs everywhere except narrow reference docs:

1. **Typed `related_docs`** in frontmatter — machine-traversable, what `neura docs` CLI follows.
2. **Markdown body links** — human-readable, reference-style at file bottom (`[name][1]` with `[1]: path` collected at bottom). Drift-control verifies reference form.

Every architecture/encyclopedia doc cites (a) implementing source paths in reference-link form, (b) governing ADR(s) via `related_docs.governed_by` AND in prose ("per ADR-0010, …").

## ADR backfill list (Phase 2 PR4)

| ADR | Title | Decision moment (commit / date) |
|---|---|---|
| 0002 | Agent backend choice (Claude SDK / Claude CLI / Codex / OpenRouter proxy) | initial agents/ landing |
| 0003 | MCP transport (Streamable HTTP via FastMCP) | mcp/ + design_system/ landing |
| 0004 | Better Auth + per-user tokens | auth_routes.py landing |
| 0005 | Postgres + RLS for multi-tenancy | postgres cutover |
| 0006 | Paired MD/HTML docs + `.docs-pairs.yaml` | docs platform inception |
| 0007 | Langfuse observability + chat feedback | commit c0300fe |
| 0008 | Cloudflare R2 evidence storage (agent_workbench) | NEURA-535 |
| 0009 | FastMCP mounts inside FastAPI | design-system + agent-workbench |
| 0010 | Design-system schema v2 (nested sections) | commit 42d173c |
| 0011 | PRD-to-PR orchestrator (subprocess pipeline) | scripts/run-prd.sh |
| 0012 | Three-layer docs schema rule | docs-overhaul (this project) |
| 0013 | Postgres cutover (from MySQL) | docs/railway-postgres-cutover.md |
| 0014 | Infisical secrets management | .infisical.json landing |
| 0015 | Slack Socket Mode (opt-in via SLACK_APP_TOKEN) | slack/ landing |
| 0016 | GitHub App auth model (vs PAT) | github/ landing |

ADR-0001 (`agent-workbench-mcp`) already exists — keep.

## Phase plan

### Phase 1 — Scaffolder (PR1)

One Opus agent. Outputs:
1. Folder reshape per migration map.
2. Move root planning docs into `docs/projects/NNN-slug/spec.md`.
3. Create every planned new doc as an empty stub with valid frontmatter (`status: draft`, `metadata_quality.state: needs_human_review`, `review_required_fields` listing the gaps). Body has only an H1 + `## TODO` placeholder.
4. Paired `.html` stub for every doc (minimal HTML wrapper — just `<!-- frontmatter -->` comment block + H1 + TODO).
5. Per-directory `CLAUDE.md` router in each folder, listing children with a "Read when…" column.
6. Updated `.docs-pairs.yaml` listing every pair.
7. Templates: `docs/decisions/0000-template.md`, `docs/projects/000-template/spec.md`, `docs/runbooks/_template.md`, `docs/encyclopedia/_template.md`, `docs/architecture/_template.md`, `docs/api/_template.md`.
8. Rewrite `docs/CLAUDE.md` as the top-level agent router with Diátaxis filing rules and a "Read when…" table.
9. Rewrite `docs/index.md` as the human-facing landing page.
10. Run `uv run neura docs check` and `uv run neura docs index build` to regenerate `docs/_agent/`.

Exit criteria: `neura docs check` passes; every pair listed in `.docs-pairs.yaml` exists; index regenerated; no MD without HTML pair and vice versa.

### Phase 2 — Content fillers (PR2–PR6, parallel)

Five Opus agents, one per quadrant:

- **PR2 (reference-author)** — `docs/api/`, `docs/encyclopedia/db/`, `docs/reference/{flows,mcp,tools,skills,memory,agents,webhooks}/`.
- **PR3 (architecture-author)** — `docs/architecture/`, `docs/encyclopedia/` non-db entries.
- **PR4 (adr-author)** — `docs/decisions/0002…0016`.
- **PR5 (runbook-author)** — `docs/runbooks/`.
- **PR6 (project-author)** — `docs/projects/NNN-slug/` entries absorbed from root planning docs + shipped initiatives.

Each agent: starts from the empty stubs scaffolded in Phase 1, fills content following the templates, citing source paths in reference-link form, linking ADRs via `related_docs.governed_by`, and flipping `metadata_quality.state: complete` when fully filled (leaves `needs_human_review` for genuinely-uncertain fields like ownership).

### Phase 3 — Polish (PR7)

One Opus agent: `uv run neura docs check`, verify every reference link resolves, rebuild `docs/_agent/` index with embeddings (Ollama `all-minilm` 384-d), populate `docs/_agent/questions.v1.json` FAQ map (~30 questions), stale-doc sweep.

## Tests / verification

| Gate | How |
|---|---|
| Pair parity | `uv run neura docs check --format json` (existing CLI) |
| Frontmatter completeness | Same CLI validates required fields |
| Cross-ref resolution | Reference links resolve; ADRs cited exist |
| Index freshness | `uv run neura docs index check` |
| Embedding coverage | `embeddings.v1.jsonl` covers every doc post-PR7 |
| `metadata_quality` ratchet | Final `needs_human_review` count tracked in this spec's changelog |

## Exit criteria

- Every src/neura/ submodule with a public surface has a reference doc.
- 15 ADRs total (1 existing + 14 backfilled).
- Zero `docs/designs/`, `docs/ops/`, `docs/operations/` references — all migrated.
- Root planning docs migrated to `docs/projects/NNN-slug/`.
- `docs/CLAUDE.md` is the agent entry-point router.
- `neura docs check` passes; index rebuilt; embeddings present.
- This spec's changelog has a "shipped" entry.

## Open questions

- **HTML pair fidelity** — Scaffolder produces minimal HTML stubs. Should a follow-up project run `/html-doc-revamp` to polish architecture/encyclopedia surfaces? (Out of scope here.)
- **Layer 1 (column comments) backfill** — 40+ models need `mapped_column(..., comment=...)`. Tracked as follow-up project, not blocking this overhaul.
- **Frontend docs** — Single architecture overview is in scope. Per-component reference deferred.
- **Tutorial coverage** — Only "first contribution" tutorial is in scope. Tutorial-quadrant expansion deferred.

## References

- Skill: `~/.claude/skills/md-doc-author/SKILL.md` — frontmatter contract, Diátaxis decision tree, three-layer rule
- Exemplar: `/home/abhirup/code/pepper/.claude/worktrees/docs-enhancements/docs/` — pepper's applied patterns
- Audit: in agent context (subagent reports from initial research pass)
- Doc CLI: `src/neura/docs_cli.py` (`uv run neura docs plan/explain/read/index/check`)
