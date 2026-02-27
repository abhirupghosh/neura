# Neura Frontend — Implementation Plan

## Overview

Build a Next.js dashboard at `frontend/` providing a web UI for Neura's agent platform. Hardcoded auth for 4-5 users. Four main views: Memories & Chats, Workspaces, Pending Tasks, and Live Chat Playground.

**Stack**: Next.js 16 (latest, App Router) + TypeScript + Tailwind CSS v4 + shadcn/ui
**Backend**: Existing FastAPI at `:7891` with REST API + SSE streaming
**Auth**: Hardcoded credentials in server-side config, session via HTTP-only cookie (NextAuth CredentialsProvider)

---

## Phase 1 — Project Scaffold & Auth

### 1.1 Initialize Next.js project
- `npx create-next-app@latest frontend --typescript --tailwind --app --src-dir --eslint` (Next.js 16)
- Add shadcn/ui: `npx shadcn@latest init` with default theme
- Install key deps: `next-auth`, `swr`, `lucide-react`

### 1.2 Hardcoded auth with NextAuth
- `src/app/api/auth/[...nextauth]/route.ts` — CredentialsProvider
- Users defined in `src/lib/auth/users.ts` (bcrypt-hashed passwords):
  ```ts
  export const USERS = [
    { id: "abhirup", name: "Abhirup Ghosh", email: "abhirup@abhirupghosh.com", passwordHash: "..." },
    { id: "user2", name: "User Two", email: "user2@abhirupghosh.com", passwordHash: "..." },
    // ... 3-5 users total
  ]
  ```
- Session includes `userId`, `name`, `email`
- Middleware at `src/middleware.ts` protects all routes except `/login`
- Login page at `src/app/login/page.tsx` — clean form with Neura branding

### 1.3 Layout & Navigation
- Root layout with sidebar nav: Memories, Workspaces, Tasks, Chat
- User avatar + logout in sidebar footer
- Dark theme by default (matches Neura branding `#1a1a2e`)
- Responsive: sidebar collapses on mobile

### 1.4 API client layer
- `src/lib/api.ts` — typed fetch wrapper hitting FastAPI backend
- Handles `Authorization: Bearer <token>` (API_AUTH_TOKEN from env)
- SSE helper for streaming connections
- Types mirroring Pydantic models in `src/lib/types.ts`

**Files created:**
```
frontend/
  src/
    app/
      layout.tsx              # Root layout with sidebar
      page.tsx                # Redirect to /memories
      login/page.tsx          # Login form
      api/auth/[...nextauth]/route.ts
    components/
      sidebar.tsx             # Nav sidebar
      user-menu.tsx           # Avatar + logout
    lib/
      api.ts                  # FastAPI client
      auth/users.ts           # Hardcoded user list
      types.ts                # TypeScript types
    middleware.ts              # Auth guard
  tailwind.config.ts
  next.config.ts
  package.json
```

---

## Phase 2 — Memories & Chats View

### 2.1 Personal Memories page (`/memories`)
- Fetches `GET /api/memory?namespace={userId}` for current user
- Renders memory entries as cards with key, value, timestamp
- Search bar filtering memories (client-side initially)
- Create/edit/delete memory entries via modal forms

### 2.2 Chat History page (`/memories/chats`)
- Lists chat sessions involving the current user
- Each chat shows: participants, last message, timestamp, source (Slack thread)
- Clicking a chat opens full conversation thread view
- Maps Slack `channel:thread_ts` to chat IDs

**New backend endpoint needed:**
- `GET /api/chats?user_id={id}` — list chats for a user (we'll add this to api.py)
- `GET /api/chats/{chat_id}/messages` — messages in a chat

**Files created:**
```
frontend/src/app/
  memories/
    page.tsx                  # Personal memories grid
    chats/page.tsx            # Chat history list
    chats/[chatId]/page.tsx   # Single chat thread view
frontend/src/components/
  memory-card.tsx
  chat-list-item.tsx
  chat-thread.tsx
```

---

## Phase 3 — Workspaces View

### 3.1 Workspace discovery (`/workspaces`)
- A "workspace" = a Slack channel or thread where multiple users interact with Neura
- Auto-identify users by parsing Slack user IDs from chat memories
- Group chats by unique participant set → workspace
- Display: workspace name (derived from channel), participants (avatars), recent activity

### 3.2 Workspace detail (`/workspaces/[id]`)
- Shows all conversations in that workspace
- Participant list with online/activity status
- Drill-down into specific threads
- Tasks linked to this workspace

**New backend endpoint needed:**
- `GET /api/workspaces` — list workspaces (grouped chats by channel/participants)
- `GET /api/workspaces/{id}` — workspace detail with threads and participants

**Files created:**
```
frontend/src/app/
  workspaces/
    page.tsx                  # Workspace grid
    [workspaceId]/page.tsx    # Workspace detail
frontend/src/components/
  workspace-card.tsx
  participant-avatar.tsx
```

---

## Phase 4 — Tasks View

### 4.1 Task board (`/tasks`)
- Fetches `GET /api/tasks` — all tasks
- Kanban-style columns: Pending, In Progress, Completed
- Each task card shows: title, assignee, linked Slack thread, workspace tag
- Filter by: assigned user, workspace, status

### 4.2 Task detail (modal or `/tasks/[id]`)
- Full description, linked Slack thread (clickable)
- Agent session history if task has one
- Status updates timeline

**Files created:**
```
frontend/src/app/
  tasks/
    page.tsx                  # Kanban board
    [taskId]/page.tsx         # Task detail
frontend/src/components/
  task-card.tsx
  task-column.tsx
  task-filters.tsx
```

---

## Phase 5 — Live Chat Playground

### 5.1 Chat interface (`/chat`)
- Text input at bottom, messages above (ChatGPT-style)
- Messages sent via `POST /api/chat` (new endpoint) → spawns agent
- Response streamed back via SSE (`GET /api/chat/{session_id}/stream`)
- Chat history persisted, listed in left sidebar panel
- Continue existing conversations

### 5.2 Agent output rendering
- **Text responses** — rendered as markdown (use `react-markdown`)
- **Tool calls** — collapsible cards showing tool name, input, output
- **Agent delegation** — nested card showing sub-agent name + prompt
- **Thinking/streaming** — animated dots while waiting, partial text as it arrives
- **Errors** — red alert banner with retry option

### 5.3 New backend endpoints
- `POST /api/chat` — `{ message, session_id? }` → start or continue chat session
  - If no `session_id`: create new session, spawn agent, return `session_id`
  - If `session_id`: send follow-up to existing session
- `GET /api/chat/sessions` — list user's chat sessions
- `GET /api/chat/{session_id}/stream` — SSE stream of agent output
  - Event types: `thinking`, `text_delta`, `tool_call`, `tool_result`, `agent_delegate`, `complete`, `error`

**Files created:**
```
frontend/src/app/
  chat/
    page.tsx                  # Chat playground
    [sessionId]/page.tsx      # Specific conversation
frontend/src/components/
  chat-input.tsx
  chat-message.tsx
  chat-sidebar.tsx            # Session list
  tool-call-card.tsx          # Collapsible tool output
  agent-delegate-card.tsx     # Sub-agent delegation
  streaming-indicator.tsx
```

---

## Phase 6 — Backend API Extensions

Add new endpoints to `src/neura/server/api.py`:

```python
# Chat/conversation endpoints for web UI
POST /api/chat              # Start or continue chat
GET  /api/chat/sessions     # List user's sessions
GET  /api/chat/{id}/stream  # SSE stream

# Workspace endpoints
GET  /api/workspaces        # List workspaces
GET  /api/workspaces/{id}   # Workspace detail

# Enhanced memory endpoints
GET  /api/chats?user_id=x   # List chats for user
GET  /api/chats/{id}/messages  # Messages in chat
```

The chat endpoint will use the existing `AgentLifecycleManager.spawn_streaming()` with a new `WebStreamRenderer` that publishes SSE events to Redis pub/sub (same pattern as Slack renderer but for web).

---

## Phase 7 — Polish & Integration

- Error boundaries and loading states throughout
- Responsive design testing
- Add frontend lint + type-check to CI workflow
- PM2 config for frontend (`ecosystem.config.js`)
- Proxy config: Next.js rewrites `/api/*` to FastAPI backend

---

## Implementation Order

1. **Phase 1** — Scaffold + Auth + Layout (foundation for everything)
2. **Phase 6** — Backend API extensions (needed before data views)
3. **Phase 2** — Memories & Chats (simplest data view)
4. **Phase 4** — Tasks (uses existing endpoint)
5. **Phase 3** — Workspaces (needs grouping logic)
6. **Phase 5** — Live Chat (most complex, needs streaming)
7. **Phase 7** — Polish
