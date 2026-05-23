---
doc_id: projects.003-design-system
title: 003. Design System
section: projects
type: spec
doc_kind: project_spec
status: draft
sync_mode: manual
owners:
- team: platform
created_at: '2026-05-23'
last_updated: '2026-05-23'
last_reviewed_at: '2026-05-23'
review_due_at: '2026-06-23'
review_cadence: 90d
human_summary: "Design system project spec \u2014 absorbed from /DESIGN.md root planning doc during the docs overhaul (project 012)."
machine_summary: "Design system project spec \u2014 absorbed from /DESIGN.md root planning doc during the docs overhaul (project 012)."
source_of_truth: markdown_frontmatter
generated_from: null
audiences:
- engineer
- agent
systems:
- design-system
- frontend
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
  md: docs/projects/003-design-system/spec.md
  html: docs/projects/003-design-system/spec.html
metadata_quality:
  state: needs_human_review
  inferred_from:
  - docs-overhaul Phase 1 scaffold
  - audit findings in project 012 spec
  review_required_fields:
  - owners
  - systems
  - related_docs
  - human_summary
  - machine_summary
changelog:
- date: '2026-05-23'
  author: docs-overhaul-scaffolder
  change_type: metadata_backfill
  summary: Added frontmatter during Phase 1 of the documentation overhaul (project 012). Body content preserved from migration.
  content_changed: false
  reviewers: []
  related_pr: null
---

# Neura Design System Gate

This file is the Phase 0 T-D1 gate for org-brain v1. It codifies the current frontend system and the D5-D10 org-brain contracts before new user-facing surfaces ship. Do not introduce a new visual language for org-brain work; extend the existing Tailwind/shadcn/Radix system in `frontend/src`.

## Typography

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

## Color Tokens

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

## Spacing and Layout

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

## Voice and Tone

- Copy is concise, operational, and specific. Prefer "The selected model is temporarily unavailable." over generic apologies.
- Empty states: one short headline, one useful sentence, one obvious action. Existing patterns: "No files yet" plus what to add; "No chats yet" plus how to start.
- Admin queues: name the work, not the blame. Use labels like "Review match", "Resolve contradiction", "Preview purge impact", "Mark this as wrong".
- Warning/error language: state what happened, what Neura is doing, and the next safe action. Do not imply inaccessible content exists. ACL-filtered content is quietly omitted with audit logging, not disclosed in the UI.
- Privacy incidents: be plain and direct: "We caught a privacy issue and removed some content from this view. Admins have been notified."
- Slack DMs: action-forward and terse. Start with the suggested opener, then three bullets: "know this", "open asks", "last touchpoint"; use inline source links and one overflow link.

## Cross-Surface Contracts D5-D10

- D5 compiled-truth stale banner: during the 60s debounce window, keep stale content visible and show a persistent banner: "Updating from new signals - last refresh {duration} ago". Use `surface-info`, subtle pulse, and `aria-live="polite"`. If refresh fails past the stale threshold, use `surface-warning`; if a leak canary removed data, use `surface-error` and `aria-live="assertive"`.
- D6 provenance: every rendered fact gets an always-visible source pill. Hover/tap opens an evidence drawer with source metadata, a 200-character excerpt, source deep link, and "Mark this as wrong". Multiple sources show first two pills plus "+N".
- D7 Slack DM: Slack surfaces must stay fully mobile-readable, about five blocks for pre-meeting briefs, no horizontal scroll, and no truncated notification preview.
- D8 onboarding: first-run onboarding is progressive disclosure. Show one thing at a time: three closest collaborators, three biggest team decisions, then first projects. "Show me more" expands lists.
- D9 DESIGN.md gate: no new org-brain frontend surface ships before following this file. Changes that intentionally alter tokens or contracts must update this file in the same PR.
- D10 v1 responsive scope: web is desktop-first at 1440px. Slack covers mobile use cases. Do not spend v1 effort on optimized mobile web beyond readable fallback and no broken layout.

## Components

- Buttons: use `Button` and `buttonVariants`. Standard command buttons are `h-9`; dense controls use `sm`/`xs`; icon actions use icon sizes and must have `aria-label` or visible text. Use lucide icons for familiar commands.
- Inputs and textareas: use `Input` and `Textarea`. Labels must be visible for forms; placeholders are examples, not labels. Errors attach with `aria-describedby`.
- Cards: use `Card` primitives for bounded content. Preserve `gap-6`, `px-6`, and semantic foreground classes unless density requires a local override.
- Badges: use `Badge` for status, scope, and type tags. Source pills are not generic badges; build a dedicated `SourcePill` so source colors, height, radius, evidence behavior, and a11y stay consistent.
- Dialogs/sheets/popovers: use Radix-backed primitives. Focus traps, ESC close, focus return, title/description, and close labels are required.
- Tabs: use `Tabs` primitives. Prefer line tabs for dense data sections and default segmented tabs for small mode switches.
- Pills: source pill anatomy is locked at 11px medium text, 14px height, 6px horizontal padding, 3px radius, lowercase source label, AA foreground/background contrast.
- Personal addenda: future components must spatially separate personal from canonical content. Use a zone label (`PER-ASKER ADDENDA` or `YOUR SHARED ADDENDA`), `surface-personal` tint, 3px accent left border, "Visible only to you" chip, source pill, and "Why am I seeing this?" link.

## Accessibility

- Contrast: all text/background pairs meet WCAG AA: 4.5:1 for normal text, 3.0:1 for large text. Source pills must be tested against their backgrounds.
- Focus: every interactive element is reachable by keyboard and has a visible tokenized focus state. No keyboard traps.
- Landmarks: pages use `<nav>`, `<main>`, and `<aside>` where applicable. Every page has one `<h1>`; major sections use `<h2>`; canonical/personal zone labels are `<h3>` in the DOM.
- ARIA live regions: compiled-truth updating/stale banners use `aria-live="polite"`; privacy/leak warnings use `aria-live="assertive"`.
- Modals: focus is trapped while open, ESC closes, and focus returns to the trigger.
- Keyboard expectations: Cmd+K opens global search, Cmd+/ opens shortcuts when implemented, Cmd+B toggles the left nav when implemented. Existing chat `/` composer focus behavior remains local to chat.
- Reduced motion: respect `prefers-reduced-motion: reduce`; disable banner pulse/shimmer and keep transitions at or below 100ms for org-brain surfaces.
- Color independence: source, status, and privacy boundaries must be named in text; color can reinforce but cannot be the only signal.

## Implementation Rules

- Start from `frontend/src/components/ui/**`, `frontend/src/app/globals.css`, and existing chat/library patterns before adding a component.
- Add tokens when a style will be reused across surfaces, carries semantic meaning, or is part of D5-D10. Use one-off Tailwind only for local spacing/layout that is not semantic.
- New semantic color values belong in `globals.css` and should expose both light and dark values. Components consume the token names, not raw OKLCH or Tailwind color families.
- Use `cn()` for conditional classes and CVA when a component has real variants.
- Keep org-brain UI dense, calm, and work-focused. No decorative gradients, floating page-section cards, nested cards, or marketing copy.
- Any surface that renders facts must wire source pills and the evidence drawer before it is considered complete.
- Any surface that mixes canonical and per-asker data must use the canonical/personal two-zone contract.
- Tests/gates when available:
  - Unit/component tests attach to reusable UI behavior such as source pills, evidence drawers, state banners, and admin forms.
  - Storybook or equivalent visual coverage should cover empty, loading, stale, low-data, ambiguous, error, and permission-unavailable states.
  - Axe/a11y CI gates attach to every new route and shared component once T-D9 lands.
  - Slack templates need mobile-rendering snapshot tests through the existing Slack markdown conversion path once T-D10 lands.
