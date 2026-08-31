---
doc_id: architecture.tasks-linear-sync-stacked-prs
title: Tasks + Linear Sync — Stacked-PR Implementation Plan
section: architecture
type: spec
doc_kind: architecture_detail
status: current
sync_mode: manual
owners:
  - team: platform
created_at: '2026-05-23'
last_updated: '2026-05-23'
last_reviewed_at: '2026-05-23'
review_due_at: '2026-08-23'
review_cadence: 90d
human_summary: Five-PR stacked implementation plan for the Tasks feature with Linear bidirectional sync, parallel subagent dispatch via TeamCreate, and gated promotion between PRs.
machine_summary: Architecture spec for tasks-linear-sync stack PRs 1-5 (foundation, CRUD, UI, Linear bidi, rollout). Bundles design fixes into PR 1, hybrid mock/sandbox Linear E2E, Playwright login on localhost:7891. Loaded onto new-staging during PR #81 merge.
source_of_truth: markdown_frontmatter
generated_from: null
audiences: [engineer, agent]
systems: [tasks, linear-integration]
related_docs:
  implements: []
  depends_on: []
  governed_by: []
  verified_by: []
  supersedes: []
  superseded_by: []
  related_to: []
disclosure_group: overview
source_paths:
  md: docs/architecture/tasks-linear-sync-stacked-prs.md
  html: docs/architecture/tasks-linear-sync-stacked-prs.html
metadata_quality:
  state: needs_human_review
  inferred_from: ['file body']
  review_required_fields: [owners.name, related_docs]
changelog:
  - date: '2026-05-23'
    author: docs-overhaul-merge
    change_type: created
    summary: Added frontmatter during PR #81 merge into new-staging (file migrated from docs/designs/ to docs/architecture/).
    content_changed: false
    reviewers: []
    related_pr: null
order: 100
summary: Five-PR stacked plan for Tasks + Linear bidirectional sync.
---

# Tasks + Linear Sync — Stacked-PR Implementation Plan

**Status:** Ready to execute
**Companion plan (design rationale):** `/home/abhirup/.claude/plans/suggest-the-entire-pla-lexical-allen.md`
**Owner-agent:** main loop dispatches via `TeamCreate` per PR
**Default subagent model:** Opus (all sub-tasks)

## TL;DR

Five stacked PRs, each based on the previous. Each PR ships with its own tests, runs `/review` in a loop until clean, and is verified end-to-end (including Playwright login → UI exercise on `localhost:7891`) before the next PR starts. Within a PR, work parallelizes across specialist agents in isolated git worktrees via `TeamCreate`.

---

## Prerequisites

Both decisions below are **locked**.

1. **Design-fixes work is bundled into PR 1.** The chat-layout fix (`frontend/src/app/(dashboard)/projects/[projectId]/layout.tsx`) and members-page color-token fix (`frontend/src/app/(dashboard)/projects/[projectId]/members/page.tsx`) ride along with PR 1. The orchestrator must **not** commit: `.env` (gitignored), `.env.prod-backup*`, the `.claude/settings.json` Stop-hook removal, or any leftover `_debug-*.mjs` / `_snap-*.mjs` files in `frontend/` — clean those up before staging PR 1.
2. **Linear E2E is hybrid (mock in CI, sandbox in local).** PR 4's CI uses `respx` to intercept `api.linear.app/graphql` and the inbound webhook. PR 4's local Playwright run hits a real Linear sandbox workspace via dev OAuth.
   - **Required before PR 4 starts (orchestrator must pause if missing):**
     - `LINEAR_SANDBOX_WORKSPACE_ID` — throwaway workspace
     - `LINEAR_OAUTH_CLIENT_ID` / `LINEAR_OAUTH_CLIENT_SECRET` — dev OAuth app (env already has slots for these)
     - A test Linear team + project within the sandbox, bound to the local test project `cce9bb92-0ee1-4663-a599-5c5ab7f93cca` via `POST /projects/{id}/integrations` during PR 4's E2E setup
   - If any of the three is missing when PR 4 reaches E2E, the orchestrator pauses with a NEEDS_CONTEXT report listing what's missing — it does **not** silently degrade to mock-only.

There is no longer a PR 0.

---

## Stack overview

```
main
 ├── feat/tasks-a-foundation        ← PR 1 (DB + repo + models + ctx)
 │    └── feat/tasks-b-crud          ← PR 2 (routes + retire legacy)
 │         └── feat/tasks-c-ui        ← PR 3 (frontend create/edit/delete)
 │              └── feat/tasks-d-sync   ← PR 4 (Linear bidi + sync badge)
 │                   └── feat/tasks-e-rollout ← PR 5 (backfill + flag + polish)
```

Stack rule: each PR's GitHub `--base` flag points to its parent branch, not `main`. When parent merges, GitHub auto-retargets the child.

---

## Tracking table

| # | Branch | Base | Subagents (Opus) | Status |
|---|--------|------|------------------|--------|
| 1 | `feat/tasks-a-foundation` | `main` | database + backend + frontend + backend-testing | TODO |
| 2 | `feat/tasks-b-crud` | PR 1 | backend + backend-testing | TODO |
| 3 | `feat/tasks-c-ui` | PR 2 | frontend + frontend-testing | TODO |
| 4 | `feat/tasks-d-sync` | PR 3 | backend + frontend + e2e-testing | TODO |
| 5 | `feat/tasks-e-rollout` | PR 4 | backend + e2e-testing + infrastructure | TODO |

Note: PR 1 includes the `frontend` agent purely for the bundled design-fixes commit (chat layout + members colors). The task-feature scope for PR 1 is backend-only.

Update this table at the bottom of each PR's description before opening it.

---

## Per-PR loop protocol (executed for every PR 1–5)

The loop is fixed; only the **scope** changes per PR.

1. **Branch out.** Check out parent branch (`main` for PR 1; PR (n-1)'s branch otherwise). `git pull`. `git checkout -b <PR branch>`.
2. **Provision team.** Call `TeamCreate` with the agent list from the tracking table, each with `model: opus`, `isolation: worktree`. Hand each agent its scoped file list from the PR's "Scope" section below.
3. **Implement in parallel.** Each agent does its slice. Sequenced merge into the PR branch via `git pull` of each worktree's branch when the agent reports DONE.
4. **Local gates.** `uv run ruff check src tests && uv run ruff format src tests && uv run pytest`. Frontend: `cd frontend && bun run lint`. All green before moving on.
5. **Stack live.** Bring up the full stack against the local prod snapshot:
   - `docker compose up -d mysql redis`
   - `cd auth-server && DATABASE_URL=... bun run src/index.ts` (background)
   - `uv run uvicorn neura.main:app --host 127.0.0.1 --port 7892` (background)
   - `cd frontend && PORT=7891 bun run dev` (background)
   - Wait for all four `/health` endpoints to return 200 (`localhost:4000`, `:7892`, plus DB/Redis docker healthchecks).
6. **E2E via Playwright.** Use Playwright (already installed in `frontend/node_modules`) to:
   - Sign in at `http://localhost:7891/login` as `abhirup.ghosh@abhirupghosh.com` / `***REMOVED***`.
   - Drive the PR-specific UI flow described in that PR's "E2E" section.
   - Capture screenshots to `/tmp/tasks-e2e-<PR>-<step>.png` and `console.log`/`pageerror` listings to `/tmp/tasks-e2e-<PR>.log`.
   - Attach screenshot path + relevant log lines to the PR body.
7. **Commit & push.** Single conventional-commit-style commit per phase: `feat(tasks): <description>` (e.g. `feat(tasks): add migration 030 and TaskRepository project-scoped methods`).
8. **Open PR.** `gh pr create --base <parent-branch> --title "feat(tasks): <phase title>" --body <doc with sections: Summary, Scope, Test plan executed, E2E evidence, Tracking table excerpt>`.
9. **Run `/review`.** Spawn the review skill on the PR.
10. **Review loop.** If `/review` returns blocking findings, fix them (spawn the appropriate Opus subagent), push, re-run `/review`. Repeat until `/review` returns clean — i.e., score ≥ 4/5 and no must-fix findings.
11. **Greptile loop.** When CI completes, spawn the `greptile-monitor` agent to address Greptile's review until its score is also ≥ 4/5.
12. **Mark DONE.** Update the tracking table in this document on a follow-up commit to the PR.
13. **Bail-out conditions** (pause and escalate, don't loop indefinitely):
    - 3 consecutive `/review` cycles surface the same issue → human review needed.
    - Local stack fails to come up after 2 attempts → infra problem.
    - E2E test fails for a reason unrelated to the PR's diff → investigate, don't paper over.

---

## PR 1 — `feat/tasks-a-foundation`

**Goal:** Schema + repository + Pydantic models + context wiring **plus** bundled design-fixes (chat layout, members color tokens). **No behavior change visible to users for the task feature itself; the design fixes do change UI.**

**Subagents:**
- `database` — migration + repo extension
- `backend` — Pydantic model relocation + ctx wiring
- `frontend` — only the two bundled design-fix files (no task-feature UI yet)
- `backend-testing` — repo unit tests

**Scope (files):**

Task feature (backend only):
- New: `src/neura/db/migrations/versions/030_tasks_linear_sync.py`
- Modify: `src/neura/db/repositories/tasks.py` — add `list_by_project`, `update`, `delete`, `get_by_linear_issue_id`, `upsert_by_linear_issue_id`, `set_sync_state`, `delete_by_linear_issue_id`. Reuse `BaseRepository._execute` + `upsert_sql`.
- New: `src/neura/server/models/__init__.py`, `src/neura/server/models/tasks.py` (Pydantic models pulled from `api.py:41-71`, expanded with new sync fields).
- Modify: `src/neura/server/api.py` — re-export models for back-compat; do not remove yet.
- Modify: wherever `ctx.project_repo` is initialized — add `ctx.task_repo = TaskRepository(db)`. Update the `Context` dataclass / TypedDict typing.
- New tests: `tests/test_task_repository.py` covering the new methods, including the dialect-aware upsert path against MySQL.

Bundled design-fixes (already in working tree on `design-fixes`):
- `frontend/src/app/(dashboard)/projects/[projectId]/layout.tsx` — chat sub-route gets `flex h-full min-h-0 flex-col` + `shrink-0` nav + flex-fill child wrapper.
- `frontend/src/app/(dashboard)/projects/[projectId]/members/page.tsx` — replace hardcoded `text-slate-*`, `bg-white`, `bg-slate-*`, `border-slate-*`, `bg-[#0f4c81]`, `text-red-600` with theme tokens (`text-foreground`, `bg-card`, `border-border`, `bg-primary`, `text-destructive`, etc.).
- **Commit these as their own separate commit within PR 1** (`fix(design): chat layout + members color tokens`) so they're trivially revertable if needed. The task-feature commits are independent.

**E2E:**

Backend smoke (no task-feature UI yet):
- `uv run alembic upgrade head` succeeds against the local MySQL snapshot.
- `mysql ... -e "SHOW INDEX FROM tasks"` shows `uq_tasks_linear_issue_id`, `ix_tasks_project_status`, `ix_tasks_sync_status`.
- `mysql ... -e "DESCRIBE tasks"` shows all new columns.
- `uv run pytest tests/test_task_repository.py` green.

Frontend smoke for the bundled design fixes (Playwright):
- Login as `abhirup.ghosh@abhirupghosh.com`.
- Visit `/projects/cce9bb92-0ee1-4663-a599-5c5ab7f93cca/chat` → composer y-position ≥ 750 in a 900px viewport (was 412 before).
- Visit `/projects/cce9bb92-0ee1-4663-a599-5c5ab7f93cca/members` → no `bg-white` panels visible (assert computed `background-color` on `.bg-card`-equivalent panels matches theme token, not `#ffffff`).
- Attach before/after screenshots to PR body.

**Done when:** local + CI green, `/review` clean, Greptile ≥ 4/5, table updated.

---

## PR 2 — `feat/tasks-b-crud`

**Goal:** Backend project-scoped CRUD over the new repo. **Frontend still can't create**, but `curl` against the API works end-to-end.

**Subagents:** `backend` (routes), `backend-testing` (route tests).

**Scope:**
- Modify: `src/neura/server/api_projects.py` — add `POST /projects/{id}/tasks`, `PATCH /projects/{id}/tasks/{task_id}`, `DELETE /projects/{id}/tasks/{task_id}`. Switch existing `GET` from raw SQL to `task_repo.list_by_project`. Add `?include_canceled=true` query param (will be exercised in PR 4/5; field-tolerant for now).
- All write endpoints use `require_project_role_for_request(..., "editor"|"owner", not_found_on_denied=True)`.
- Modify: `src/neura/server/api.py` — remove `POST /api/tasks` and `GET /api/tasks` (in-memory placeholder); drop `_tasks` dict; keep the model re-exports.
- Modify: `frontend/src/lib/api.ts` — delete legacy `listTasks` / `createTask` (the global endpoints they target are gone); existing callers of these functions, if any, get a compile error — fix or delete the callers.
- New tests: `tests/test_api_projects_tasks.py` — CRUD happy paths, role gating (viewer→404 on POST, owner-only DELETE), pagination, cross-project 404, reject body `project_id`.

**E2E:**
- Playwright login → no UI exercise (no frontend yet) → assert legacy `/tasks` page still renders without errors (button still disabled, since the global endpoint is gone).
- `curl` script in test plan: create → list → patch status → delete; assert each response.

**Done when:** local + CI green, `/review` clean, Greptile ≥ 4/5.

---

## PR 3 — `feat/tasks-c-ui`

**Goal:** Users can create / edit / delete tasks via the UI on `/projects/:id/tasks`. **No Linear sync yet** — every task has `sync_status='local'`.

**Subagents:** `frontend` (dialog + page wiring + api client), `frontend-testing` (browser test).

**Scope:**
- Modify: `frontend/src/lib/api.ts` — add `createProjectTask`, `updateProjectTask`, `deleteProjectTask`. Extend `TaskResponse` TS type with the new sync fields (kept dormant — won't render until PR 4).
- New: `frontend/src/components/tasks/create-task-dialog.tsx` — mirrors `frontend/src/components/linear/create-issue-dialog.tsx`. Fields: title (req, autofocus), description, assignee_email, priority Select (0=None…4=Low), labels (comma-split).
- Modify: `frontend/src/app/(dashboard)/projects/[projectId]/tasks/page.tsx` — add "+ New task" button to header bar **and** empty-state CTA. Card click → edit dialog. Card menu → delete (with confirm). `mutate('project-tasks-' + projectId)` on success.
- Modify: `frontend/src/app/(dashboard)/tasks/page.tsx` — keep "New Task" disabled; add tooltip "Open a project to create tasks".
- New: `tests/test_browser_project_tasks.py` — browser test: login → open project → "New Task" → submit → assert card in pending → edit → assert update → delete → assert gone.

**E2E (Playwright, exercised live by the loop):**
- Login as `abhirup.ghosh@abhirupghosh.com`.
- Navigate to a project's tasks page (e.g. `cce9bb92-...`).
- Click "+ New task" → fill title "loop verify" → submit.
- Assert card appears in "Pending" within 2s.
- Edit the card → change status to "In Progress" → assert it moves columns.
- Delete the card → assert it disappears and the API returned 204.
- Attach screenshots at each step.

**Done when:** local + CI green, `/review` clean, Greptile ≥ 4/5, the Playwright E2E above runs green against the live local stack.

---

## PR 4 — `feat/tasks-d-sync`

**Goal:** Bidirectional Linear sync. Tasks on a project with a `LinearIntegrationConfig` push to Linear via arq; Linear webhooks (and on-demand resync) mirror back into `tasks`. Sync-status badge appears on each card.

**Subagents:** `backend` (sync module + webhook extension + arq job), `frontend` (sync badge component + SWR poll-while-syncing), `e2e-testing` (cross-layer integration test).

**Scope:**
- New: `src/neura/linear/task_sync.py` — `push_task_to_linear`, `pull_linear_issue_to_task`, `_neura_status_from_linear_workflow_type` (per status table in the design doc).
- Modify: `src/neura/linear/webhook_processor.py` — after the existing `linear_issues` cache write, look up project via `ProjectRepository.get_by_linear_binding(team_id, linear_project_id)` and call `pull_linear_issue_to_task` (or `delete_by_linear_issue_id` for `Issue.remove`). Gate on `settings.TASK_LINEAR_SYNC_ENABLED`.
- Modify: `src/neura/db/repositories/project_repo.py` — add `get_by_linear_binding`.
- New / modify: `src/neura/queue/jobs.py` — add `sync_task_to_linear(ctx, *, task_id, user_id)`. Register in `WorkerSettings.functions` (`src/neura/queue/worker.py`).
- Modify: `src/neura/server/api_projects.py` — POST/PATCH routes enqueue `sync_task_to_linear` when the project has Linear integration.
- Modify: `src/neura/config.py` — add `TASK_LINEAR_SYNC_ENABLED: bool = False` and `LINEAR_PUSH_TIMEOUT_S: float = 8.0`.
- New: `frontend/src/components/tasks/sync-status-badge.tsx` — renders `syncing` / `synced` / `sync_error` / `local` states (per design doc D4).
- Modify: `frontend/src/app/(dashboard)/projects/[projectId]/tasks/page.tsx` — render the badge on each card; set SWR `refreshInterval: 2000` while any visible task has `sync_status === 'syncing'`.
- New tests: `tests/test_linear_task_sync.py` (respx mocks for `issueCreate` / `issueUpdate` / `issueArchive` GraphQL, token priority, webhook→task upsert, status mapping table, rate-limit re-enqueue).
- New tests: `tests/test_e2e_task_linear_sync.py` — full vertical: POST task → assert outbound GraphQL → replay corresponding webhook → assert task row mirrors final state with `sync_status='synced'`; idempotency check.

**E2E (hybrid — mock in CI, sandbox in local Playwright):**

CI (deterministic): `tests/test_e2e_task_linear_sync.py` uses `respx` to intercept all `api.linear.app/graphql` traffic and to construct HMAC-signed webhook bodies. No external dependencies. Runs on every push.

Local Playwright run (real integration):
- **Precondition check** — orchestrator must verify before starting:
  - `LINEAR_SANDBOX_WORKSPACE_ID`, `LINEAR_OAUTH_CLIENT_ID`, `LINEAR_OAUTH_CLIENT_SECRET` present in `.env`.
  - A test team + project exist in the sandbox workspace.
  - The local project `cce9bb92-...` has been bound via `POST /projects/{id}/integrations` with the sandbox team+project IDs.
  - If any missing → PAUSE loop, NEEDS_CONTEXT report, do not silently degrade.
- Set `TASK_LINEAR_SYNC_ENABLED=true` for the run.
- Login → "+ New task" → submit → assert badge transitions `syncing` → `synced` → click the Linear identifier link → assert it opens the real sandbox Linear issue.
- From the Linear sandbox UI (or a scripted GraphQL call against the real `api.linear.app`), update the issue's title → wait for Linear's webhook → re-fetch the Neura kanban → assert title updated and `sync_status='synced'`.
- Attach proof: screenshots of both sides, captured outbound GraphQL payload, inbound webhook delivery log.

**Done when:** local + CI green, `/review` clean, Greptile ≥ 4/5, both directions verified via the Playwright run.

---

## PR 5 — `feat/tasks-e-rollout`

**Goal:** Production-ready polish: archive-on-delete, backfill endpoint, hide-canceled toggle wired through, flag flipped after smoke.

**Subagents:** `backend` (archive job + backfill route), `e2e-testing` (rollout smoke), `infrastructure` (config + deploy notes).

**Scope:**
- Add: `archive_linear_issue` arq job in `src/neura/queue/jobs.py`; called by `DELETE` route before deleting the row.
- Add: `POST /projects/{id}/tasks/sync` (editor+) in `api_projects.py` — runs `LinearSyncService.sync_project()` then iterates `linear_issues` for the project and upserts each.
- Modify: `frontend/src/app/(dashboard)/projects/[projectId]/tasks/page.tsx` — add "Show canceled" toggle wired to `?include_canceled=true`; render canceled tasks in Completed column with strikethrough + "Canceled" badge.
- Add: `TASK_LINEAR_SYNC_ENABLED=true` flip in deploy notes.
- Add: ops runbook entry under `docs/runbooks/tasks-linear-sync.md` covering token rotation, sync errors, manual reconciliation.
- Tests: rollout smoke + edge cases (label not in Linear, assignee unmatched, race between webhook and local syncing).

**E2E:**
- Full smoke: login → create task → delete task → assert Linear issue archived (respx capture of `issueArchive`).
- Toggle "Show canceled" → assert previously-hidden canceled tasks appear.
- Hit `POST /projects/{id}/tasks/sync` → assert N tasks created from Linear cache.

**Done when:** local + CI green, `/review` clean, Greptile ≥ 4/5, runbook lands, tracking table all DONE.

---

## Team protocol notes

- All subagents launched via `TeamCreate` with `model: "opus"` and `isolation: "worktree"`. The worktree path is auto-cleaned if no changes were made; otherwise the agent reports its branch.
- The orchestrator (main agent) merges each worktree branch into the PR branch via `git pull <worktree-path> <agent-branch>`. Conflict resolution is the orchestrator's job — agents work on disjoint file sets per the Scope sections.
- Per-PR coordination: spawn agents in parallel for independent scopes; sequential only when one agent's output (e.g. migration columns) is needed by another (e.g. tests asserting those columns).
- `/review` is run by the main agent against the open PR via `gh pr view`; fix-ups are dispatched to the relevant Opus subagent (don't have the orchestrator fix in-line — keep specialization).

## Failure-mode catalog (orchestrator should pause + report, not invent)

| Symptom | Action |
|---------|--------|
| `alembic upgrade head` fails | Read the error, dump the failing column, fix the migration; don't `alembic downgrade base`. |
| Linear sandbox OAuth gated | Drop to respx mocks for PR 4 E2E, note in PR body. |
| Frontend dev server EADDRINUSE | Kill the prior `next-server` process (`ss -tnlp | grep :7891`), restart. |
| Playwright login redirects to /login | Check Better Auth `trustedOrigins` (already includes `localhost:7891`); ensure browser hits `localhost`, not `127.0.0.1`. |
| `/review` flags same issue 3 cycles | Pause loop, report to user. |
| arq worker isn't running locally | Document in PR body; either spin one up (`uv run python -m neura.queue.run_worker`) or mark the queued path "verified in CI only". |

---

## Verification at each step

The whole feature is **DONE** when:

- All five PRs (1–5) are open against their stacked bases, green in CI, `/review` clean, Greptile ≥ 4/5.
- The Playwright run for PR 4 demonstrates both push (Neura→Linear) and pull (webhook→Neura) directions against the local stack.
- This document's tracking table shows DONE for every row including PR 0.
- A GitHub Issue recording the feature exists on `abhirupghosh/neura` (the orchestrator opens it via the `ticket-manager` agent if not present).
