---
doc_id: projects.003-design-system
title: 003. Design System (Frontend Gate + Canonical Postgres + MCP)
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
human_summary: "Design-system initiative — frontend Tailwind/shadcn gate (T-D1), canonical Postgres schema, and FastMCP-hosted /mcp/design-system surface used by external designer agents (pepper, design-system-schema)."
machine_summary: "Design-system project spec covering: (1) the T-D1 frontend design gate that codifies typography, color tokens, spacing, components, accessibility, and D5-D10 cross-surface contracts before new org-brain UI ships; (2) the canonical Postgres design-system schema with block/section/component primitives, status lifecycle, and revision audit; (3) the hosted FastMCP server at /mcp/design-system exposing 62 tools (reads + writes + lifecycle + introspection) so designer agents in pepper and design-system-schema can compose UI without re-implementing SQL."
source_of_truth: markdown_frontmatter
generated_from: null
audiences:
- engineer
- reviewer
systems:
- design-system
- frontend
- mcp
related_docs:
  implements: []
  depends_on: []
  governed_by:
  - decisions.0009-fastmcp-mounted-inside-fastapi
  - decisions.0010-design-system-nested-sections
  verified_by: []
  supersedes: []
  superseded_by: []
  related_to:
  - projects.010-design-system-nested-sections
  - architecture.mcp-transport
disclosure_group: overview
source_paths:
  md: docs/projects/003-design-system/spec.md
  html: docs/projects/003-design-system/spec.html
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
  summary: Refactored migrated /DESIGN.md body into project-spec template (Problem / Goal / Non-goals / Scope / CONSTITUTION / Tests / Exit criteria / Open questions / References). Preserved every visual-language constraint as authoritative body content.
  content_changed: true
  reviewers: []
  related_pr: null
order: 3
summary: "Design-system initiative — T-D1 frontend gate, canonical Postgres schema, /mcp/design-system FastMCP surface."
---

# 003. Design System (Frontend Gate + Canonical Postgres + MCP)

> **Companion HTML:** [spec.html](spec.html)

## Problem

Before org-brain v1 user-facing surfaces could ship (T-D2 through T-D10), the frontend had no codified system: no typography scale, no semantic color token contract, no source-pill anatomy, no canonical/personal data-zone rule, no D5-D10 cross-surface contracts. Older components contained hardcoded Tailwind color families (`text-blue-500`, `bg-amber-50`) that would have propagated to org-brain surfaces if left ungated. Concurrently, external designer agents (pepper, design-system-schema) had no canonical place to read or compose the design system from — every consumer was re-implementing SQL against the design-system Postgres or hardcoding the visual language.

This project is **CONSTITUTION principle "Design Gate"** instantiated: every org-brain frontend surface must extend the codified Tailwind/shadcn/Radix system in `frontend/src`, must consume tokens from `globals.css` rather than raw colors, and must be authored through the same MCP surface that external agents use — so the human IDE and the agent IDE share one source of truth.

## Goal

Ship a three-pronged design system such that (1) no new org-brain frontend surface ships before passing the T-D1 gate, (2) the canonical visual language lives in Postgres rows queryable by both Neura and external agents, and (3) external designer agents compose UI through `/mcp/design-system` without re-implementing schema knowledge.

## Non-goals

- **Mobile responsive web** beyond a readable single-column fallback below 1024px. Mobile use cases are owned by Slack surfaces (project 004 covers the mobile testing matrix separately).
- **Marketing / hero typography.** Hero-scale type is allowed only for true first-run, empty, or chat-welcome moments. Dashboard tools must not create marketing-style heroes.
- **Replacing the existing chat composer.** Chat owns full-bleed and `rounded-[28px]` as the one established large-radius exception.
- **Backfilling hardcoded Tailwind color families in legacy components.** New surfaces must use tokens; legacy migration is deferred.
- **Visual design polish via `/html-doc-revamp` skill.** Out of scope here — covered by a future docs HTML revamp project.

## Scope

| Layer | What lands | Source paths |
|---|---|---|
| Frontend gate | T-D1 design-system rules: typography, color tokens, spacing, components, voice, a11y, D5-D10 cross-surface contracts | `frontend/src/app/globals.css`, `frontend/src/components/ui/**`, this spec |
| Source pills | Locked anatomy (11px medium text, 14px height, 6px horizontal padding, 3px radius, lowercase source label, AA contrast); per-source token names (`--source-slack-bg`, `--source-github-bg`, …) | `frontend/src/components/source-pill.tsx` (planned) |
| Cross-surface contracts D5-D10 | Compiled-truth stale banner, provenance pills + evidence drawer, Slack DM mobile contract, progressive-disclosure onboarding, DESIGN.md gate enforcement, v1 desktop-first responsive scope | This spec |
| Canonical Postgres | Block / section / component / token / page / screen / flow tables; status lifecycle (`draft` / `proposed` / `approved` / `rejected` / `deprecated`); `revisions` audit table | `src/neura/design_system/models.py`, Alembic migrations under `src/neura/design_system/migrations/` |
| MCP surface | `/mcp/design-system` FastMCP server (Streamable HTTP, bearer-auth) — 62 tools: 26 reads, 21 writes, 7 deletes, 4 link removes, 2 introspection, 1 refresh; 3 doc resources | `src/neura/design_system/mcp_server.py`, `src/neura/design_system/router.py`, `src/neura/design_system/writers.py` |
| Status gate | `list_*` / `search_*` tools default to `status='approved'`; callers pass `include_drafts=true` during bootstrap. Drafts auto-stamp on creates; `submit_for_review` lifts draft → proposed | `src/neura/design_system/writers.py` |
| Auth | Shared `API_AUTH_TOKEN` for reads; per-user bearer tokens required for writes/destructive ops; `refresh_views` available to every authenticated Neura user | `src/neura/server/mcp_auth.py` |
| Token sync (build-time) | `frontend/scripts/sync-design-tokens.ts` renders `tokens.generated.css` + `tokens.generated.json` from `DESIGN_SYSTEM_DATABASE_URL` (read-only role) | `frontend/scripts/sync-design-tokens.ts` |

## CONSTITUTION-equivalent checklist

| Principle | How this project honors it |
|---|---|
| Tenant isolation | Design-system Postgres is single-tenant (no per-org rows). Read role is `design_system_reader`; write paths require per-user bearer tokens. RLS not applicable — workspace shared by all Neura users. |
| Reversibility | Every block status transition writes a paired `revisions` audit row in the same transaction. Deletes are soft (`status='deprecated'`) by default; hard deletes use structured FK protection and require explicit caller intent. |
| Idempotency | `seed_block_graph` short-circuits on `idempotency_key` via the `seed_runs` audit table — re-running the same tree is a no-op. `set_children` reconciles a single parent's child list deterministically. |
| Observability | Each write is recorded in `revisions` with author bearer subject, prior state, and new state. Read tools log the resolved status filter (`approved` / `include_drafts`) for downstream audit. |
| Tenant scope (docs schema) | Token sync runs at build time; frontend never holds the design-system bearer at runtime. |
| Async-first | MCP server is FastMCP Streamable HTTP mounted inside FastAPI (per ADR-0009); every tool handler is `async def`. |

## Visual language reference (T-D1 — authoritative)

### Typography

- Font families: app UI uses Geist Sans via `--font-geist-sans` exposed as Tailwind `font-sans`; code, IDs, logs, and command snippets use Geist Mono via `--font-geist-mono` / `font-mono`.
- Type scale:
  - Page title: `text-2xl font-bold` for broad dashboard pages, or `text-xl font-semibold` for denser tools such as Library.
  - Section/card title: `text-lg font-medium` or `text-sm font-medium` depending on density.
  - Body: `text-sm` with normal leading; dense table/list secondary rows use `text-xs`.
  - Tiny metadata: `text-[10px]` to `text-[11px]`, only for timestamps, source metadata, scope chips, and labels.
  - Chat composer body: keep `text-[16px]` to avoid mobile browser zoom and preserve chat readability.
- Line height: body copy should use Tailwind defaults or `leading-5`/`leading-6` where text wraps. Timeline and log-like content can use tighter `leading-4`/`leading-5`.
- Weight: default body regular; interactive labels and titles `font-medium`; primary page titles `font-semibold` or `font-bold`. Avoid heavy display weights inside dashboards.
- Letter spacing: default letter spacing is zero. Use tracking only for uppercase metadata labels and compact scope chips (`tracking-wide`/`tracking-wider`). Do not use negative tracking.
- Hero-scale type: allowed only for true first-run, empty, or chat-welcome moments already using centered `text-2xl`. Org-brain work must not create marketing-style heroes or oversized editorial type inside dashboard tools.

### Color tokens

Use semantic tokens from `frontend/src/app/globals.css`, not raw colors:

- Core surfaces: `background`, `foreground`, `card`, `card-foreground`, `popover`, `popover-foreground`.
- Controls and hierarchy: `primary`, `primary-foreground`, `secondary`, `secondary-foreground`, `muted`, `muted-foreground`, `accent`, `accent-foreground`.
- System: `destructive`, `border`, `input`, `ring`.
- Sidebar: `sidebar`, `sidebar-foreground`, `sidebar-primary`, `sidebar-primary-foreground`, `sidebar-accent`, `sidebar-accent-foreground`, `sidebar-border`, `sidebar-ring`.
- Charts/accent palette: `chart-1` through `chart-5` are the existing non-neutral palette. Reuse them only through semantic aliases, not direct feature styling.

Rules:

- New UI must use semantic Tailwind classes (`bg-card`, `text-muted-foreground`, `border-border`, `focus-visible:ring-ring/50`) or new CSS variables in `globals.css`.
- Do not add hardcoded Tailwind color families (`text-blue-500`, `bg-amber-50`, etc.) to org-brain surfaces. Some older components still contain them; do not copy that pattern.
- Focus ring: use the existing component pattern, `focus-visible:border-ring focus-visible:ring-ring/50 focus-visible:ring-[3px]`. The org-brain a11y spec describes this as a visible 2px accent ring with 2px offset; implementation may keep the current 3px tokenized ring until a shared focus primitive changes it.
- Visited links: links that open source systems or external evidence must have a distinct visited style. Prefer a semantic `visited:text-muted-foreground` or future `--link-visited` token; never rely on color alone for source identity.
- State/banner tokens to add before T-D2/T-D3 components ship:
  - `--surface-info`: compiled-truth updating banner.
  - `--surface-warning`: stale source, permission, or admin caution banner.
  - `--surface-error`: privacy/leak or destructive failure banner; pair with `destructive` foreground/border.
  - `--surface-success`: completed/connected state where needed.
  - `--surface-personal`: personal addenda tint.
- Source-pill tokens to add before first source-pill component ships. Token names are locked even if values are implemented later:
  - `--source-slack-bg` / `--source-slack-fg`: cool/cyan family alias, derived from existing `chart-2`.
  - `--source-github-bg` / `--source-github-fg`: neutral alias, derived from `secondary`/`foreground`.
  - `--source-linear-bg` / `--source-linear-fg`: warm amber alias, derived from `chart-1`.
  - `--source-notion-bg` / `--source-notion-fg`: neutral dark/light alias, derived from `foreground`/`background`.
  - `--source-outlook-bg` / `--source-outlook-fg` and `--source-teams-bg` / `--source-teams-fg`: cool family aliases, distinct from Slack by foreground/border treatment.
  - `--source-figma-bg` / `--source-figma-fg`: mixed/accent alias, derived from `chart-5`.
  - `--source-railway-bg` / `--source-railway-fg`: neutral technical alias, derived from `muted`/`foreground`.
  - `--source-manual-bg` / `--source-manual-fg`: warning/manual override alias, derived from `surface-warning`.

Personal addenda accent direction: use a single non-purple accent with AA contrast on white, preferably a teal/green direction derived from `chart-2`. Do not use purple, violet, or indigo for this boundary.

### Spacing and layout

- Current dashboard shell: `frontend/src/app/(dashboard)/layout.tsx` uses a full-height flex layout, fixed sidebar, and `p-6` on non-full-bleed pages.
- Current global sidebar: `frontend/src/components/sidebar.tsx` is `w-56` (224px), `h-14` brand/header row, `px-2` nav groups, and `px-3 py-2` nav items.
- Org-brain app shell target from the plan:
  - Left nav: 200px expanded, 56px collapsed; state persists per user.
  - Top bar: 48px, with logo/home, global search/Cmd+K, notifications, avatar.
  - Right rail: 280px conditional; source/evidence drawers and graph context live here. Hide it on admin queues.
  - Content padding: 24px outer, 16px inner; tighten outer padding to 16px in the 1280-1440px range.
  - Desktop-first web target: 1440px. Below 1280px, right rail collapses. Below 1024px, show a desktop-best banner and degrade to a readable single-column web view.
- Dashboard density: prefer tables, lists, rails, and compact sections over marketing cards. Keep repeated rows scannable at `text-sm`/`text-xs`.
- Full-bleed surfaces: chat owns full height and internal chrome. Add full-bleed behavior only by extending the route allowlist in the dashboard layout with a clear reason.
- Cards: use `Card` for repeated items, framed tools, modal content, and bounded forms. Do not place cards inside cards. Avoid page sections styled as floating cards.
- Radius and borders: existing primitives use `rounded-md`, `rounded-lg`, and `rounded-xl`; org-brain surfaces should prefer `rounded-md`/`rounded-lg` with hairline `border`. Source pills lock to 3px radius. Chat composer is the one established large-radius exception (`rounded-[28px]`).
- Shadows: use `shadow-sm` only for cards, active nav/chat rows, and raised composer surfaces. Do not introduce decorative glow or gradient backgrounds.

### Voice and tone

- Copy is concise, operational, and specific. Prefer "The selected model is temporarily unavailable." over generic apologies.
- Empty states: one short headline, one useful sentence, one obvious action. Existing patterns: "No files yet" plus what to add; "No chats yet" plus how to start.
- Admin queues: name the work, not the blame. Use labels like "Review match", "Resolve contradiction", "Preview purge impact", "Mark this as wrong".
- Warning/error language: state what happened, what Neura is doing, and the next safe action. Do not imply inaccessible content exists. ACL-filtered content is quietly omitted with audit logging, not disclosed in the UI.
- Privacy incidents: be plain and direct: "We caught a privacy issue and removed some content from this view. Admins have been notified."
- Slack DMs: action-forward and terse. Start with the suggested opener, then three bullets: "know this", "open asks", "last touchpoint"; use inline source links and one overflow link.

### Cross-surface contracts D5-D10

- **D5 compiled-truth stale banner:** during the 60s debounce window, keep stale content visible and show a persistent banner: "Updating from new signals - last refresh {duration} ago". Use `surface-info`, subtle pulse, and `aria-live="polite"`. If refresh fails past the stale threshold, use `surface-warning`; if a leak canary removed data, use `surface-error` and `aria-live="assertive"`.
- **D6 provenance:** every rendered fact gets an always-visible source pill. Hover/tap opens an evidence drawer with source metadata, a 200-character excerpt, source deep link, and "Mark this as wrong". Multiple sources show first two pills plus "+N".
- **D7 Slack DM:** Slack surfaces must stay fully mobile-readable, about five blocks for pre-meeting briefs, no horizontal scroll, and no truncated notification preview.
- **D8 onboarding:** first-run onboarding is progressive disclosure. Show one thing at a time: three closest collaborators, three biggest team decisions, then first projects. "Show me more" expands lists.
- **D9 DESIGN.md gate:** no new org-brain frontend surface ships before following this file. Changes that intentionally alter tokens or contracts must update this file in the same PR.
- **D10 v1 responsive scope:** web is desktop-first at 1440px. Slack covers mobile use cases. Do not spend v1 effort on optimized mobile web beyond readable fallback and no broken layout.

### Components

- Buttons: use `Button` and `buttonVariants`. Standard command buttons are `h-9`; dense controls use `sm`/`xs`; icon actions use icon sizes and must have `aria-label` or visible text. Use lucide icons for familiar commands.
- Inputs and textareas: use `Input` and `Textarea`. Labels must be visible for forms; placeholders are examples, not labels. Errors attach with `aria-describedby`.
- Cards: use `Card` primitives for bounded content. Preserve `gap-6`, `px-6`, and semantic foreground classes unless density requires a local override.
- Badges: use `Badge` for status, scope, and type tags. Source pills are not generic badges; build a dedicated `SourcePill` so source colors, height, radius, evidence behavior, and a11y stay consistent.
- Dialogs/sheets/popovers: use Radix-backed primitives. Focus traps, ESC close, focus return, title/description, and close labels are required.
- Tabs: use `Tabs` primitives. Prefer line tabs for dense data sections and default segmented tabs for small mode switches.
- Pills: source pill anatomy is locked at 11px medium text, 14px height, 6px horizontal padding, 3px radius, lowercase source label, AA foreground/background contrast.
- Personal addenda: future components must spatially separate personal from canonical content. Use a zone label (`PER-ASKER ADDENDA` or `YOUR SHARED ADDENDA`), `surface-personal` tint, 3px accent left border, "Visible only to you" chip, source pill, and "Why am I seeing this?" link.

### Accessibility

- Contrast: all text/background pairs meet WCAG AA: 4.5:1 for normal text, 3.0:1 for large text. Source pills must be tested against their backgrounds.
- Focus: every interactive element is reachable by keyboard and has a visible tokenized focus state. No keyboard traps.
- Landmarks: pages use `<nav>`, `<main>`, and `<aside>` where applicable. Every page has one `<h1>`; major sections use `<h2>`; canonical/personal zone labels are `<h3>` in the DOM.
- ARIA live regions: compiled-truth updating/stale banners use `aria-live="polite"`; privacy/leak warnings use `aria-live="assertive"`.
- Modals: focus is trapped while open, ESC closes, and focus returns to the trigger.
- Keyboard expectations: Cmd+K opens global search, Cmd+/ opens shortcuts when implemented, Cmd+B toggles the left nav when implemented. Existing chat `/` composer focus behavior remains local to chat.
- Reduced motion: respect `prefers-reduced-motion: reduce`; disable banner pulse/shimmer and keep transitions at or below 100ms for org-brain surfaces.
- Color independence: source, status, and privacy boundaries must be named in text; color can reinforce but cannot be the only signal.

### Implementation rules

- Start from `frontend/src/components/ui/**`, `frontend/src/app/globals.css`, and existing chat/library patterns before adding a component.
- Add tokens when a style will be reused across surfaces, carries semantic meaning, or is part of D5-D10. Use one-off Tailwind only for local spacing/layout that is not semantic.
- New semantic color values belong in `globals.css` and should expose both light and dark values. Components consume the token names, not raw OKLCH or Tailwind color families.
- Use `cn()` for conditional classes and CVA when a component has real variants.
- Keep org-brain UI dense, calm, and work-focused. No decorative gradients, floating page-section cards, nested cards, or marketing copy.
- Any surface that renders facts must wire source pills and the evidence drawer before it is considered complete.
- Any surface that mixes canonical and per-asker data must use the canonical/personal two-zone contract.

## Tests / verification

| Gate | How |
|---|---|
| Unit / component | Reusable UI behaviors (source pills, evidence drawers, state banners, admin forms) carry component tests. |
| Visual states | Storybook or equivalent visual coverage covers empty, loading, stale, low-data, ambiguous, error, and permission-unavailable states. |
| Accessibility | Axe/a11y CI gates attach to every new route and shared component once T-D9 lands. |
| Slack templates | Mobile-rendering snapshot tests through the existing Slack markdown conversion path once T-D10 lands. |
| MCP surface | `tests/test_design_system_mcp_*.py` covers every tool (62 tools); live E2E suite (`tests/test_design_system_live_*.py`) covers the audit-gap tools per [NEURA-557 / NEURA-558 / NEURA-559 / NEURA-560 / NEURA-561]. |
| Status gate | Tests assert that `list_*` / `search_*` default to `status='approved'` and only widen to `['approved','draft']` when `include_drafts=true`. |

## Exit criteria

- [x] T-D1 gate published as canonical reference for every new org-brain surface.
- [x] Canonical Postgres schema landed (`src/neura/design_system/models.py` + Alembic migrations) with `revisions` audit table.
- [x] `/mcp/design-system` served via FastMCP Streamable HTTP, mounted inside FastAPI per ADR-0009.
- [x] 62 MCP tools exposed (26 reads + 21 writes + 7 deletes + 4 link removes + 2 introspection + 1 refresh + 1 set_children + tools added in NEURA-557 through NEURA-561).
- [x] Bearer-auth gate promoted into `src/neura/server/mcp_auth.py` and shared with `/mcp/pr-evidence` + `/mcp/agent-memory`.
- [x] Token sync (`frontend/scripts/sync-design-tokens.ts`) renders `tokens.generated.css` + `tokens.generated.json` at build time from the read-only role.
- [x] Public setup URL live: `https://api.neura.abhirupghosh.com/mcp/design-system/setup`.

## Open questions

1. **Hardcoded color-family backfill** — legacy components still contain `text-blue-500` / `bg-amber-50` patterns. Deferred to a per-surface migration when each component is next touched. Not a blocker for new org-brain surfaces (T-D1 gate prevents the pattern from spreading).
2. **Source-pill values** — token names are locked; concrete OKLCH values for `--source-*-bg` / `--source-*-fg` are filled when the first `SourcePill` component lands.
3. **Personal addenda accent value** — direction is locked (teal/green from `chart-2`, non-purple); specific value lands with the first personal-addenda surface.

## References

- ADR: [decisions/0009-fastmcp-mounted-inside-fastapi.md](../../decisions/0009-fastmcp-mounted-inside-fastapi.md) — FastMCP Streamable HTTP transport mounted inside FastAPI.
- ADR: [decisions/0010-design-system-nested-sections.md](../../decisions/0010-design-system-nested-sections.md) — schema v2 nested sections (companion project 010).
- Architecture: [architecture/mcp-transport.md](../../architecture/mcp-transport.md) — MCP transport posture.
- Companion project: [010-design-system-nested-sections/spec.md](../010-design-system-nested-sections/spec.md) — schema v2 follow-on.
- Source: `src/neura/design_system/` — schema, MCP server, writers, shotgun pipeline.
- MCP client setup: `src/neura/design_system/docs/MCP_CLIENT_SETUP.md` — full wiring instructions and tool list.
- Linear epics: NEURA-557 (`set_children`), NEURA-558 / NEURA-559 / NEURA-560 / NEURA-561 (audit-gap tools).
