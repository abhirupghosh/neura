# Linear Direct API Integration Plan

## Context

Neura currently interacts with Linear only through MCP tools (inherited by agents) and webhook ingestion. The frontend has no Linear UI. We need a direct Linear GraphQL integration so users can:
- Bind a Linear project to a Neura project
- View issues as a kanban board (drag-and-drop) or sortable list
- Create/update issues, change statuses, assignees, labels from Neura
- Stay in sync via real-time webhooks updating a local cache

**Key decisions:**
- Per-user OAuth (not org-level API key)
- Admin setup wizard for OAuth app credentials (client_id/secret)
- Rename "Workspaces" to "Projects" in nav; project page has tabs: Overview, Board, Issues, Settings
- Issue detail opens as a right-side slide-over panel
- Webhook events update local DB cache; frontend reads from cache for speed

---

## Phase 0: Database Schema — `database` agent

**Depends on:** Nothing (foundation for everything else)

### Migration `006_linear_oauth_config.py`
Table `linear_oauth_config` — singleton row for admin-configured OAuth app:
- `id` VARCHAR(36) PK, `client_id`, `client_secret` (encrypted), `webhook_secret`, `redirect_uri`, `created_at`, `updated_at`

### Migration `007_user_linear_tokens.py`
Table `user_linear_tokens` — per-user OAuth tokens:
- `id` VARCHAR(36) PK, `user_id` FK→users UNIQUE, `linear_user_id`, `access_token` (encrypted), `refresh_token` (encrypted), `token_expires_at`, `scopes`, `created_at`, `updated_at`

### Migration `008_linear_cache_tables.py`
Three cache tables populated by webhooks + initial sync:

`linear_teams`: `id` PK, `name`, `key`, `updated_at`

`linear_workflow_states`: `id` PK, `team_id` INDEX, `name`, `type` (backlog/unstarted/started/completed/cancelled), `position`, `color`, `updated_at`

`linear_issues`: `id` PK, `identifier` (e.g. "ENG-42"), `title`, `description` TEXT, `state_id` FK, `assignee_id`, `assignee_name`, `priority` TINYINT, `project_id` INDEX, `team_id` INDEX, `labels_json` TEXT, `url`, `sort_order` FLOAT, `created_at`, `updated_at`, `synced_at`

### Migration `009_project_linear_team.py`
- `ALTER TABLE projects ADD COLUMN linear_team_id VARCHAR(100) DEFAULT ''`

### Repository classes (follow `BaseRepository` pattern from `src/neura/db/repositories/base.py`):
- `src/neura/db/repositories/linear_oauth_config_repo.py` — get, upsert
- `src/neura/db/repositories/user_linear_tokens_repo.py` — get_by_user, upsert, delete
- `src/neura/db/repositories/linear_issue_repo.py` — upsert, bulk_upsert, get, list_by_project, list_by_state, update_state
- `src/neura/db/repositories/linear_workflow_state_repo.py` — bulk_upsert, list_by_team
- `src/neura/db/repositories/linear_team_repo.py` — upsert, list_all
- `src/neura/db/repositories/project_repo.py` — CRUD (the missing ProjectRepository)

---

## Phase 1A: Linear GraphQL Client — `backend` agent

**Depends on:** Phase 0
**Parallel with:** Phase 1B, Phase 1C

### Files to create:
- `src/neura/linear/client.py` — `LinearGraphQLClient` class
  - Constructor takes `access_token: str`
  - Uses `httpx.AsyncClient` for `POST https://api.linear.app/graphql`
  - Methods: `query(query_str, variables)`, `mutate(mutation_str, variables)`
  - Pagination helper: `paginate(query, variables)` yields pages
  - Rate limit handling: parse `X-RateLimit-*` headers, backoff when needed
- `src/neura/linear/queries.py` — GraphQL query/mutation string constants
  - `VIEWER_QUERY`, `TEAMS_QUERY`, `PROJECTS_QUERY`, `ISSUES_QUERY`, `ISSUE_DETAIL_QUERY`
  - `WORKFLOW_STATES_QUERY`, `LABELS_QUERY`, `USERS_QUERY`
  - `ISSUE_CREATE_MUTATION`, `ISSUE_UPDATE_MUTATION`
- `src/neura/linear/models.py` — Pydantic response models
  - `LinearIssue`, `LinearWorkflowState`, `LinearTeam`, `LinearProject`, `LinearUser`, `LinearLabel`
- `src/neura/linear/errors.py` — `LinearAPIError`, `LinearRateLimitError`, `LinearAuthError`

### Reuse:
- Follow httpx patterns from `src/neura/github/client.py`
- Error hierarchy pattern from `src/neura/errors.py`

---

## Phase 1B: Frontend Scaffolding — `frontend` agent

**Depends on:** Nothing
**Parallel with:** Phase 1A, Phase 0

### Changes:
1. **Rename Workspaces → Projects** in `frontend/src/components/sidebar.tsx`
   - Change nav item href to `/projects`, label to "Projects", icon to `FolderKanban`
2. **Create route structure:**
   - `frontend/src/app/(dashboard)/projects/page.tsx` — project list
   - `frontend/src/app/(dashboard)/projects/[projectId]/layout.tsx` — tabs: Overview, Board, Issues, Settings
   - `frontend/src/app/(dashboard)/projects/[projectId]/page.tsx` — redirect to board
   - `frontend/src/app/(dashboard)/projects/[projectId]/board/page.tsx` — kanban shell
   - `frontend/src/app/(dashboard)/projects/[projectId]/issues/page.tsx` — list shell
   - `frontend/src/app/(dashboard)/projects/[projectId]/settings/page.tsx` — settings shell
3. **Add Settings nav item** — gear icon, links to `/settings`
   - `frontend/src/app/(dashboard)/settings/page.tsx` — settings page shell
4. **Add types to `frontend/src/lib/types.ts`:**
   - `LinearIssue`, `LinearWorkflowState`, `LinearTeam`, `LinearBoardColumn`, `LinearBoardResponse`, `Project`
5. **Add API functions to `frontend/src/lib/api.ts`:**
   - `listProjects()`, `getProject()`, `updateProject()`
   - `getLinearBoard()`, `listLinearIssues()`, `getLinearIssue()`
   - `createLinearIssue()`, `updateLinearIssue()`, `moveLinearIssue()`
   - `getLinearTeams()`, `getLinearWorkflowStates()`
   - `getLinearOAuthStatus()`, `getLinearOAuthUrl()`, `disconnectLinear()`
   - `getLinearAdminConfig()`, `saveLinearAdminConfig()`
6. **Install drag-and-drop dependency:** `npm install @dnd-kit/core @dnd-kit/sortable @dnd-kit/utilities`

---

## Phase 2A: OAuth Flow — `backend` agent

**Depends on:** Phase 0, Phase 1A

### Files to create:
- `src/neura/linear/oauth.py` — `LinearOAuth` class
  - `get_authorize_url(state)` → builds `https://linear.app/oauth/authorize?...` URL
  - `exchange_code(code)` → POST token endpoint, returns access/refresh tokens
  - `refresh_token(refresh_token)` → refreshes expired access token
- `src/neura/linear/token_manager.py` — `TokenManager` class
  - `get_valid_token(user_id, db_pool)` → checks expiry, auto-refreshes if < 5min left, returns access_token
  - Uses `user_linear_tokens_repo` for DB access
- `src/neura/linear/crypto.py` — token encryption
  - Reuse pattern from `src/neura/browser/crypto.py` (Fernet)
  - `encrypt_token(plaintext, key)`, `decrypt_token(ciphertext, key)`

### Files to modify:
- `src/neura/config.py` — add `LINEAR_TOKEN_ENCRYPTION_KEY: str = ""` and `LINEAR_OAUTH_REDIRECT_URI: str = ""`
- `src/neura/redis_keys.py` — add `linear_oauth_state(state: str) -> str` key pattern

### API endpoints (new router `src/neura/server/api_linear.py`):
- `GET /api/linear/oauth/authorize` — generates state, stores in Redis (TTL 10min), returns auth URL
- `GET /api/linear/oauth/callback` — validates state, exchanges code, encrypts + stores tokens, queries `viewer` for linear_user_id
- `DELETE /api/linear/oauth/disconnect` — deletes user's tokens
- `GET /api/linear/oauth/status` — returns `{connected: bool, linear_user_id?, expires_at?}`

### Admin endpoints (same router, admin-only):
- `GET /api/linear/admin/config` — returns current OAuth config (client_id only, no secret)
- `PUT /api/linear/admin/config` — saves client_id + client_secret + redirect_uri

### Files to modify:
- `src/neura/bootstrap.py` — add Linear repos to `AppContext`
- `src/neura/main.py` — include `linear_router`

---

## Phase 2B: Webhook Cache Handler — `backend` agent

**Depends on:** Phase 0, Phase 1B (repos)
**Parallel with:** Phase 2A

### Files to create:
- `src/neura/linear/webhook_processor.py` — `LinearWebhookProcessor`
  - `process(payload: dict)` — dispatches by type/action:
    - Issue create/update → `linear_issue_repo.upsert()`
    - Issue remove → `linear_issue_repo.delete()`
  - Publishes Redis notification `linear:cache:{project_id}` for SSE clients

### Files to modify:
- `src/neura/server/app.py` — after fan-out, call `webhook_processor.process(payload)` as background task

---

## Phase 2C: Linear API Routes — `backend` agent

**Depends on:** Phase 1A, Phase 2A

### Endpoints (added to `src/neura/server/api_linear.py`):
| Method | Path | Purpose |
|--------|------|---------|
| `GET` | `/api/linear/teams` | List teams (cache-first, sync on miss) |
| `GET` | `/api/linear/workflow-states/{teamId}` | Workflow states for kanban columns |
| `GET` | `/api/linear/projects/{projectId}/board` | Board data: issues grouped by state |
| `GET` | `/api/linear/projects/{projectId}/issues` | Filtered/paginated issue list |
| `GET` | `/api/linear/issues/{issueId}` | Single issue detail |
| `POST` | `/api/linear/issues` | Create issue (write-through: API → cache) |
| `PATCH` | `/api/linear/issues/{issueId}` | Update issue (write-through) |
| `PATCH` | `/api/linear/issues/{issueId}/state` | Move issue (kanban drag) |
| `POST` | `/api/linear/sync/{projectId}` | Trigger full re-sync from Linear API |

### Files to create:
- `src/neura/linear/sync.py` — `LinearSyncService`
  - `sync_project(project_id, linear_project_id, client)` — fetches all issues + workflow states from Linear API, bulk upserts into cache tables

### Project CRUD (separate router `src/neura/server/api_projects.py`):
| Method | Path | Purpose |
|--------|------|---------|
| `GET` | `/api/projects` | List all projects |
| `GET` | `/api/projects/{id}` | Get project detail |
| `POST` | `/api/projects` | Create project |
| `PATCH` | `/api/projects/{id}` | Update project (bind Linear project/team) |

### Read path (cache-first):
1. Frontend calls `GET /api/linear/projects/{pid}/board`
2. Backend reads from `linear_issues` + `linear_workflow_states` cache
3. If cache empty, returns 202 and triggers background sync

### Write path (write-through):
1. Frontend calls `PATCH /api/linear/issues/{id}/state`
2. Backend gets user's access token via `TokenManager.get_valid_token()`
3. Calls `LinearGraphQLClient.issue_update(id, stateId=state_id)`
4. Updates `linear_issues` cache on success
5. Returns updated issue

---

## Phase 3: Frontend UI — `frontend` agent

**Depends on:** Phase 2C (API routes must exist)

### 3A: Admin Settings + User OAuth Connect
- `frontend/src/app/(dashboard)/settings/page.tsx` — Linear OAuth admin section (client_id, client_secret, redirect_uri form)
- `frontend/src/components/linear/oauth-setup-wizard.tsx` — step-by-step setup wizard
- `frontend/src/components/linear/connect-button.tsx` — "Connect Linear" / "Connected" status button
- `frontend/src/app/(dashboard)/settings/linear/callback/page.tsx` — OAuth callback handler

### 3B: Kanban Board
- `frontend/src/components/linear/kanban-board.tsx` — main board component using `@dnd-kit`
- `frontend/src/components/linear/kanban-column.tsx` — droppable column (state name, count, issue cards)
- `frontend/src/components/linear/kanban-card.tsx` — issue card (identifier, title, priority icon, assignee avatar, labels)
- `frontend/src/components/linear/issue-priority-icon.tsx` — priority 0-4 → icon/color mapping
- Wire up in `projects/[projectId]/board/page.tsx`
- Optimistic updates: move card immediately in local state, revert on API error
- `mutate()` SWR cache after successful move

### 3C: Issue List View
- `frontend/src/components/linear/issue-list.tsx` — sortable table (identifier, title, status, priority, assignee, labels, updated)
- `frontend/src/components/linear/issue-filters.tsx` — filter bar (status, priority, assignee dropdowns, text search)
- Wire up in `projects/[projectId]/issues/page.tsx`

### 3D: Issue Detail Side Panel
- `frontend/src/components/linear/issue-detail-panel.tsx` — uses shadcn `Sheet` with `side="right"`
- Shows: title (editable), description (markdown), status dropdown, priority selector, assignee picker, labels, "Open in Linear" link
- Edits call `PATCH /api/linear/issues/{id}` + optimistic SWR update
- URL updates to `?issue={issueId}` for deep linking

### 3E: Project Settings
- `frontend/src/app/(dashboard)/projects/[projectId]/settings/page.tsx`
- Linear team selector dropdown, Linear project selector, "Bind" button
- "Sync Now" button triggers `POST /api/linear/sync/{projectId}`
- Show current binding status

---

## Phase 4: Testing — `backend-testing` + `frontend-testing` agents

**Depends on:** All previous phases

### Backend tests:
| File | Covers |
|------|--------|
| `tests/linear/test_client.py` | GraphQL client queries, mutations, pagination, rate limits |
| `tests/linear/test_oauth.py` | OAuth URL generation, code exchange, token refresh |
| `tests/linear/test_token_manager.py` | Token expiry check, auto-refresh, encryption |
| `tests/linear/test_crypto.py` | Fernet encrypt/decrypt |
| `tests/linear/test_webhook_processor.py` | Webhook → cache upsert/delete |
| `tests/linear/test_sync.py` | Full sync service |
| `tests/test_api_linear.py` | All API route handlers |
| `tests/db/test_linear_repos.py` | Repository CRUD with mock DB |

### Frontend tests:
- Component tests for kanban board, issue list, issue detail panel, OAuth wizard

---

## Phase 5: Integration Polish — `backend` + `frontend` agents

- SSE real-time: webhook cache updates push events to frontend via Redis pub/sub (reuse existing SSE pattern)
- Loading/error/empty states for all views
- "Create Issue" dialog on board view
- Skeleton loaders for columns and list rows
- Graceful handling of disconnected Linear accounts ("Connect Linear" banner)

---

## Dependency Graph

```
Phase 0 (DB Schema)
  ├──→ Phase 1A (GraphQL Client) ──→ Phase 2A (OAuth) ──→ Phase 3A (Admin/Connect UI)
  ├──→ Phase 1B (Frontend Shell) ─────────────────────→ Phase 3B-E (Board/List/Panel/Settings)
  └──→ Repos (in Phase 0) ────────→ Phase 2B (Webhook Processor)
                                   → Phase 2C (API Routes) ──→ Phase 3B-E
                                                             → Phase 4 (Tests)
                                                             → Phase 5 (Polish)
```

**Parallelization:**
- Group 1 (after Phase 0): 1A + 1B can run simultaneously
- Group 2 (after Group 1): 2A + 2B can run simultaneously
- Group 3 (after 2C): 3A + 3B + 3C + 3D + 3E can all run simultaneously
- Phase 4 after Phase 3; Phase 5 after Phase 4

## Agent Team Summary

| Agent | Phases | Key files |
|-------|--------|-----------|
| `database` | 0 | 4 migrations, 6 repository classes, `project_repo.py` |
| `backend` | 1A, 2A, 2B, 2C | `linear/client.py`, `linear/oauth.py`, `linear/token_manager.py`, `server/api_linear.py`, `server/api_projects.py` |
| `frontend` | 1B, 3A-E | All `frontend/src/components/linear/` + route pages + `api.ts` + `types.ts` |
| `backend-testing` | 4 | 8 test files |
| `frontend-testing` | 4 | Component tests |

## New Dependencies

**Python:** None new (httpx and cryptography already present)
**npm:** `@dnd-kit/core`, `@dnd-kit/sortable`, `@dnd-kit/utilities`

## New Config Variables

```python
# src/neura/config.py
LINEAR_TOKEN_ENCRYPTION_KEY: str = ""  # Fernet key for encrypting OAuth tokens
LINEAR_OAUTH_REDIRECT_URI: str = ""    # OAuth callback URL
```

## Verification

After all phases:
1. `uv run alembic upgrade head` — all migrations apply
2. `uv run pytest` — all tests pass
3. `uv run ruff check src tests` + `uv run ruff format --check src tests` — clean
4. Manual: Admin configures OAuth → User connects → Navigate to project → See kanban board → Drag issue → Verify status changed in Linear
