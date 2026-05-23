---
doc_id: projects.004-mobile-first
title: 004. Mobile-First Frontend (Five-Device Playwright Matrix)
section: projects
type: spec
doc_kind: project_spec
status: in-progress
sync_mode: manual
owners:
- team: platform
created_at: '2026-05-23'
last_updated: '2026-05-23'
last_reviewed_at: '2026-05-23'
review_due_at: '2026-06-23'
review_cadence: 30d
human_summary: Mobile-first frontend initiative (NEURA-501 epic, Phases 0-7). Ships a dedicated Playwright config that emulates five real devices (iPhone SE 320, iPhone 14 390, Pixel 7 412, iPad Mini 768, iPad Pro 11 834) and verifies every chat / project / design-system / artifact surface renders correctly across the matrix. CI runs the suite on every PR; the suite ships as a required check once green for ~10 PRs.
machine_summary: "Mobile-first project spec. NEURA-501 epic spanning Phases 0-7. Adds frontend/playwright.mobile.config.ts (Playwright @playwright/test with built-in device presets isMobile: true + hasTouch: true on all five), specs under frontend/e2e/mobile/ (chat, design-system-catalog, design-system-composition-reorder, design-system-graph-table-mobile, design-system-inspector, design-system-shotgun-carousel, design-system-slice-b-mobile, foundation, projects, pr), and the mobile-e2e GitHub Actions job. Two run modes: (1) CI / unauthed at 127.0.0.1:7894 (auth-gated tests auto-skip via test.skip(!HAS_AUTH, ...)); (2) Local against prod at https://localhost:7893 with E2E_BASE_URL + E2E_AUTH_AVAILABLE=1. Per-device WebM videos + failure screenshots land in /tmp/neura-e2e/mobile/. ffmpeg WebM→MP4 conversion lives in docs/agent-e2e-testing.md. Evidence attaches to NEURA-### tickets via Linear MCP three-step upload."
source_of_truth: markdown_frontmatter
generated_from: null
audiences:
- engineer
- reviewer
systems:
- mobile
- frontend
- e2e-testing
- ci
related_docs:
  implements: []
  depends_on: []
  governed_by: []
  verified_by: []
  supersedes: []
  superseded_by: []
  related_to:
  - projects.003-design-system
disclosure_group: overview
source_paths:
  md: docs/projects/004-mobile-first/spec.md
  html: docs/projects/004-mobile-first/spec.html
metadata_quality:
  state: human_reviewed
  inferred_from: []
  review_required_fields: []
changelog:
- date: '2026-05-23'
  author: docs-overhaul-scaffolder
  change_type: created
  summary: Scaffolded empty stub during Phase 1 of docs overhaul (project 012).
  content_changed: false
  reviewers: []
  related_pr: null
- date: '2026-05-23'
  author: docs-overhaul-project-author
  change_type: updated
  summary: Filled spec from CLAUDE.md mobile testing section, frontend/playwright.mobile.config.ts, frontend/e2e/mobile/, and NEURA-501 epic.
  content_changed: true
  reviewers: []
  related_pr: null
order: 4
summary: Mobile-first frontend initiative (NEURA-501) — five-device Playwright matrix + CI mobile-e2e job + per-device WebM evidence.
---

# 004. Mobile-First Frontend (Five-Device Playwright Matrix)

> **Companion HTML:** [spec.html](spec.html)

## Problem

Per the project 003 design-system T-D10 contract ("web is desktop-first at 1440px; Slack covers mobile use cases; do not spend v1 effort on optimized mobile web beyond readable fallback"), the frontend was desktop-only. But two realities pushed mobile into scope:

1. **Designer-IDE workflow.** The design-system surfaces (catalog, composition, inspector, shotgun, graph) are increasingly used on tablets (iPad Pro 11, iPad Mini) and occasionally on phones for quick reviews. Touch-tap-vs-mouse-click bugs, viewport overflow, and `position: fixed` headers that broke on iOS Safari were surfacing in agent E2E runs.
2. **Slack chat harness contract.** The Slack chat embed needs a mobile-shaped surface that we can test independently from Slack's renderer. A mobile template contract (commit 25422ae) requires that the frontend serves a phone-shaped Slack preview, which we cannot regression-test without device emulation.

Without a mobile testing matrix, every PR that touched a frontend surface could silently break a tablet layout. The fix is a dedicated Playwright config that emulates five real devices and runs the same specs against every preset.

NEURA-501 is the umbrella epic; Phases 0-7 break down the rollout (Phase 0 = config + foundation spec; Phase 1 = chat + projects; Phase 2 = design-system catalog + composition; Phases 3-7 = inspector, shotgun, slice-b, graph-table, regression hardening).

## Goal

Ship a mobile-first frontend testing matrix that covers chat, projects, design-system catalog, design-system composition (reorder), design-system inspector, design-system shotgun carousel, design-system slice-b, design-system graph-table, foundation, and PR surfaces — across five real devices (iPhone SE 320, iPhone 14 390, Pixel 7 412, iPad Mini 768, iPad Pro 11 834) — with CI running the suite on every PR and evidence (per-device WebM) auto-attached to the relevant NEURA-### Linear ticket.

## Non-goals

- **A Cordova / React Native / Capacitor wrapper.** This is web mobile, not a native app.
- **PWA installability.** Not in scope.
- **Mobile-optimized authoring.** Designer agents still author from desktop; we test that authored content *renders* on mobile, not that they author on mobile.
- **Below iPhone SE (320px).** No support for sub-320 viewports.
- **Android device-orientation testing.** Landscape mode is out of scope for v1.
- **Network throttling / offline mode.** Tested at desktop bandwidth; throttling is a follow-on.

## Scope

| Layer | What lands | Source paths |
|---|---|---|
| Playwright config | `playwright.mobile.config.ts` with five device presets (`isMobile: true`, `hasTouch: true` on all) and two run modes (CI unauthed at `127.0.0.1:7894`; local against prod at `https://localhost:7893`) | `frontend/playwright.mobile.config.ts` |
| Foundation spec | Unauthed smoke against landing page — runs in both modes | `frontend/e2e/mobile/foundation.spec.ts` |
| Chat spec | Auth-gated chat flow — auto-skips on CI via `test.skip(!HAS_AUTH, ...)` | `frontend/e2e/mobile/chat.spec.ts` |
| Projects spec | Project list + detail on mobile | `frontend/e2e/mobile/projects.spec.ts` |
| Design-system specs | catalog, composition-reorder, graph-table, inspector, shotgun-carousel, slice-b | `frontend/e2e/mobile/design-system-*.spec.ts` |
| PR spec | PR detail surface | `frontend/e2e/mobile/pr.spec.ts` |
| CI job | `mobile-e2e` job in `.github/workflows/ci.yml`, runs on every PR | `.github/workflows/ci.yml` |
| Evidence | Per-device WebM videos + failure screenshots → `/tmp/neura-e2e/mobile/` (or `$E2E_MOBILE_OUTPUT_DIR`). ffmpeg WebM → MP4 snippet for Linear upload | `docs/agent-e2e-testing.md` |
| Runbook | `docs/agent-e2e-testing.md` — local HTTPS setup, prod-pointed mode, evidence conversion, Linear MCP three-step upload | `docs/agent-e2e-testing.md` |
| Required check promotion | Branch protection promotion happens after ~10 green PRs (`gh api repos/abhirupghosh/neura/branches/main/protection`) | runbook |

## Device matrix

| Device | Viewport | DPR | UA | Why this preset |
|---|---|---|---|---|
| iPhone SE | 320×568 | 2 | iOS 16 Safari | Smallest still-supported phone; tests overflow + tap-target sizing |
| iPhone 14 | 390×844 | 3 | iOS 16 Safari | Modal phone; Slack chat preview tested here |
| Pixel 7 | 412×915 | 2.625 | Android 13 Chrome | Largest "phone" viewport; verifies Android Chrome path |
| iPad Mini | 768×1024 | 2 | iPadOS 16 Safari | **Sits exactly on Tailwind `md` breakpoint** — tests the breakpoint boundary |
| iPad Pro 11 | 834×1194 | 2 | iPadOS 16 Safari | Tablet target for designer-IDE surfaces |

## CONSTITUTION-equivalent checklist

| Principle | How this project honors it |
|---|---|
| T-D10 v1 responsive contract | Project 003 said "Slack covers mobile use cases." This project does not break that. It tests that desktop-first layouts *degrade gracefully* across the matrix; it does not turn the frontend into a mobile-first product. |
| Reversibility | The `mobile-e2e` CI job is not yet a required check. It gates promotion via branch-protection after ~10 green PRs. Until then, mobile regressions surface as red CI but do not block merge. |
| Evidence discipline | Per-device WebM evidence + failure screenshots are not committed to the repo (`/tmp/neura-e2e/mobile/` is the contract). Agents upload to the Linear ticket via the MCP three-step upload after a Phase landing. |
| Tag testing parity | Specs use `test.skip(!HAS_AUTH, ...)` to skip auth-gated cases in CI; the same spec body runs in local-prod mode with auth available. One source of truth per surface. |
| Tenant scope | Mobile specs do not introduce new tenant semantics; they test the rendering of existing tenant-scoped views. |

## Tests / verification

| Gate | How |
|---|---|
| CI smoke | `mobile-e2e` GitHub Actions job runs every PR. Unauthed specs (foundation) must pass on all five devices. |
| Auth-gated coverage | Locally, runbook is run with `E2E_BASE_URL=https://localhost:7893 E2E_AUTH_AVAILABLE=1` before each mobile-touching PR; auth-gated specs (chat, projects, design-system surfaces) pass. |
| Evidence parity | Per-device WebM produced for every spec attempt. Conversion to MP4 via ffmpeg snippet in `docs/agent-e2e-testing.md`. |
| Linear upload | Evidence attached to the relevant NEURA-### ticket via Linear MCP three-step upload. |

## Exit criteria

- [x] `frontend/playwright.mobile.config.ts` lives with five device presets.
- [x] `frontend/e2e/mobile/` contains specs for chat, projects, foundation, PR, and design-system surfaces.
- [x] `bun run e2e:mobile` runs all devices; `bun run e2e:mobile --project="iPhone 14"` runs one.
- [x] CI `mobile-e2e` job runs on every PR.
- [x] CLAUDE.md "Mobile testing" section documents the two run modes and the evidence flow.
- [x] `docs/agent-e2e-testing.md` runbook covers local HTTPS setup + prod-pointed mode + ffmpeg conversion + Linear upload.
- [ ] Promote `mobile-e2e` to a required check after ~10 PRs green.
- [ ] Backfill auth-gated specs that previously skipped (wave 2 lessons-learned item 6 in the runbook).
- [ ] All NEURA-501 phases (0-7) closed.

## Open questions

1. **Required-check promotion threshold** — "~10 green PRs" is a soft contract. Should we measure something more rigorous (e.g., 95th percentile pass rate over 50 PRs)? Tracked.
2. **Landscape mode** — currently all presets are portrait. Some designer-IDE surfaces work better in landscape on iPad. v1.1.
3. **Network throttling** — Slack preview rendering can be slow on real 4G. Adding a `slow-3g` profile is a follow-on.
4. **Visual regression** — currently we assert behavior, not pixel-diff layout. Per-device screenshot diff harness is a future project.
5. **Backfill policy for previously-skipped specs** — wave 2 lessons-learned item 6 in the runbook. How do we systematically backfill evidence when CLAUDE.md flips an auth-gated spec from skipped to active?

## References

- Epic: NEURA-501 (Mobile-Friendly Initiative).
- Sub-issues: NEURA-503 (Phase 1 Playwright config), NEURA-504+ (per-surface phase landings).
- Runbook: [docs/agent-e2e-testing.md](../../../docs/agent-e2e-testing.md) (root-relative path) — local HTTPS setup, prod-pointed mode, ffmpeg conversion, Linear upload flow.
- Related project: [003-design-system/spec.md](../003-design-system/spec.md) — T-D10 v1 desktop-first contract.
- Source: `frontend/playwright.mobile.config.ts`, `frontend/e2e/mobile/` (10 specs).
- CI: `.github/workflows/ci.yml` (`mobile-e2e` job).
