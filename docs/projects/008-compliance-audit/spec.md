---
doc_id: projects.008-compliance-audit
title: 008. Compliance Audit (Repo + Workflow Gaps)
section: projects
type: spec
doc_kind: project_spec
status: shipped
sync_mode: manual
owners:
- team: platform
created_at: '2026-05-23'
last_updated: '2026-05-23'
last_reviewed_at: '2026-05-23'
review_due_at: '2026-08-23'
review_cadence: 90d
human_summary: Compliance audit (2026-02-27 snapshot) cataloging 18 repo + workflow requirements against the neura / platform / neura-web tri-repo set. Identified critical gaps (`git push` not implemented, Linear issue creation never wired, Notion completely absent, no CI/CD, no Dockerfile) and a 5-phase remediation plan. Most Phase 1-3 gaps have since shipped (CI/CD via .github/workflows/ci.yml, git push, Linear MCP wiring, Notion connector).
machine_summary: "Compliance-audit project spec covering the 2026-02-27 audit of neura plus sibling repos platform and neura-web. Catalogs 18 per-repo requirements (setup docs, test/lint/deploy commands, configurable ports, log paths, health checks, .neura/agent.yaml manifests, CI/CD, Dockerfile, Notion + S3 + git push + Linear issue creation), the resulting gaps, proposed manifests, missing scripts, the 5-phase remediation order, port-allocation strategy for multi-worktree operation, and open questions. Most critical-path items have shipped post-audit; this spec is the historical record."
source_of_truth: markdown_frontmatter
generated_from: null
audiences:
- engineer
- reviewer
systems:
- compliance
- ci
- infrastructure
related_docs:
  implements: []
  depends_on: []
  governed_by: []
  verified_by: []
  supersedes: []
  superseded_by: []
  related_to:
  - projects.001-postgres-cutover
  - projects.005-observability
  - projects.009-langfuse-integration
  - architecture.deployment
disclosure_group: overview
source_paths:
  md: docs/projects/008-compliance-audit/spec.md
  html: docs/projects/008-compliance-audit/spec.html
metadata_quality:
  state: human_reviewed
  inferred_from: []
  review_required_fields: []
changelog:
- date: '2026-05-23'
  author: docs-overhaul-scaffolder
  change_type: metadata_backfill
  summary: Added frontmatter during Phase 1 of the documentation overhaul (project 012). Body content preserved from migration.
  content_changed: false
  reviewers: []
  related_pr: null
- date: '2026-05-23'
  author: docs-overhaul-project-author
  change_type: updated
  summary: Wrapped migrated /NEURA_COMPLIANCE_REPORT.md body in project-spec template (Problem / Goal / Non-goals / Scope / CONSTITUTION / Tests / Exit criteria / Open questions / References). Full audit findings + per-repo checklist + proposed remediation preserved verbatim as the audit appendix.
  content_changed: true
  reviewers: []
  related_pr: null
order: 8
summary: Compliance audit of neura / platform / neura-web — 18 requirements, gap catalog, 5-phase remediation order. Most Phase 1-3 items have since shipped.
---

# 008. Compliance Audit (Repo + Workflow Gaps)

> **Companion HTML:** [spec.html](spec.html)

## Problem

On 2026-02-27 (branch `feat/neura-frontend`, commit `a693fde`), the neura repo and its sibling repos `platform` (backend) and `neura-web` (customer-facing frontend) needed an explicit compliance review before agents could ship coordinated multi-repo work. The platform aspired to a tri-repo workflow where Neura clones each repo at runtime, creates a worktree, runs `git push`, opens a PR, logs the run to Notion, and stores artifacts in S3 — but several load-bearing primitives were missing:

- **`git push` was never implemented.** PR creation called `GitHubClient.create_pull_request()` but the branch was never pushed to the remote first; PRs would fail with "head branch not found."
- **Linear issue creation was wired in MCP (`save_issue` tool available) but never called from any flow.**
- **Notion was completely absent** — zero code references, no MCP server, no SDK dependency, no env vars.
- **S3 / artifact storage was completely absent** — no boto3, no AWS env vars.
- **No CI/CD pipeline existed.** `.github/workflows/ci.yml` was planned but not created; every commit relied on local lint + test discipline.
- **No Dockerfile.** Production runtime depended on host configuration.
- **No `.neura/agent.yaml` manifest** in any of the three repos, despite `/.neura/agent.yaml` being expected by RepoManager and the planned slash-command flow.
- **`platform` and `neura-web` were never cloned locally** — their stacks were inferred from labels, blocking accurate audit beyond "unknown."

Without these, the planned Slack `/neura-project` slash command (parse intent → create Linear project + issues → clone repos → create branches → create worktrees → log to Notion) could not be built. The audit catalogued every gap and proposed a 5-phase remediation order.

## Goal

Catalogue every gap between the planned tri-repo agent workflow and the 2026-02-27 codebase, propose `.neura/agent.yaml` manifests for all three repos, identify the critical-path missing primitives (`git push`, Linear wiring, Notion, CI/CD, port allocator), and order remediation work into 5 phases such that the Slack `/neura-project` slash command can be shipped end-to-end.

## Non-goals

- **Implementing all 18 requirements in this project.** This is the audit + plan. Each phase ships in its own follow-on project (see remediation status).
- **Per-repo deep dives into `platform` and `neura-web`.** Audit limited to local-config inspection; deep dives require cloning each repo (Phase 5 of remediation).
- **Replacing the existing flow architecture.** Gaps are wired into existing `FlowDefinition` + MCP + RepoManager primitives, not net-new architecture.
- **Choosing between Notion MCP and a native httpx client.** Audit lists the tradeoff; the decision is deferred to the Notion implementation project.

## Scope

| Layer | What lands | Source paths |
|---|---|---|
| Repo inventory | Tri-repo classification (platform / backend / frontend) + per-repo config snapshots | `repos/neura.yaml`, `repos/neura.yaml`, `repos/neura-web.yaml` |
| Per-repo checklist | 18-requirement compliance matrix per repo with PASS / FAIL / UNKNOWN status | This spec, Section 2 (appendix below) |
| Manifest proposals | Proposed `.neura/agent.yaml` for each of the three repos | This spec, Section 3 |
| Missing scripts | Frontend test script, per-worktree log router, CI workflow | This spec, Section 4 |
| Integration audit | Notion / Linear / S3 / git / Slack capability matrix | This spec, Section 6 |
| Remediation plan | 5-phase ordered work (foundation → Linear → Notion → project construct → per-repo onboarding) | This spec, Section 11 |
| Port allocation | Worktree port-range strategy (base 7900, range 10) for multi-worktree dev | This spec, Section 8 |

## CONSTITUTION-equivalent checklist

| Principle | How this project honors it |
|---|---|
| Source-grounded | Every audit row cites a concrete file path + grep evidence. No "should-exist" claims; only "does-exist" or "does-not-exist" verdicts. |
| Reversibility | Audit is a snapshot; remediation phases ship in isolated PRs each of which is independently revertable. |
| Per-repo scope | Each `.neura/agent.yaml` manifest is per-repo, with the repo's services / commands / dependencies / env_required enumerated. |
| Idempotency | Audit can be re-run against any commit; outputs the same gap list given the same code. |
| Tenant isolation | N/A at audit time; remediation projects that touch tenant-scoped tables call out RLS posture in their own ADR. |

## Tests / verification

| Gate | How |
|---|---|
| Re-audit | Running the audit against `main` should now show fewer FAILs than the 2026-02-27 snapshot. Specifically: CI/CD (PASS — `.github/workflows/ci.yml` lives), git push (PASS), Linear issue creation (PASS via `flows/`). |
| Manifest validation | Each proposed `.neura/agent.yaml` parses as valid YAML and matches the repo's actual `services` / `commands` / `env_required`. |
| Port allocator | `src/neura/server/port_allocator.py::allocate_ports(N)` returns disjoint ranges for N = 0…3 (no collisions, deterministic). |

## Exit criteria

- [x] 18-requirement checklist filled per repo (neura: 9 PASS / 9 FAIL at audit time).
- [x] `.neura/agent.yaml` proposals drafted for each repo.
- [x] Missing scripts proposed (frontend test, log router, CI workflow).
- [x] Integration audit complete (Notion / Linear / S3 / Slack / git).
- [x] 5-phase remediation order documented.
- [x] Port-allocation strategy proposed.
- [x] Critical-path gaps (Phase 1 of remediation: git push, CI/CD, manifest) have shipped post-audit.
- [ ] Re-audit on current `main` (deferred — should be re-run as part of a `compliance-audit-2026q2` follow-on).

## Open questions

The audit captured 10 open questions (see appendix Section 10 below). Notable ones still relevant:

1. **What is the stack for `platform` (backend)?** — Repo still not cloned locally as part of this audit. Deferred to per-repo onboarding.
2. **Notion MCP vs native client.** Decision deferred to the Notion integration project.
3. **S3 requirement** — is artifact storage actually needed for the Project Construct workflow, or is git sufficient? Still unresolved.
4. **Worker queue** — should `ProjectConstructFlow` run synchronously or be enqueued via arq (Redis worker)?

## References

- Related project: [001-postgres-cutover/spec.md](../001-postgres-cutover/spec.md) — one of the Phase 0 follow-ons that shipped after this audit.
- Related project: [005-observability/spec.md](../005-observability/spec.md) — observability follow-on (Langfuse + structured logs).
- Related project: [009-langfuse-integration/spec.md](../009-langfuse-integration/spec.md) — Langfuse integration shipped as part of observability remediation.
- Architecture: [architecture/deployment.md](../../architecture/deployment.md) — current deployment posture.
- CI workflow: `.github/workflows/ci.yml` (now exists; Phase 3 of remediation shipped).
- Historical ticket: NEURA-### — audit-driven backlog items (multiple, individual issues tracked per-phase).

---

# Audit appendix (verbatim 2026-02-27 report)

The following sections are the original compliance report preserved verbatim from the migrated `/NEURA_COMPLIANCE_REPORT.md`. They are the authoritative audit record. Sections that shipped post-audit are noted in the structured spec above.

# Neura Repo & Workflow Compliance Report

**Generated:** 2026-02-27
**Branch:** `feat/neura-frontend`
**Commit:** `a693fde`

---

## 1. Repository Inventory

| Repo | GitHub URL | Local Config | Classification | Stack / Runtime | Status |
|------|-----------|--------------|----------------|-----------------|--------|
| **neura** | `abhirupghosh/neura` | `repos/neura.yaml` | platform / agent orchestrator | Python 3.11 (FastAPI) + Node 20 (Next.js 16) | Active — this repo |
| **platform** | `abhirupghosh/platform` | `repos/neura.yaml` | backend / API | Unknown (labels: backend, api, infra) | Referenced only |
| **neura-web** | `abhirupghosh/neura-web` | `repos/neura-web.yaml` | frontend / UI | Unknown (labels: frontend, ui, nextjs) | Referenced only |

### Repo Config Details

```yaml
# repos/neura.yaml
owner: abhirupghosh
name: neura
default_branch: main
default_provider: claude
auto_merge: true          # ← only repo with auto-merge on

# repos/neura.yaml
owner: abhirupghosh
name: platform
default_branch: main
default_provider: claude
auto_merge: false

# repos/neura-web.yaml
owner: abhirupghosh
name: neura-web
default_branch: main
default_provider: claude
auto_merge: false
```

> **Note:** `platform` and `neura-web` are referenced but never cloned locally in this workspace. Their stacks are inferred from labels. Neura can clone them at runtime via `RepoManager`.

---

## 2. Compliance Checklist (Per-Repo)

### 2a. neura (this repo)

| # | Requirement | Status | Detail |
|---|------------|--------|--------|
| 1 | Scoped setup documentation | **PASS** | `CLAUDE.md` + `PLAN.md` + `.env.example` |
| 2 | Setup command for local dev | **PASS** | `scripts/setup.sh` (validates prereqs, runs `uv sync --extra dev`) |
| 3 | Unit test command | **PASS** | `uv run pytest` (100+ test files, pytest-asyncio, coverage) |
| 4 | Lint command | **PASS** | `uv run ruff check src tests` |
| 5 | Deploy/dev server command | **PASS** | `pm2 start ecosystem.config.js` (3 processes) |
| 6 | Configurable port | **PASS** | `PORT=7891` env var; API hardcoded `7892` in ecosystem.config.js |
| 7 | Frontend plain-text test script | **FAIL** | No `scripts/neura/test_frontend.sh` exists |
| 8 | Predictable log file path | **PASS** | `logs/neura-{api,frontend,worker}-{out,error}.log` via PM2 |
| 9 | Health check endpoint | **PASS** | `GET /health` + `scripts/health_check.sh` |
| 10 | `.neura/agent.yaml` manifest | **FAIL** | No `.neura/` directory exists |
| 11 | CI/CD pipeline | **FAIL** | `.github/workflows/ci.yml` planned but not created |
| 12 | Dockerfile / container | **FAIL** | No Dockerfile or docker-compose.yml |
| 13 | Notion integration | **FAIL** | Zero references to Notion in entire codebase |
| 14 | S3 artifact storage | **FAIL** | Zero references to S3/boto3/AWS in codebase |
| 15 | `git push` in git module | **FAIL** | Push not implemented — agents assumed to handle it |
| 16 | Linear issue creation wired | **FAIL** | MCP tool `save_issue` available but never called |
| 17 | Linear project/milestone creation | **FAIL** | Not in MCP `always_loaded_tools` |
| 18 | Slash commands (Slack) | **FAIL** | No slash commands registered; mention-only |

### 2b. platform (backend — remote only)

| # | Requirement | Status | Detail |
|---|------------|--------|--------|
| 1 | Scoped docs (`docs/neura.md`) | **UNKNOWN** | Repo not cloned locally |
| 2 | Setup / test / deploy scripts | **UNKNOWN** | Need to clone & inspect |
| 3 | `.neura/agent.yaml` | **UNKNOWN** | Need to verify |
| 4 | Configurable port | **UNKNOWN** | Likely Rails/Python — verify |
| 5 | Log path for tailing | **UNKNOWN** | Need to inspect |

### 2c. neura-web (frontend — remote only)

| # | Requirement | Status | Detail |
|---|------------|--------|--------|
| 1 | Scoped docs (`docs/neura.md`) | **UNKNOWN** | Repo not cloned locally |
| 2 | Frontend test script | **UNKNOWN** | Expected: `scripts/neura/test_frontend.sh` |
| 3 | `.neura/agent.yaml` | **UNKNOWN** | Need to verify |
| 4 | Configurable port (Next.js) | **LIKELY PASS** | Next.js supports `PORT=` natively |
| 5 | Log path for tailing | **UNKNOWN** | Need to inspect |

---

## 3. Proposed `.neura/agent.yaml` Manifests

### 3a. neura

```yaml
# .neura/agent.yaml — neura (platform)
repo:
  owner: abhirupghosh
  name: neura
  classification: platform
  stack: python-3.11
  runtime:
    - python
    - node

services:
  - name: neura-api
    type: backend
    port: 7892
    start: "uv run uvicorn neura.main:app --host 127.0.0.1 --port ${PORT:-7892}"
    health: "http://127.0.0.1:${PORT:-7892}/health"
    logs: "logs/neura-api-error.log"

  - name: neura-frontend
    type: frontend
    port: 7891
    start: "cd frontend && npm start"
    health: "http://127.0.0.1:${PORT:-7891}"
    logs: "logs/neura-frontend-error.log"

  - name: neura-worker
    type: worker
    start: "uv run python -m neura.queue.run_worker"
    logs: "logs/neura-worker-error.log"

commands:
  setup: "scripts/setup.sh"
  test: "uv run pytest"
  test_frontend: "cd frontend && npm test"
  lint: "uv run ruff check src tests"
  format: "uv run ruff format src tests"
  health: "scripts/health_check.sh"
  dev: "pm2 start ecosystem.config.js"
  stop: "pm2 stop all"

dependencies:
  - redis
  - mysql

env_required:
  - GITHUB_WEBHOOK_SECRET
  - OPENROUTER_API_KEY
  - SLACK_BOT_TOKEN
  - SLACK_SIGNING_SECRET
```

### 3b. platform (backend — proposed)

```yaml
# .neura/agent.yaml — platform (backend API)
repo:
  owner: abhirupghosh
  name: platform
  classification: backend
  stack: unknown  # TODO: verify (Rails? Python? Go?)

services:
  - name: neura-api
    type: backend
    port: "${PORT:-3000}"    # TODO: verify actual port
    start: "TODO"
    health: "TODO"
    logs: ".neura/logs/api.log"

commands:
  setup: "TODO"
  test: "TODO"
  lint: "TODO"
  dev: "TODO"
```

### 3c. neura-web (frontend — proposed)

```yaml
# .neura/agent.yaml — neura-web (customer-facing frontend)
repo:
  owner: abhirupghosh
  name: neura-web
  classification: frontend
  stack: node-nextjs  # inferred from labels

services:
  - name: neura-web
    type: frontend
    port: "${PORT:-3000}"    # TODO: verify
    start: "npm start"
    health: "http://127.0.0.1:${PORT:-3000}"
    logs: ".neura/logs/frontend.log"

commands:
  setup: "npm install"
  test: "scripts/neura/test_frontend.sh"
  lint: "npm run lint"
  dev: "npm run dev"
```

---

## 4. Scripts — Missing & Proposed

### 4a. Frontend Test Script (MISSING)

**Path:** `scripts/neura/test_frontend.sh`

```bash
#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "$0")/../../frontend"

echo "=== Installing frontend dependencies ==="
npm ci --prefer-offline 2>/dev/null || npm install

echo "=== Running lint ==="
npm run lint

echo "=== Running type check ==="
npx tsc --noEmit

echo "=== Running tests ==="
# NOTE: No test runner configured yet in frontend/package.json
# Uncomment when vitest or jest is added:
# npm test

echo "=== Frontend checks passed ==="
```

### 4b. Per-Worktree Log Router (MISSING)

**Path:** `scripts/neura/log_router.sh`

```bash
#!/usr/bin/env bash
# Routes service logs into per-worktree .neura/logs/ directories.
# Usage: source scripts/neura/log_router.sh
#
# Sets LOG_DIR to .neura/logs/ relative to git worktree root.
# PM2 ecosystem.config.js should reference $LOG_DIR for out_file/error_file.

WORKTREE_ROOT="$(git rev-parse --show-toplevel 2>/dev/null || pwd)"
export LOG_DIR="${WORKTREE_ROOT}/.neura/logs"
mkdir -p "$LOG_DIR"

echo "Log directory: $LOG_DIR"
```

### 4c. CI/CD Workflow (MISSING)

**Path:** `.github/workflows/ci.yml`

```yaml
name: CI

on:
  push:
    branches: [main, develop]
  pull_request:
    branches: [main, develop]

jobs:
  lint:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - uses: astral-sh/setup-uv@v4
      - run: uv sync --extra dev
      - run: uv run ruff check src tests
      - run: uv run ruff format --check src tests

  test:
    runs-on: ubuntu-latest
    env:
      GITHUB_WEBHOOK_SECRET: ci-test-secret
    steps:
      - uses: actions/checkout@v4
      - uses: astral-sh/setup-uv@v4
      - run: uv sync --extra dev
      - run: uv run pytest --tb=short
```

---

## 5. Logging Reality Check

| Service | Current Output | Log File (PM2) | Structured? | Rotation? |
|---------|---------------|-----------------|-------------|-----------|
| neura-api | JSON → stderr (structlog) | `logs/neura-api-error.log` (70 KB active) | Yes (JSON) | No |
| neura-frontend | stdout | `logs/neura-frontend-out.log` | No (plain text) | No |
| neura-worker | JSON → stderr (structlog) | `logs/neura-worker-error.log` (0 bytes) | Yes (JSON) | No |

### Current log config chain

```
Python (structlog) → JSON → sys.stderr → PM2 captures → logs/*.log
Next.js → stdout/stderr → PM2 captures → logs/*.log
```

### Proposed per-worktree routing

Currently logs go to `<project_root>/logs/`. For multi-worktree operation:

```
<worktree_root>/.neura/logs/
  ├── api.log          # neura-api stderr (JSON)
  ├── frontend.log     # neura-frontend stdout
  └── worker.log       # neura-worker stderr
```

**Implementation:** Modify `ecosystem.config.js` to read `LOG_DIR` env var:

```javascript
// In ecosystem.config.js, replace:
out_file: "./logs/neura-api-out.log",
// With:
out_file: (process.env.LOG_DIR || "./logs") + "/neura-api-out.log",
```

---

## 6. Current Neura Integration Audit

### 6a. Notion Integration

| Aspect | Status |
|--------|--------|
| Read support | **NOT IMPLEMENTED** — zero code references |
| Write support | **NOT IMPLEMENTED** |
| MCP server config | **MISSING** — no `mcp_servers/notion.yaml` |
| SDK dependency | **MISSING** — no `notion-client` in pyproject.toml |
| Env vars | **MISSING** — no `NOTION_API_KEY` / `NOTION_DATABASE_ID` |

**Gap:** Notion is completely absent. Building the "Notion run journal" requires:
1. Add `notion-client` (or use Notion MCP) to dependencies
2. Create `mcp_servers/notion.yaml` or a native `src/neura/notion/` client
3. Add env vars: `NOTION_API_KEY`, `NOTION_RUN_JOURNAL_DB_ID`
4. Implement write operations: create page, update properties, append blocks

### 6b. Linear Integration

| Capability | Implemented | Wired in Flows | Files |
|-----------|-------------|----------------|-------|
| Receive webhooks | **YES** | **YES** | `server/adapters/linear.py`, `server/app.py` |
| HMAC verification | **YES** | **YES** | `server/middleware.py` |
| Parse events (5 types) | **YES** | **YES** | `server/adapters/linear.py` |
| List/get issues (MCP) | **YES** | **NO** — tool exists, never called | `mcp_servers/linear.yaml` |
| Create/update issues (MCP) | **YES** — `save_issue` tool | **NO** — never called from Python | `mcp_servers/linear.yaml` |
| Create projects | **NO** | **NO** | Not in `always_loaded_tools` |
| Create milestones | **NO** | **NO** | Not configured |
| Assign to team | **NO** | **NO** | `LINEAR_TEAM_ID` defined but unused |
| Trigger coding task from issue | **YES** | **YES** | `flows/coding_task.py:43-49` |

**Gap:** Linear issue/project creation is not wired. The MCP tool `save_issue` exists but no flow calls it. Need to:
1. Add `list_projects`, `save_project`, `list_milestones`, `save_milestone` to `always_loaded_tools` in `linear.yaml`
2. Create a `ProjectConstructFlow` that calls these tools
3. Wire `LINEAR_TEAM_ID` into issue creation payloads

### 6c. Git Operations

| Capability | Status | File | Method |
|-----------|--------|------|--------|
| Bare clone repos | **YES** | `git/repo.py` | `RepoManager.ensure_repo_clone()` |
| Fetch latest | **YES** | `git/repo.py` | `RepoManager.fetch_repo_latest()` |
| Create worktrees | **YES** | `git/worktree.py` | `WorktreeManager.create_worktree()` |
| Multi-repo worktrees | **YES** | `git/worktree.py` | `WorktreeManager.create_for_repo()` |
| Create branches | **YES** | `git/worktree.py` | Auto via `git worktree add -b` |
| Generate branch names | **YES** | `git/worktree.py` | `neura/<task-id>-<uuid>` pattern |
| Git commit | **PARTIAL** | `agents/editor.yaml` | Agent tool, not native Python |
| **Git push** | **NO** | — | **CRITICAL GAP** — not implemented |
| Create PRs | **YES** | `github/client.py` | `GitHubClient.create_pull_request()` |
| Cleanup worktrees | **YES** | `git/worktree.py` | `WorktreeManager.remove_worktree()` |
| Simultaneous multi-repo | **NO** | — | Sequential only |

**Critical gap:** `git push` is never executed. PR creation calls `create_pull_request()` but the branch is never pushed to the remote first. This means PRs would fail with "head branch not found."

### 6d. S3 Integration

| Aspect | Status |
|--------|--------|
| SDK dependency (boto3) | **NOT PRESENT** |
| Env vars (AWS_*) | **NOT PRESENT** |
| Upload/download code | **NOT PRESENT** |
| Bucket configuration | **NOT PRESENT** |

**Gap:** S3 is completely absent. If artifact storage is needed:
1. Add `boto3` to dependencies
2. Add env vars: `AWS_ACCESS_KEY_ID`, `AWS_SECRET_ACCESS_KEY`, `S3_ARTIFACTS_BUCKET`
3. Create `src/neura/storage/s3.py` client

### 6e. Slack Trigger Handling

| Capability | Status | File |
|-----------|--------|------|
| `app_mention` event | **YES** | `server/adapters/slack.py`, `flows/slack_mention.py` |
| Thread replies | **YES** | `flows/slack_thread_reply.py` (NEW, in progress) |
| Coding-intent detection | **YES** | `flows/coding_task.py` (keywords: implement, build, fix, code, write, add) |
| Slash commands (`/create-issues`) | **NO** | Not registered in manifest |
| Socket Mode | **YES** | `server/slack.py` (when `SLACK_APP_TOKEN` set) |
| Streaming responses | **YES** | `SlackMessageRenderer` with real-time updates |

**Gap:** No `/create-issues` or `/neura` slash command exists. To implement project construct via Slack:
1. Register slash command in `slack_app_manifest.yaml`
2. Add command handler in `server/slack.py`
3. Wire to new `ProjectConstructFlow`

---

## 7. Cross-Repo Platform Changes Needed

### Priority 1 — Critical Path (Blocking)

| # | Change | Files to Modify/Create | Effort |
|---|--------|----------------------|--------|
| 1 | **Implement `git push`** | `src/neura/git/repo.py` — add `async def push_branch(owner, name, branch)` | Small |
| 2 | **Wire Linear issue creation** | New: `src/neura/flows/project_construct.py` — call `save_issue` MCP tool | Medium |
| 3 | **Add Linear project tools** | `mcp_servers/linear.yaml` — add `save_project`, `list_projects`, `save_milestone`, `list_milestones` to `always_loaded_tools` | Small |
| 4 | **Notion MCP or native client** | New: `mcp_servers/notion.yaml` OR `src/neura/notion/client.py` | Medium |
| 5 | **Notion run journal write** | New: `src/neura/notion/journal.py` — create run pages, append status blocks | Medium |
| 6 | **Slash command registration** | `slack_app_manifest.yaml` — add `/neura-project` command | Small |
| 7 | **Slash command handler** | `src/neura/server/slack.py` — handle `/neura-project` | Small |

### Priority 2 — Workflow Completeness

| # | Change | Files to Modify/Create | Effort |
|---|--------|----------------------|--------|
| 8 | **ProjectConstructFlow** | New: `src/neura/flows/project_construct.py` — orchestrate: parse request → create Linear project/issues → clone repos → create branches → create worktrees → log to Notion | Large |
| 9 | **Multi-repo simultaneous worktrees** | `src/neura/git/worktree.py` — add `create_multi_repo_worktrees(repos, branch)` using `asyncio.gather` | Medium |
| 10 | **Port allocator for worktrees** | New: `src/neura/server/port_allocator.py` — allocate unique port ranges per worktree | Medium |
| 11 | **Per-worktree PM2 configs** | Generate dynamic `ecosystem.config.js` per worktree with allocated ports | Medium |

### Priority 3 — Operational Readiness

| # | Change | Files to Modify/Create | Effort |
|---|--------|----------------------|--------|
| 12 | **CI/CD pipeline** | New: `.github/workflows/ci.yml` | Small |
| 13 | **Frontend test script** | New: `scripts/neura/test_frontend.sh` | Small |
| 14 | **Per-worktree log routing** | Modify `ecosystem.config.js` to use `LOG_DIR` env var | Small |
| 15 | **`.neura/agent.yaml` for each repo** | Create manifests (see Section 3) | Small |
| 16 | **Dockerfile** | New: `Dockerfile` (multi-stage: Python + Node) | Medium |

### Priority 4 — Per-Repo Changes

For `platform` and `neura-web` (once cloned and inspected):

| # | Change | Target Repo |
|---|--------|-------------|
| 17 | Create `docs/neura.md` with setup/test/deploy/logs docs | Both |
| 18 | Create `.neura/agent.yaml` manifest | Both |
| 19 | Create `scripts/neura/test_frontend.sh` | `neura-web` |
| 20 | Ensure configurable port (`PORT=` env var) | Both |
| 21 | Add log file routing (not just stdout) | Both |

---

## 8. Port Allocation Strategy

### Current Port Map

| Service | Port | Configurable? |
|---------|------|--------------|
| neura-frontend (Next.js) | 7891 | Yes (`PORT` env in ecosystem.config.js) |
| neura-api (FastAPI) | 7892 | Partially (hardcoded in ecosystem.config.js args) |
| Redis | 6379 | Yes (`REDIS_URL`) |
| MySQL | 3306 | Yes (`MYSQL_PORT`) |

### Proposed Worktree Port Ranges

```
Base worktree (main):   7891-7899
Worktree #1:            7901-7909
Worktree #2:            7911-7919
Worktree #3:            7921-7929
...
Worktree #N:            7891 + (N * 10) + [1-9]
```

Within each range:
- `+1` = frontend
- `+2` = API backend
- `+3` = worker health (if needed)

**Implementation:** `src/neura/server/port_allocator.py`

```python
from __future__ import annotations

BASE_PORT = 7900
RANGE_SIZE = 10

def allocate_ports(worktree_index: int) -> dict[str, int]:
    """Allocate a port range for a worktree."""
    base = BASE_PORT + (worktree_index * RANGE_SIZE)
    return {
        "frontend": base + 1,
        "api": base + 2,
        "worker_health": base + 3,
    }
```

---

## 9. Missing Secrets / Env Vars

### Currently Missing for Workflow

| Variable | Purpose | Required For |
|----------|---------|-------------|
| `NOTION_API_KEY` | Notion API authentication | Run journal writes |
| `NOTION_RUN_JOURNAL_DB_ID` | Target Notion database for run journals | Run journal writes |
| `AWS_ACCESS_KEY_ID` | S3 authentication | Artifact storage (if needed) |
| `AWS_SECRET_ACCESS_KEY` | S3 authentication | Artifact storage (if needed) |
| `S3_ARTIFACTS_BUCKET` | S3 bucket name | Artifact storage (if needed) |

### Currently Defined but Unused

| Variable | Defined In | Used? |
|----------|-----------|-------|
| `LINEAR_TEAM_ID` | `config.py:45` | **Never referenced** in any flow or MCP call |
| `FIGMA_ACCESS_TOKEN` | `.env.example` | **No Figma integration code** |
| `CODEX_API_KEY` | `.env.example` | **Bridge is placeholder** (`scripts/codex_bridge.js`) |
| `OPENAI_API_KEY` | `.env.example` | **Not used** (OpenRouter is the active provider) |
| `GITHUB_APP_ID` / `GITHUB_APP_PRIVATE_KEY` | `.env.example` | **Not used** (plain `GITHUB_TOKEN` used instead) |

---

## 10. Open Questions

1. **What is the stack for `platform` (backend)?** — Need to clone and inspect. Is it Rails, Django, FastAPI, Express?
2. **What is the stack for `neura-web`?** — Likely Next.js based on labels, but needs verification.
3. **Notion workspace setup** — Is there an existing Notion workspace with a "Run Journal" database? What schema should pages follow?
4. **S3 requirement** — Is artifact storage actually needed for the Project Construct workflow, or is git sufficient?
5. **Linear project template** — Should Project Construct create a Linear Project with a fixed template (milestones, default labels)?
6. **Multi-repo coordination** — Should a single Project Construct create branches across all 3 repos simultaneously, or is per-repo sufficient?
7. **Auth for git push** — The `GITHUB_TOKEN` is used for API calls. Is it also configured as a git credential for push operations, or does the bare clone use SSH?
8. **Slash command OAuth scope** — Adding `/neura-project` requires the `commands` scope in the Slack app. Is the app already configured for this?
9. **Worker queue** — Should `ProjectConstructFlow` run synchronously or be enqueued via arq (Redis worker)?
10. **Notion MCP vs native** — Anthropic provides an official Notion MCP server (`@anthropic-ai/mcp-notion`). Use MCP or build a native httpx client?

---

## 11. Proposed Implementation Order

```
Phase 1: Foundation (Week 1)
├── 1.1  git push implementation                    → git/repo.py
├── 1.2  .neura/agent.yaml for neura       → .neura/agent.yaml
├── 1.3  CI/CD pipeline                             → .github/workflows/ci.yml
└── 1.4  Frontend test script                       → scripts/neura/test_frontend.sh

Phase 2: Linear Wiring (Week 1-2)
├── 2.1  Expand Linear MCP tools                    → mcp_servers/linear.yaml
├── 2.2  Wire save_issue in coding flow             → flows/coding_task.py
└── 2.3  Use LINEAR_TEAM_ID                         → flows/, config usage

Phase 3: Notion Integration (Week 2)
├── 3.1  Add Notion MCP or native client            → mcp_servers/notion.yaml OR src/neura/notion/
├── 3.2  Implement run journal writer               → src/neura/notion/journal.py
├── 3.3  Add NOTION_* env vars                      → config.py, .env.example
└── 3.4  Hook journal into flow lifecycle           → flows/base.py or middleware

Phase 4: Project Construct (Week 2-3)
├── 4.1  Slash command registration                 → slack_app_manifest.yaml
├── 4.2  Slash command handler                      → server/slack.py
├── 4.3  ProjectConstructFlow                       → flows/project_construct.py
├── 4.4  Multi-repo worktree creation               → git/worktree.py
└── 4.5  Port allocator                             → server/port_allocator.py

Phase 5: Per-Repo Onboarding (Week 3)
├── 5.1  Clone & inspect platform                   → docs, scripts, manifest
├── 5.2  Clone & inspect neura-web               → docs, scripts, manifest
├── 5.3  Create .neura/agent.yaml for each          → per-repo
└── 5.4  Per-worktree log routing                   → ecosystem.config.js
```

---

## Appendix A: Key File Paths Reference

```
src/neura/
├── config.py                          # Pydantic Settings — all env vars defined here
├── main.py                            # FastAPI app factory + middleware stack
├── bootstrap.py                       # AppContext initialization
├── logging_config.py                  # structlog → JSON → stderr
├── git/
│   ├── repo.py                        # RepoManager: clone, fetch (MISSING: push)
│   └── worktree.py                    # WorktreeManager: create, remove, list
├── github/
│   └── client.py                      # GitHubClient: create_pull_request, comments
├── server/
│   ├── app.py                         # Webhook routes: /webhook/github, /webhook/linear
│   ├── slack.py                       # Slack Bolt app, Socket Mode, event handlers
│   ├── middleware.py                   # HMAC, rate limit, IP allowlist
│   ├── api.py                         # REST API endpoints
│   └── adapters/
│       ├── github.py                  # GitHub webhook → NormalizedEvent
│       ├── linear.py                  # Linear webhook → NormalizedEvent
│       └── slack.py                   # Slack event → NormalizedEvent
├── flows/
│   ├── __init__.py                    # Flow registry (7 flows)
│   ├── coding_task.py                 # CodingTaskFlow: clone → worktree → agent → PR
│   ├── slack_mention.py               # SlackMentionFlow: @Neura → streaming response
│   ├── slack_thread_reply.py          # SlackThreadReplyFlow: thread follow-ups (NEW)
│   ├── review_response.py            # ReviewResponseFlow: PR review iterations
│   └── merge_cleanup.py              # MergeCleanupFlow: auto-merge after CI
├── mcp/                               # MCP server loading & transport
├── tools/                             # Tool registry & executor
├── agents/                            # Agent lifecycle management
├── slack/                             # Slack client, Block Kit, markdown converter
├── memory/                            # Chat/repo/user memory stores
├── db/                                # SQLAlchemy models, Alembic migrations
├── queue/                             # arq task queue
├── events/
│   └── normalized.py                  # NormalizedEvent dataclass
└── repos/                             # Repository management

agents/                                # Agent YAML definitions (6 agents)
mcp_servers/                           # MCP server configs (4 servers)
repos/                                 # Repo config YAMLs (3 repos)
scripts/
├── setup.sh                           # Initial project setup
├── health_check.sh                    # Service health verification
└── codex_bridge.js                    # Codex SDK bridge (placeholder)
frontend/                              # Next.js 16 dashboard
logs/                                  # PM2 log output directory
ecosystem.config.js                    # PM2 process manager config
```

## Appendix B: Proposed `mcp_servers/notion.yaml`

```yaml
name: notion
description: "Notion workspace integration for run journals and documentation"
transport: stdio
command: "npx"
args:
  - "-y"
  - "@anthropic-ai/mcp-notion"
env:
  NOTION_API_KEY: "${NOTION_API_KEY}"
categories:
  - documentation
  - project-management
always_loaded_tools:
  - search_pages
  - create_page
  - update_page
  - append_block_children
```

## Appendix C: Proposed `git push` Implementation

```python
# In src/neura/git/repo.py — add to RepoManager class

async def push_branch(self, owner: str, name: str, branch: str) -> None:
    """Push a branch to origin."""
    bare_path = self._bare_path(owner, name)
    if not bare_path.exists():
        raise FileNotFoundError(f"No bare clone for {owner}/{name}")

    cmd = ["git", "push", "origin", f"{branch}:{branch}"]
    proc = await asyncio.create_subprocess_exec(
        *cmd,
        cwd=str(bare_path),
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    _, stderr = await proc.communicate()
    if proc.returncode != 0:
        raise RuntimeError(f"git push failed: {stderr.decode()}")
```

> **Note:** Pushing from a bare clone requires that the worktree commits are visible in the bare repo's refs. An alternative is to push directly from the worktree directory using `git push origin HEAD:<branch>`.
