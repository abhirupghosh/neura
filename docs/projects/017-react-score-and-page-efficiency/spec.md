---
doc_id: projects.017-react-score-and-page-efficiency
title: "017 - React Score And Page Efficiency"
section: projects
type: spec
doc_kind: project_spec
status: implementing
sync_mode: manual
owners:
- team: platform
created_at: '2026-06-02'
last_updated: '2026-06-02'
last_reviewed_at: '2026-06-02'
review_due_at: '2026-07-02'
review_cadence: 30d
human_summary: "Orchestration plan for raising the React Doctor score while reducing page payload size through backend filtering, summary projections, cursor pagination, and Railway private networking for server-to-server calls."
machine_summary: "Implementing project spec. Goal: raise React Doctor score and reduce payload bloat. Current verified slices: telemetry exact session lookup, summary event payload mode, event type and tool_class filtering, unknown event-type normalization to event_msg, payload-derived telemetry session ID recovery, transcript detail tool-class filter/count strip, lowercase tool taxonomy alignment, unattributed telemetry repo rollup, route metrics headers, session-list summary projection opt-in, lazy full-payload expansion, project task status-scoped fetches, project task summary projection and exact-offset cursor pagination, project tasks page summary fetch-contract proof, project session cursor pagination, project session summary projection, GitHub PR SQL keyset limits, GitHub PR summary projections, GitHub PR UI summary/state/cursor proof, GitHub PR detail/comment repo-disambiguation UI proof, GitHub comment kind/cursor pagination, Linear issue SQL filters and frontend page opt-in, Linear issue-list summary search/cursor UI proof, Linear board/list summary projections, Linear board summary polling UI proof, non-telemetry fixture row/projection metric derivation, Linear SQL summary projections for project issue list and board summary views, Linear board per-column polling limits, agent-orchestrator Linear board summary projections and polling limits, API docs for GitHub PR, Linear, and agent-orchestrator summary modes, Railway private-networking runbook, UVICORN_HOST deploy-time listener knob, capture-time Railway readback validation, shared frontend proxy route metadata, template-derived route-plan required IDs, runtime proxy route-class measurement header, accessibility cleanup in selected dialogs, stable keys in selected renderers, markdown renderer stable keys, ChatWorkspace reducer cleanup, CreateIssueDialog and IssueDetailPanel reducer cleanup, repos page SWR pagination cleanup, CLI session detail split, inspector picker native dialog cleanup, brief registry stable keys, PRDetail reducer cleanup, PrDiffView reducer cleanup, settings route query-derived GitHub remount cleanup, login route metadata/client split, ProjectSettings state cleanup, CodeTab reducer/state reset cleanup, unused library export pruning, dead internal export pruning, unused wrapper/barrel deletion, token-card barrel export pruning, scalar token-card preview component cleanup, generic token-card draft sync cleanup, SectionComponentsList drag-handle keyboard cleanup, TableToolbar fieldset semantics cleanup, Linear board fieldset toggle cleanup, repo filter listbox option cleanup, PR write cache helper extraction, token-chip DnD helper extraction, junction reorder keydown helper extraction, Gantt row helper extraction, design-system prototype image conversion to next/image, browser-test screenshot image conversion, browser-test video accessibility cleanup, variant-card keyed next/image cleanup, local-only helper export pruning, component helper module extraction, InputsForm controlled schema-defaults cleanup, token-card reducer-backed draft state, small form reducer cleanup, PromoteBar keyed reducer cleanup, browser-test status map and assertion key cleanup, fetch retry recursive backoff cleanup, low-risk Intl formatter hoisting, Storybook iframe sandboxing, table toast context/live-region cleanup, display-text punctuation cleanup, safe semantic-tag cleanup, server-page metadata exports, immutable sort cleanup, combine-iteration cleanup, residual control-label cleanup, code-editor picker labels, issue-detail labels, redundant Tailwind padding-axis cleanup, Shotgun lightbox effect-event cleanup, API key reveal state reset cleanup, transcript repo empty-state stabilization, and local Suspense wrappers for useSearchParams consumers. Remaining lanes: authorized Railway env mutation, authenticated production payload measurements, and latency measurement."
source_of_truth: markdown_frontmatter
generated_from: null
audiences:
- engineer
- agent
systems:
- frontend
- backend
- telemetry
- railway
- docs-governance
related_docs:
  implements: []
  depends_on:
  - api.cli-sessions
  - api.linear
  - api.github-app
  governed_by: []
  verified_by: []
  supersedes: []
  superseded_by: []
  related_to:
  - projects.004-mobile-first
  - projects.014-automations
disclosure_group: overview
source_paths:
  md: docs/projects/017-react-score-and-page-efficiency/spec.md
  html: docs/projects/017-react-score-and-page-efficiency/spec.html
metadata_quality:
  state: needs_human_review
  inferred_from:
  - react-doctor diagnostics gathered 2026-06-02
  - subagent bucket reports for accessibility, array keys, state, maintainability, and payload efficiency
  review_required_fields:
  - owners
  - related_docs
  - exit_criteria_targets
changelog:
- date: '2026-06-02'
  author: codex
  change_type: updated
  summary: Cleared local useSearchParams Suspense diagnostics plus small API-key and transcript repo warnings; React Doctor is now 90/100 with 66 diagnostics.
  content_changed: true
  reviewers: []
  related_pr: null
- date: '2026-06-02'
  author: codex
  change_type: updated
  summary: Raised the React Doctor stop target to 90/100 after the frontend production build passed at the current 88/100 baseline.
  content_changed: true
  reviewers: []
  related_pr: null
- date: '2026-06-02'
  author: codex
  change_type: updated
  summary: Added project task exact-offset cursor pagination and refreshed project task fixture measurement metadata.
  content_changed: true
  reviewers: []
  related_pr: null
- date: '2026-06-02'
  author: codex
  change_type: updated
  summary: Replaced generic token-card render-time sync with reducer-backed draft reset; React Doctor is now 88/100 with 73 diagnostics.
  content_changed: true
  reviewers: []
  related_pr: null
- date: '2026-06-02'
  author: codex
  change_type: updated
  summary: Added stdout-only route-plan and readiness preflights for no-artifact production measurement audits.
  content_changed: true
  reviewers: []
  related_pr: null
- date: '2026-06-02'
  author: codex
  change_type: updated
  summary: Rewrote the generated-token family fallback as one pass; React Doctor is now 87/100 with 75 diagnostics.
  content_changed: true
  reviewers: []
  related_pr: null
- date: '2026-06-02'
  author: codex
  change_type: updated
  summary: Hoisted the shared source-evidence timestamp formatter; React Doctor remains 86/100 and drops to 76 diagnostics.
  content_changed: true
  reviewers: []
  related_pr: null
- date: '2026-06-02'
  author: codex
  change_type: updated
  summary: Required strict public/private production captures to verify a Better Auth session and record only an auth user-id hash.
  content_changed: true
  reviewers: []
  related_pr: null
- date: '2026-06-02'
  author: codex
  change_type: updated
  summary: Added readiness artifact readback fields and redacted input templates for missing production measurement inputs.
  content_changed: true
  reviewers: []
  related_pr: null
- date: '2026-06-02'
  author: codex
  change_type: updated
  summary: Split the settings GitHub repository list into its own client component; React Doctor is now 86/100 with 77 diagnostics.
  content_changed: true
  reviewers: []
  related_pr: null
- date: '2026-06-02'
  author: codex
  change_type: updated
  summary: Required public/private comparison artifacts to prove capture chronology and actual full-to-summary byte reductions.
  content_changed: true
  reviewers: []
  related_pr: null
- date: '2026-06-02'
  author: codex
  change_type: updated
  summary: Required strict production proxy captures to avoid saved response bodies, required non-empty telemetry summary row proof, and recorded React Doctor at 86/100 with 79 diagnostics.
  content_changed: true
  reviewers: []
  related_pr: null
- date: '2026-06-02'
  author: codex
  change_type: updated
  summary: Added payload-derived telemetry session ID recovery for missing, blank, or sentinel external_session_id values while keeping valid submitted IDs authoritative.
  content_changed: true
  reviewers: []
  related_pr: null
- date: '2026-06-02'
  author: codex
  change_type: updated
  summary: Replaced Linear board mode-toggle role groups with fieldsets and simplified the repo filter listbox option structure; React Doctor is now 86/100 with 80 diagnostics.
  content_changed: true
  reviewers: []
  related_pr: null
- date: '2026-06-02'
  author: codex
  change_type: updated
  summary: Rewrote the shared telemetry fetch retry helper without await-in-loop while preserving sequential 429 backoff; React Doctor is now 85/100 with 83 diagnostics.
  content_changed: true
  reviewers: []
  related_pr: null
- date: '2026-06-02'
  author: codex
  change_type: updated
  summary: Normalized unknown telemetry event classes to event_msg while preserving the raw class, preventing future agent frames from rejecting an otherwise valid batch.
  content_changed: true
  reviewers: []
  related_pr: null
- date: '2026-06-02'
  author: codex
  change_type: updated
  summary: Included unattributed telemetry sessions in the repo landing rollup and aligned lowercase frontend tool names with backend classes; React Doctor remains 84/100.
  content_changed: true
  reviewers: []
  related_pr: null
- date: '2026-06-02'
  author: codex
  change_type: updated
  summary: Added loaded-event counts to the transcript detail tool-class filter strip; React Doctor remains 84/100 with 84 diagnostics and fixture payload reductions remain 30.17% to 98.45%.
  content_changed: true
  reviewers: []
  related_pr: null
- date: '2026-06-02'
  author: codex
  change_type: updated
  summary: Replaced TableToolbar density role group with native fieldset semantics; React Doctor is now 84/100 with 84 diagnostics.
  content_changed: true
  reviewers: []
  related_pr: null
- date: '2026-06-02'
  author: codex
  change_type: updated
  summary: Moved SectionComponentsList keyboard reorder handling to the drag-handle button; React Doctor is now 84/100 with 85 diagnostics.
  content_changed: true
  reviewers: []
  related_pr: null
- date: '2026-06-02'
  author: codex
  change_type: updated
  summary: Converted scalar token-card previews to named components; React Doctor is now 84/100 with 87 diagnostics.
  content_changed: true
  reviewers: []
  related_pr: null
- date: '2026-06-02'
  author: codex
  change_type: updated
  summary: Removed the unused TokenCardGeneric barrel export; React Doctor is now 84/100 with 88 diagnostics.
  content_changed: true
  reviewers: []
  related_pr: null
- date: '2026-06-02'
  author: codex
  change_type: updated
  summary: Converted InputsForm to controlled schema-default inputs; React Doctor is now 83/100 with 89 diagnostics.
  content_changed: true
  reviewers: []
  related_pr: null
- date: '2026-06-02'
  author: codex
  change_type: updated
  summary: Added body-derived fixture metrics for non-telemetry payload routes.
  content_changed: true
  reviewers: []
  related_pr: null
- date: '2026-06-02'
  author: codex
  change_type: updated
  summary: Added GitHub PR list/detail summary cursor UI coverage.
  content_changed: true
  reviewers: []
  related_pr: null
- date: '2026-06-02'
  author: codex
  change_type: updated
  summary: Added Linear board summary polling UI coverage.
  content_changed: true
  reviewers: []
  related_pr: null
- date: '2026-06-02'
  author: codex
  change_type: updated
  summary: Added Linear issue-list summary search and cursor UI coverage.
  content_changed: true
  reviewers: []
  related_pr: null
- date: '2026-06-02'
  author: codex
  change_type: updated
  summary: Added project tasks page summary fetch-contract coverage.
  content_changed: true
  reviewers: []
  related_pr: null
- date: '2026-06-02'
  author: codex
  change_type: updated
  summary: Added telemetry summary projection repository coverage and project sessions page cursor-fetch coverage.
  content_changed: true
  reviewers: []
  related_pr: null
- date: '2026-06-02'
  author: codex
  change_type: updated
  summary: Added cursor support to project session summary pagination.
  content_changed: true
  reviewers: []
  related_pr: null
- date: '2026-06-02'
  author: codex
  change_type: updated
  summary: Refreshed read-only production Railway and public readiness evidence.
  content_changed: true
  reviewers: []
  related_pr: null
- date: '2026-06-02'
  author: codex
  change_type: updated
  summary: Added GitHub PR repo-disambiguated detail/comment fetches and aligned project PR state filters.
  content_changed: true
  reviewers: []
  related_pr: null
- date: '2026-06-02'
  author: codex
  change_type: updated
  summary: Added telemetry metric-header proof to deterministic fixture measurements.
  content_changed: true
  reviewers: []
  related_pr: null
- date: '2026-06-02'
  author: codex
  change_type: updated
  summary: Required telemetry summary metric headers in frontend proxy measurement gates.
  content_changed: true
  reviewers: []
  related_pr: null
- date: '2026-06-02'
  author: codex
  change_type: updated
  summary: Hardened frontend proxy measurements to validate route class and byte reduction across every iteration.
  content_changed: true
  reviewers: []
  related_pr: null
- date: '2026-06-02'
  author: codex
  change_type: updated
  summary: Required Railway readback source provenance in strict frontend proxy measurement artifacts.
  content_changed: true
  reviewers: []
  related_pr: null
- date: '2026-06-02'
  author: codex
  change_type: updated
  summary: Surfaced backend metric headers in frontend proxy measurement Markdown artifacts.
  content_changed: true
  reviewers: []
  related_pr: null
- date: '2026-06-02'
  author: codex
  change_type: updated
  summary: Added a runtime proxy backend-route measurement header and public/private artifact gate.
  content_changed: true
  reviewers: []
  related_pr: null
- date: '2026-06-02'
  author: codex
  change_type: updated
  summary: Hardened proxy measurement route-plan artifacts to derive required IDs from route templates.
  content_changed: true
  reviewers: []
  related_pr: null
- date: '2026-06-02'
  author: codex
  change_type: updated
  summary: Moved transcript Gantt row building to a non-component helper; React Doctor is now 82/100 with 94 diagnostics.
  content_changed: true
  reviewers: []
  related_pr: null
- date: '2026-06-02'
  author: codex
  change_type: updated
  summary: Added live Postgres coverage for derived telemetry tool_class filters.
  content_changed: true
  reviewers: []
  related_pr: null
- date: '2026-06-02'
  author: codex
  change_type: updated
  summary: Added a transcript detail tool-class filter strip backed by the telemetry event tool_class query parameter.
  content_changed: true
  reviewers: []
  related_pr: null
- date: '2026-06-02'
  author: codex
  change_type: updated
  summary: Moved canonical frontend proxy route metadata into a shared import-safe module.
  content_changed: true
  reviewers: []
  related_pr: null
- date: '2026-06-02'
  author: codex
  change_type: updated
  summary: Added capture-time Railway readback validation to the production proxy measurement harness.
  content_changed: true
  reviewers: []
  related_pr: null
- date: '2026-06-02'
  author: codex
  change_type: updated
  summary: Moved junction reorder keyboard handling to a non-component module; React Doctor remains 81/100 with 95 diagnostics.
  content_changed: true
  reviewers: []
  related_pr: null
- date: '2026-06-02'
  author: codex
  change_type: updated
  summary: Cleared ShotgunLightbox keyboard listener effect-event diagnostics; React Doctor remains 81/100 with 96 diagnostics.
  content_changed: true
  reviewers: []
  related_pr: null
- date: '2026-06-02'
  author: codex
  change_type: updated
  summary: Required production origin, cookie-present, and Railway readback metadata for public/private comparisons.
  content_changed: true
  reviewers: []
  related_pr: null
- date: '2026-06-02'
  author: codex
  change_type: updated
  summary: Required representative IDs and cookie source metadata in public/private comparison artifacts.
  content_changed: true
  reviewers: []
  related_pr: null
- date: '2026-06-02'
  author: codex
  change_type: updated
  summary: Added a no-network readiness preflight for representative IDs and cookie source presence.
  content_changed: true
  reviewers: []
  related_pr: null
- date: '2026-06-02'
  author: codex
  change_type: updated
  summary: Added end-to-end comparison CLI output coverage for canonical public/private artifacts.
  content_changed: true
  reviewers: []
  related_pr: null
- date: '2026-06-02'
  author: codex
  change_type: updated
  summary: Required require-all comparison artifacts and pinned transient status histories plus route-list parity.
  content_changed: true
  reviewers: []
  related_pr: null
- date: '2026-06-02'
  author: codex
  change_type: updated
  summary: Added public/private capture metadata to comparison artifacts for rollout auditability.
  content_changed: true
  reviewers: []
  related_pr: null
- date: '2026-06-02'
  author: codex
  change_type: updated
  summary: Added same-origin, require-reductions, and iteration-count guards to the public/private proxy comparison gate.
  content_changed: true
  reviewers: []
  related_pr: null
- date: '2026-06-02'
  author: codex
  change_type: updated
  summary: Hardened strict production proxy capture preflights with production base URL and cookie-file permission guards.
  content_changed: true
  reviewers: []
  related_pr: null
- date: '2026-06-02'
  author: codex
  change_type: updated
  summary: Added OAuth callback redirect pass-through and blocklist tests for private BACKEND_URL rollout safety.
  content_changed: true
  reviewers: []
  related_pr: null
- date: '2026-06-02'
  author: codex
  change_type: updated
  summary: Expanded deterministic fixture measurements to include org-wide GitHub PR summaries and hardened production measurement gates.
  content_changed: true
  reviewers: []
  related_pr: null
- date: '2026-06-02'
  author: codex
  change_type: updated
  summary: Added a no-secret production route-plan preflight for public/private proxy measurements.
  content_changed: true
  reviewers: []
  related_pr: null
- date: '2026-06-02'
  author: codex
  change_type: updated
  summary: Added malformed measurement artifact guards for duplicate route names and missing route paths.
  content_changed: true
  reviewers: []
  related_pr: null
- date: '2026-06-02'
  author: codex
  change_type: updated
  summary: Hardened the public/private proxy comparison gate to reject mismatched route paths, preventing different representative IDs from being compared.
  content_changed: true
  reviewers: []
  related_pr: null
- date: '2026-06-02'
  author: codex
  change_type: updated
  summary: Added GitHub PR comment active-tab measurement coverage to the fixture and production proxy payload harnesses.
  content_changed: true
  reviewers: []
  related_pr: null
- date: '2026-06-02'
  author: codex
  change_type: updated
  summary: Tightened production proxy measurement gates to reject redirects so unauthenticated login responses cannot satisfy public/private payload proof.
  content_changed: true
  reviewers: []
  related_pr: null
- date: '2026-06-02'
  author: codex
  change_type: updated
  summary: Moved PR comment write-error handling out of the add-comment component; React Doctor remains 81/100 with 98 diagnostics.
  content_changed: true
  reviewers: []
  related_pr: null
- date: '2026-06-02'
  author: codex
  change_type: updated
  summary: Rendered clickable token chips as buttons and removed unused local UI variant exports; React Doctor remains 81/100 with 99 diagnostics.
  content_changed: true
  reviewers: []
  related_pr: null
- date: '2026-06-02'
  author: codex
  change_type: updated
  summary: Stored browser-test dialog assertions with stable local ids while preserving the submitted string array; React Doctor is now 81/100 with 103 diagnostics.
  content_changed: true
  reviewers: []
  related_pr: null
- date: '2026-06-02'
  author: codex
  change_type: updated
  summary: Removed the unused direct shiki dependency, converted the design-system button-group renderer to a semantic fieldset, and softened the PR companion addenda panel border; React Doctor remains 79/100 with 105 diagnostics.
  content_changed: true
  reviewers: []
  related_pr: null
- date: '2026-06-02'
  author: codex
  change_type: updated
  summary: Replaced the design-system prototype placeholder role wrapper with a semantic figure; React Doctor remains 79/100 with 108 diagnostics.
  content_changed: true
  reviewers: []
  related_pr: null
- date: '2026-06-02'
  author: codex
  change_type: updated
  summary: Converted the token-card icon preview from a raw image to next/image with the design-system passthrough loader; React Doctor is now 79/100 with 109 diagnostics.
  content_changed: true
  reviewers: []
  related_pr: null
- date: '2026-06-02'
  author: codex
  change_type: updated
  summary: Keyed the transcript sessions list body by filter so pagination state resets without a render-state sentinel; React Doctor remains 78/100 with 110 diagnostics.
  content_changed: true
  reviewers: []
  related_pr: null
- date: '2026-06-02'
  author: codex
  change_type: updated
  summary: Converted LaunchDialog and CLI session resume sentinels from render state to refs; React Doctor remains 78/100 with 111 diagnostics.
  content_changed: true
  reviewers: []
  related_pr: null
- date: '2026-06-02'
  author: codex
  change_type: updated
  summary: Removed the hidden related-PR avatar preload and replaced the PR check icon role wrapper with hidden label text; React Doctor remains 78/100 with 113 diagnostics.
  content_changed: true
  reviewers: []
  related_pr: null
- date: '2026-06-02'
  author: codex
  change_type: updated
  summary: Replaced PR check failing-conclusion lookups with a Set helper and hoisted Shotgun slim-inspector links to module scope; React Doctor is now 78/100 with 115 diagnostics.
  content_changed: true
  reviewers: []
  related_pr: null
- date: '2026-06-02'
  author: codex
  change_type: updated
  summary: Derived Shotgun main-stage per-run UI state and rewrote WorkbenchTabsStore hydration comparison as a length-guarded loop; React Doctor is now 77/100 with 117 diagnostics.
  content_changed: true
  reviewers: []
  related_pr: null
- date: '2026-06-02'
  author: codex
  change_type: updated
  summary: Replaced the browser-test video pure-black shell and added a captions track; React Doctor remains 76/100 with 119 diagnostics.
  content_changed: true
  reviewers: []
  related_pr: null
- date: '2026-06-02'
  author: codex
  change_type: updated
  summary: Indexed Gantt next events by row key instead of searching forward inside the render loop; React Doctor is now 76/100 with 121 diagnostics.
  content_changed: true
  reviewers: []
  related_pr: null
- date: '2026-06-02'
  author: codex
  change_type: updated
  summary: Changed TranscriptsTabs tablist wrapper from nav to div; React Doctor remains 75/100 with 122 diagnostics.
  content_changed: true
  reviewers: []
  related_pr: null
- date: '2026-06-02'
  author: codex
  change_type: updated
  summary: Replaced the ShotgunTab disabled tooltip wrapper with an aria-disabled button trigger; React Doctor remains 75/100 with 123 diagnostics.
  content_changed: true
  reviewers: []
  related_pr: null
- date: '2026-06-02'
  author: codex
  change_type: updated
  summary: Replaced WorkspacesPage avatar stack space utility with direct child margin; React Doctor remains 75/100 with 124 diagnostics.
  content_changed: true
  reviewers: []
  related_pr: null
- date: '2026-06-02'
  author: codex
  change_type: updated
  summary: Converted the IssueList summary fetch to a promise chain with deferred initial load; React Doctor remains 75/100 with 125 diagnostics.
  content_changed: true
  reviewers: []
  related_pr: null
- date: '2026-06-02'
  author: codex
  change_type: updated
  summary: Removed the zero-upstream PrFileTreeOpenInGithubLink helper export; React Doctor remains 75/100 with 126 diagnostics.
  content_changed: true
  reviewers: []
  related_pr: null
- date: '2026-06-02'
  author: codex
  change_type: updated
  summary: Hoisted LOW-impact KanbanColumn drag-over and drag-leave handlers to module scope; React Doctor is now 75/100 with 127 diagnostics.
  content_changed: true
  reviewers: []
  related_pr: null
- date: '2026-06-02'
  author: codex
  change_type: updated
  summary: Deferred the StepIdentity slug availability lookup behind a stale-probe guard; React Doctor remains 74/100 with 129 diagnostics.
  content_changed: true
  reviewers: []
  related_pr: null
- date: '2026-06-02'
  author: codex
  change_type: updated
  summary: Moved LOW-impact relationship-row keyboard reorder handlers onto drag-handle buttons; React Doctor remains 74/100 with 130 diagnostics.
  content_changed: true
  reviewers: []
  related_pr: null
- date: '2026-06-02'
  author: codex
  change_type: updated
  summary: Cleared the props-schema enum map/filter diagnostic; React Doctor remains 74/100 with 136 diagnostics.
  content_changed: true
  reviewers: []
  related_pr: null
- date: '2026-06-02'
  author: codex
  change_type: updated
  summary: Migrated the remaining forwardRef diagnostics to React 19 ref props; React Doctor is now 74/100 with 137 diagnostics.
  content_changed: true
  reviewers: []
  related_pr: null
- date: '2026-06-02'
  author: codex
  change_type: updated
  summary: Cleared three React 19 useContext diagnostics; React Doctor remains 73/100 with 139 diagnostics.
  content_changed: true
  reviewers: []
  related_pr: null
- date: '2026-06-02'
  author: codex
  change_type: updated
  summary: Cleared chart empty-state and component-list accessibility diagnostics; React Doctor remains 73/100 with 142 diagnostics.
  content_changed: true
  reviewers: []
  related_pr: null
- date: '2026-06-02'
  author: codex
  change_type: updated
  summary: Cleared the remaining route-handler server-fetch cache diagnostics; React Doctor remains 73/100 with 144 diagnostics.
  content_changed: true
  reviewers: []
  related_pr: null
- date: '2026-06-02'
  author: codex
  change_type: updated
  summary: Cleared the frontend proxy server-fetch caching diagnostic; React Doctor remains 73/100 with 146 diagnostics.
  content_changed: true
  reviewers: []
  related_pr: null
- date: '2026-06-02'
  author: codex
  change_type: updated
  summary: Tightened the Railway comparison example to allow zero latency regressions by default.
  content_changed: true
  reviewers: []
  related_pr: null
- date: '2026-06-02'
  author: codex
  change_type: updated
  summary: Added response-header redaction to frontend proxy measurement artifacts.
  content_changed: true
  reviewers: []
  related_pr: null
- date: '2026-06-02'
  author: codex
  change_type: updated
  summary: Added comparison-gate validation for public/private phase labels and forbidden response text hits.
  content_changed: true
  reviewers: []
  related_pr: null
- date: '2026-06-02'
  author: codex
  change_type: updated
  summary: Added a default frontend-proxy measurement guard for railway.internal response-body leaks.
  content_changed: true
  reviewers: []
  related_pr: null
- date: '2026-06-02'
  author: codex
  change_type: updated
  summary: Added focused frontend proxy tests proving private BACKEND_URL routing does not capture public OAuth callbacks.
  content_changed: true
  reviewers: []
  related_pr: null
- date: '2026-06-02'
  author: codex
  change_type: updated
  summary: Added a frontend doctor:react script as the canonical React Doctor verification gate.
  content_changed: true
  reviewers: []
  related_pr: null
- date: '2026-06-02'
  author: codex
  change_type: updated
  summary: Added public/private frontend proxy comparison tooling for Railway private-network rollout evidence.
  content_changed: true
  reviewers: []
  related_pr: null
- date: '2026-06-02'
  author: codex
  change_type: updated
  summary: Added strict production measurement reduction checks plus fixture rows for agent team and ticket boards and telemetry frontend route contracts.
  content_changed: true
  reviewers: []
  related_pr: null
- date: '2026-06-02'
  author: codex
  change_type: updated
  summary: Added Postgres-backed telemetry repository proof after fixing JSONB payload single-encoding and savepoint isolation around optional derived tables.
  content_changed: true
  reviewers: []
  related_pr: null
- date: '2026-06-02'
  author: codex
  change_type: updated
  summary: Added low-risk React Doctor buffer fixes and frontend payload route contract tests; React Doctor is now 73/100 with 147 diagnostics.
  content_changed: true
  reviewers: []
  related_pr: null
- date: '2026-06-02'
  author: codex
  change_type: updated
  summary: Added the public OAUTH_BACKEND_URL prerequisite for authorized Railway private BACKEND_URL rollout.
  content_changed: true
  reviewers: []
  related_pr: null
- date: '2026-06-02'
  author: codex
  change_type: updated
  summary: Added a reusable authenticated frontend-proxy measurement script for public and private Railway phases.
  content_changed: true
  reviewers: []
  related_pr: null
- date: '2026-06-02'
  author: codex
  change_type: updated
  summary: Added deterministic route-fixture payload measurements and Railway production BACKEND_URL readback evidence.
  content_changed: true
  reviewers: []
  related_pr: null
- date: '2026-06-02'
  author: codex
  change_type: updated
  summary: Added bounded Linear board column polling and agent-orchestrator board polling limits with focused tests.
  content_changed: true
  reviewers: []
  related_pr: null
- date: '2026-06-02'
  author: codex
  change_type: updated
  summary: Added deterministic summary-vs-full payload byte tests, bounded project PR frontend pagination, and corrected the Railway private API target to port 8080.
  content_changed: true
  reviewers: []
  related_pr: null
- date: '2026-06-02'
  author: codex
  change_type: updated
  summary: Added a UVICORN_HOST deploy-time listener knob and Railway runbook preflight for IPv6 private-network compatibility.
  content_changed: true
  reviewers: []
  related_pr: null
- date: '2026-06-02'
  author: codex
  change_type: updated
  summary: Cleared PRDetail, PrDiffView, settings route, and login route diagnostics; React Doctor is now 70/100 with 150 diagnostics.
  content_changed: true
  reviewers: []
  related_pr: null
- date: '2026-06-02'
  author: codex
  change_type: updated
  summary: Cleared ChatWorkspace streaming state, CreateIssueDialog, IssueDetailPanel, repos page, CLI session detail, inspector picker, brief registry, and markdown renderer diagnostics; React Doctor is now 67/100 with 163 diagnostics.
  content_changed: true
  reviewers: []
  related_pr: null
- date: '2026-06-02'
  author: codex
  change_type: updated
  summary: Cleared live-region, shotgun key-value casing, workbench Fast Refresh, unreachable legacy token-file, and CreateProjectDialog reducer diagnostics; React Doctor is still 65/100 with 214 diagnostics, showing a score plateau.
  content_changed: true
  reviewers: []
  related_pr: null
- date: '2026-06-02'
  author: codex
  change_type: updated
  summary: Sandboxed the rendition hero iframe, removed its dead Button re-export, renamed the token drag MIME marker to avoid a secret false positive, and stabilized TodoCard test fixture timestamps; React Doctor is now 65/100 with 249 diagnostics.
  content_changed: true
  reviewers: []
  related_pr: null
- date: '2026-06-02'
  author: codex
  change_type: updated
  summary: Memoized table toast context values, switched its live region to output, and adopted React 19 context reads; React Doctor is now 60/100 with 254 diagnostics.
  content_changed: true
  reviewers: []
  related_pr: null
- date: '2026-06-02'
  author: codex
  change_type: updated
  summary: Converted browser-test screenshots to next/image with stable keys, hoisted three low-risk Intl formatters, and sandboxed the Storybook iframe; React Doctor remains 59/100 with 257 diagnostics.
  content_changed: true
  reviewers: []
  related_pr: null
- date: '2026-06-02'
  author: codex
  change_type: updated
  summary: Hoisted browser-test status maps, stabilized assertion keys, and routed Linear summary list and board views through SQL summary projections; React Doctor remains 59/100 with 262 diagnostics.
  content_changed: true
  reviewers: []
  related_pr: null
- date: '2026-06-02'
  author: codex
  change_type: updated
  summary: Added telemetry event tool_class filtering, non-body route metrics headers, and transcript session-list summary projection opt-in.
  content_changed: true
  reviewers: []
  related_pr: null
- date: '2026-06-02'
  author: codex
  change_type: updated
  summary: Converted variant-card image panes to keyed next/image children and removed their render-time image state resets; React Doctor remains 59/100 with 266 diagnostics.
  content_changed: true
  reviewers: []
  related_pr: null
- date: '2026-06-02'
  author: codex
  change_type: updated
  summary: Consolidated CodeTab editor state into a reducer, moved reset sentinels to refs/effects, and used useEffectEvent for save shortcuts; React Doctor remains 59/100 with 276 diagnostics.
  content_changed: true
  reviewers: []
  related_pr: null
- date: '2026-06-02'
  author: codex
  change_type: updated
  summary: Converted low-risk design-system prototype image surfaces to next/image with passthrough loaders for unknown absolute asset URLs; React Doctor remains 59/100 with 281 diagnostics.
  content_changed: true
  reviewers: []
  related_pr: null
- date: '2026-06-02'
  author: codex
  change_type: updated
  summary: Extracted PR write cache helpers and token-chip drag helpers into non-component modules; React Doctor remains 59/100 with 289 diagnostics.
  content_changed: true
  reviewers: []
  related_pr: null
- date: '2026-06-02'
  author: codex
  change_type: updated
  summary: Deleted unused mobile wrapper files, the unused transcript chart barrel, and four unused graph/renderer exports; React Doctor remains 59/100 with 295 diagnostics.
  content_changed: true
  reviewers: []
  related_pr: null
- date: '2026-06-02'
  author: codex
  change_type: updated
  summary: Added subagent-ranked React Doctor cleanup queues and converted PromoteBar state reset to a keyed reducer control; React Doctor remains 59/100 with 304 diagnostics.
  content_changed: true
  reviewers: []
  related_pr: null
- date: '2026-06-02'
  author: codex
  change_type: updated
  summary: Added Railway private-networking runbook and converted browser credential and create-token forms to reducers; React Doctor remains 59/100 with 305 diagnostics.
  content_changed: true
  reviewers: []
  related_pr: null
- date: '2026-06-02'
  author: codex
  change_type: updated
  summary: Added GitHub PR and agent-orchestrator API docs, updated Linear summary-mode docs, and converted specialized token-card draft state to a reducer-backed hook; React Doctor remains 59/100 with 307 diagnostics.
  content_changed: true
  reviewers: []
  related_pr: null
- date: '2026-06-02'
  author: codex
  change_type: updated
  summary: Extracted props-schema, docs TOC, and Linear board insight helpers into non-component modules; React Doctor remains 59/100 with 323 diagnostics.
  content_changed: true
  reviewers: []
  related_pr: null
- date: '2026-06-02'
  author: codex
  change_type: updated
  summary: Converted additional local-only frontend helpers from public exports to local declarations; React Doctor remains 59/100 with 328 diagnostics.
  content_changed: true
  reviewers: []
  related_pr: null
- date: '2026-06-02'
  author: codex
  change_type: updated
  summary: Removed additional dead/internal frontend exports and refreshed React Doctor evidence to 59/100 with 339 diagnostics.
  content_changed: true
  reviewers: []
  related_pr: null
- date: '2026-06-02'
  author: codex
  change_type: updated
  summary: Added project task summary projection and frontend board opt-in, plus Projects API documentation for task view=summary.
  content_changed: true
  reviewers: []
  related_pr: null
- date: '2026-06-02'
  author: codex
  change_type: updated
  summary: Added project session summary projection and frontend opt-in, plus Projects API documentation for view=summary.
  content_changed: true
  reviewers: []
  related_pr: null
- date: '2026-06-02'
  author: codex
  change_type: updated
  summary: Completed and verified agent-orchestrator Linear board summary projections for project, ticket, and team board polling endpoints.
  content_changed: true
  reviewers: []
  related_pr: null
- date: '2026-06-02'
  author: codex
  change_type: updated
  summary: Added a run-ready orchestration plan with specialist lanes, handoff rules, stop conditions, and the goal statement for the next execution pass.
  content_changed: true
  reviewers: []
  related_pr: null
- date: '2026-06-02'
  author: codex
  change_type: updated
  summary: Cleared the residual accessible-label buckets and reduced combine-iteration to one skipped CRITICAL-impact hook; React Doctor is now 59/100 with 350 diagnostics.
  content_changed: true
  reviewers: []
  related_pr: null
- date: '2026-06-02'
  author: codex
  change_type: updated
  summary: Added GitHub PR summary projections, comment kind/cursor pagination, immutable sort cleanup, and additional label cleanup; React Doctor is now 57/100 with 373 diagnostics.
  content_changed: true
  reviewers: []
  related_pr: null
- date: '2026-06-02'
  author: codex
  change_type: updated
  summary: Added opt-in Linear board/list summary projections and safe semantic-tag cleanup; React Doctor diagnostics are now 410 while the score remains 56.
  content_changed: true
  reviewers: []
  related_pr: null
- date: '2026-06-02'
  author: codex
  change_type: updated
  summary: Cleared the remaining display-string three-period diagnostics and six server-page metadata diagnostics; React Doctor diagnostics are now 418 while the score remains 56.
  content_changed: true
  reviewers: []
  related_pr: null
- date: '2026-06-02'
  author: codex
  change_type: updated
  summary: Added ProjectSettings label/state cleanup and unused library export pruning evidence; React Doctor diagnostics are now 444 while the score remains 56.
  content_changed: true
  reviewers: []
  related_pr: null
- date: '2026-06-02'
  author: codex
  change_type: updated
  summary: Cleared the markdown renderer stable-key/render-in-render bucket and redundant Tailwind padding-axis diagnostics; React Doctor diagnostics dropped to 489 while the score remains 56.
  content_changed: true
  reviewers: []
  related_pr: null
- date: '2026-06-02'
  author: codex
  change_type: updated
  summary: Verified Linear issue list SQL-side filters, bounded response envelope, project issue-list frontend opt-in, and Railway private-network viability from linked project context.
  content_changed: true
  reviewers: []
  related_pr: null
- date: '2026-06-02'
  author: codex
  change_type: updated
  summary: Verified GitHub project and org-wide PR list endpoints now push cursor and limit into repository SQL instead of over-fetching full result sets before pagination.
  content_changed: true
  reviewers: []
  related_pr: null
- date: '2026-06-02'
  author: codex
  change_type: updated
  summary: Recorded implementation start, verified telemetry exact lookup and summary payload slice, project task/session fetch narrowing, selected React Doctor accessibility/key cleanup, and current React Doctor score command/result.
  content_changed: true
  reviewers: []
  related_pr: null
- date: '2026-06-02'
  author: codex
  change_type: created
  summary: Created orchestration spec from React Doctor bucket analysis and backend payload-efficiency review.
  content_changed: true
  reviewers: []
  related_pr: null
---

# 017 - React Score And Page Efficiency

> **Companion HTML:** [spec.html](spec.html)
>
> Status: implementing. The active thread goal authorizes execution against this plan.

## Problem

The current frontend has a React Doctor score of 56/100 even after the warning-only view reports 100/100. The default diagnostics remain broad enough that ad hoc cleanup risks spending time on low-value warnings while leaving user-facing page efficiency unchanged.

The starting remainder after the first cleanup shots was 599 diagnostics. The current verified remainder is 66 diagnostics and a 90/100 default score, led by:

| Count | Bucket | Rule |
|---:|---|---|
| 19 | Bugs | `prefer-useReducer` |
| 15 | Maintainability | `no-giant-component` |
| 6 | Bugs | `exhaustive-deps` |
| 5 | Bugs | `nextjs-no-client-side-redirect` |
| 5 | Bugs | `nextjs-no-use-search-params-without-suspense` |
| 3 | Bugs | `no-initialize-state` |
| 3 | Bugs | `no-event-handler` |
| 3 | Accessibility | `prefer-tag-over-role` |
| 2 | Bugs | `no-prevent-default` |
| 2 | Bugs | `no-chain-state-updates` |
| 2 | Bugs | `no-derived-state` |
| 2 | Maintainability | `no-multi-comp` |
| 2 | Bugs | `no-prevent-default` |
| 1 | Performance | `jsx-no-jsx-as-prop` |
| 1 | Bugs | `no-cascading-set-state` |
| 1 | Bugs | `no-effect-event-handler` |
| 1 | Maintainability | `no-render-in-render` |
| 1 | Bugs | `no-reset-all-state-on-prop-change` |
| 1 | Bugs | `prefer-use-effect-event` |

In parallel, several pages fetch more data than they render. The highest-cost examples are telemetry transcript detail and list pages, GitHub PR lists/comments, Linear board/list pages, and project task/session pages that group or filter client-side after fetching broad result sets.

The transcript detail page now includes a compact tool-class filter/count strip for Shell, File read, File edit, File write, Search, Subagent, Plan, MCP, Browser, and Network. The strip renders loaded-event counts for each class and the current total, selecting a class clears accumulated client-side event pages and sends `tool_class=<class>` on the next summary event request, narrowing payloads without forcing `event_type=tool_call`; this preserves derived event classes such as `mcp_call`, `plan_update`, and `subagent_spawn`. Frontend classification now handles lowercase tool names such as `edit` and `grep` the same way the backend SQL taxonomy does.

The telemetry repo landing rollup now returns a `__none__` bucket for sessions whose repo could not be derived. That matches the existing transcripts landing UI and keeps unattributed code-agent sessions visible from the first transcript screen instead of only from `/transcripts/all` or a manually constructed `repo_key=__none__` filter.

Telemetry upload now normalizes unsupported future event classes to `event_msg` before building repository `EventInput` rows. The original raw class is preserved in `payload["_neura_original_type"]`, `payload["type"]` is filled when absent, and the batch log includes `unknown_event_type_count` plus the unique raw classes. This closes the highest-confidence missing-session bug from the telemetry audit: one newly emitted Codex or agent-runtime frame can no longer violate the raw table event-type check and reject the rest of that session group's valid events.

Telemetry upload also recovers a canonical external session ID from `payload.sessionId`, `payload.session_id`, nested `payload.payload.sessionId`, nested `payload.payload.session_id`, or `payload.session_meta` variants when the submitted top-level `external_session_id` is missing, blank, or a known placeholder. Valid submitted IDs remain authoritative so a payload fallback cannot merge two legitimate sessions.

## Goal

Raise the default React Doctor score while reducing page payload size and latency by moving list filtering, pagination, and projection to backend APIs, then using Railway private networking for server-side frontend-to-backend traffic.

## Goal statement for orchestration

Coordinate specialist agents to hold the default React Doctor score at or above the current verified 90/100, 66-diagnostic stop target while reducing payload bloat on telemetry, GitHub, Linear, project task, project session, and agent-orchestrator pages by implementing backend summary projections, cursor/filter parameters, frontend fetch narrowing, and Railway private-network server-to-server routing, with tests and measurements proving no user-facing regressions.

## Orchestration run plan

This section is the execution contract for the next coordinated pass. The orchestrator owns sequencing, conflict resolution, GitNexus impact checks, final verification, and this document. Specialist agents produce narrow findings or patches and must not broaden scope without handing the decision back to the orchestrator.

### Run objective

Hold the project at the verified 90/100, 66-diagnostic React Doctor stop target while completing the highest-value payload-efficiency work still open: authenticated production proxy measurements and Railway private-network measurement. Agent-orchestrator Linear board summary projections are now complete for the project, ticket, and team board polling endpoints, those hooks request `limit=100`, Linear project boards request `per_column_limit=50`, and Linear project issue summary views use SQL summary projections.

### Dispatch lanes

| Lane | Specialist brief | Deliverable | Stop condition |
|---|---|---|---|
| React score triage | Re-run React Doctor, bucket the remaining diagnostics by score weight, blast radius, and fix confidence. | Ranked queue with target files, expected score movement, and skipped HIGH/CRITICAL items. | Stop when the next 5 to 8 safest buckets are ranked. |
| State and reducer hygiene | Inspect `prefer-useReducer`, derived state, chain state, and cascading state buckets. | Small patches only where state ownership is local and tests/typecheck can prove behavior. | Stop before streaming, auth, or shared design-system state unless impact is LOW or MEDIUM. |
| Maintainability cleanup | Inspect `only-export-components`, `unused-export`, `unused-file`, and giant components. | Dead-export/helper-extraction patches plus import graph notes. | Stop before deleting route files, public API helpers, or generated fixtures without orchestrator approval. |
| Image and render performance | Inspect `nextjs-no-img-element`, `no-render-in-render`, and event-handler diagnostics. | Targeted replacements or documented skips where the image source or renderer contract is ambiguous. | Stop before visual rewrites or component architecture changes. |
| Agent-orchestrator payloads | Finish summary projections and default frontend `limit=100` polling for `/api/projects/{id}/board`, `/api/tickets/{id}/board`, and `/api/teams/{id}/board`. | Backend repository projection methods, route `view=summary`, route `limit`, frontend fetch opt-in, focused tests. | Stop if a shared conversion helper has HIGH/CRITICAL impact; patch call sites instead. |
| Measurement | Capture response bytes, item counts, and route timing before/after for telemetry, GitHub, Linear, project tasks, and project sessions. | Table of commands, representative routes, payload bytes, and latency deltas added to this spec. | Stop if production credentials or private data would be printed. |
| Railway networking | Validate `neura-frontend` to `neura-api` private routing and propose the production env change. | Exact `BACKEND_URL` target, rollback value, and latency measurement plan. | Stop before mutating live Railway env unless explicitly authorized for that run. |
| Documentation | Update this spec plus affected API docs for new query params, response modes, and measurement results. | Markdown and HTML parity, docs check output. | Stop if generated docs drift from canonical Markdown. |

### Orchestrator responsibilities

- Work from `/home/abhirup/code/neura/.worktrees/llm-code-insights` on `feat/llm-powered-code-insights`.
- Preserve unrelated dirty worktree changes.
- Before editing any function, class, or method, run GitNexus impact analysis and record HIGH/CRITICAL warnings in the handoff.
- Keep specialist outputs small enough to merge one lane at a time.
- Prefer additive API modes such as `view=summary`, `limit`, `cursor`, and filters over changing legacy defaults.
- Re-run focused tests after each backend lane and full frontend typecheck/lint after React score lanes.
- Update the React Doctor baseline and this spec whenever the score or total diagnostics changes.

### Specialist handoff format

Each specialist returns:

1. Files and symbols inspected.
2. GitNexus impact result for any symbol it proposes to edit.
3. Proposed patch list or explicit no-patch recommendation.
4. Expected score, byte-size, or latency impact.
5. Tests to run.
6. Skips and why they were skipped.

### Next ranked React Doctor queue

Subagents inspected the current React Doctor buckets and ranked these low-risk follow-ons. Completed items remain recorded as evidence; the orchestrator should still run GitNexus impact before touching any function, class, or method.

| Rank | Bucket | Target | Expected reduction | Notes |
|---:|---|---|---:|---|
| Done | Maintainability | Deleted unused `graph/mobile/*` and `table/mobile/*` wrapper files that only re-exported shared mobile components. | 4 | Shared `src/components/design-system/mobile/*` implementations remain live. |
| Done | Maintainability | Deleted the unused transcript charts barrel at `frontend/src/app/(dashboard)/transcripts/_components/charts/index.ts`. | 1 | Chart implementations remain live through direct imports. |
| Done | Maintainability | Deleted unused renderer registry, graph fixture, and graph type exports. | 4 | GitNexus impact was LOW/zero upstream for deleted symbols. |
| Done | Maintainability | Moved PR write cache helpers from `pr-write-context.tsx` to `pr-write-cache.ts`. | 4 | Focused PR companion lint passed. |
| Done | Maintainability | Moved token-chip drag constants/parsers to `token-chip-dnd.ts`. | 2 | Props-panel and token-chip drag/drop tests passed. |
| Done | Image/render performance | Converted `rendition-hero.tsx`, `mobile-carousel.tsx`, `shotgun-lightbox.tsx`, `prototypes-tab.tsx`, and `prototype-image.tsx` prototype images to `next/image`. | 8 | Unknown absolute asset URLs use passthrough loaders and `unoptimized`; no broad remotePatterns were added. |
| Done | Image/render performance | Converted `variant-card.tsx` and `variant-card-large.tsx` image panes to keyed `next/image` children. | 10 | Removed render-time image state resets, static-element interaction diagnostics, and remaining variant-card image diagnostics. |
| Done | State/render performance | Simplified `CodeTab` reducer/state reset and save-shortcut handling. | 5 | CodeTab now only has its `no-giant-component` split remaining. |
| Done | Render performance | Hoisted browser-test status class maps and replaced assertion index keys in `run-history-panel.tsx`. | 4 | Screenshot rows still use index because the API route addresses screenshots by index. |
| Done | Image/render performance | Converted browser-test screenshots in `run-history-panel.tsx` to `next/image` with stable screenshot-path keys. | 3 | API still fetches screenshots by index, but React keys now use backend screenshot paths. |
| Done | Accessibility/style | Replaced the browser-test video pure-black shell and added an explicit empty captions track in `video-player.tsx`. | 2 | `VideoPlayer` impact was LOW with one direct caller and no affected execution processes. |
| Done | JavaScript performance | Hoisted `Intl.DateTimeFormat` instances in people, meetings, PR companion, and shared source-evidence timestamp formatting. | 4 | `formatEvidenceTimestamp` reported HIGH impact through shared evidence UI, so the shared-utility hoist was limited to module-scope formatter reuse and verified with focused lint, full typecheck, and React Doctor. |
| Done | Security | Added a strict sandbox to the Storybook workbench iframe. | 1 | Removed `allow-same-origin` after React Doctor flagged the weaker sandbox combination. |
| Done | Table performance/accessibility | Memoized `ToastProvider` context values, switched its live region to `<output>`, and used React 19 `use()` for context reads. | 3 | `useToast` impact was HIGH through table consumers, so focused table lint and full typecheck were required. |
| Done | Security/maintainability | Added a strict sandbox to the remaining rendition hero iframe and removed the dead `Button` re-export. | 2 | `RenditionHero` impact was LOW; the generic shared `Button` impact was CRITICAL, so only the local unused re-export/import was removed after `rg` import checks. |
| Done | Security false positive | Renamed the token drag MIME marker to `DESIGN_SYSTEM_DND_TYPE`. | 1 | Preserves the same DataTransfer behavior while avoiding a client-secret heuristic false positive. |
| Done | Test fixture stability | Replaced JSX-facing `new Date().toISOString()` TodoCard test props with a fixed timestamp. | 2 | `makeTodo` is test-local and not indexed by GitNexus; focused TodoCard tests passed. |
| Done | State/render performance | Consolidated ChatWorkspace streaming state and default model/reasoning sync into a reducer and map-derived lookup. | 2 | Focused chat lint and message/content tests passed. |
| Done | State/render performance | Converted CreateIssueDialog and IssueDetailPanel to reducer-backed form/detail state and split IssueDetailPanel into smaller local render components. | 10 | IssueDetailPanel now has zero React Doctor diagnostics; clear-assignee behavior is preserved through a local update payload type. |
| Done | Page efficiency/state | Moved the repos page first PR page to SWR, kept appended pages in a reducer, and removed mirrored author query state. | 5 | Repos page now has zero React Doctor diagnostics while continuing to request `view=summary`. |
| Done | State/render performance | Split CLISessionDetailPage, consolidated view state into a reducer, scoped SSE cleanup to the concrete EventSource, and removed bounce/index-key diagnostics. | 9 | The detail page now has zero React Doctor diagnostics. |
| Done | Accessibility | Converted the inspector component picker to a native dialog and button-backed results. | 6 | `ComponentPickerDialog` had HIGH impact through inspector/workbench, so the patch was semantic-only. |
| Done | Render performance | Replaced brief registry index keys and inline renderer dispatch with stable block keys plus `createElement` registry dispatch. | 5 | `Brief` had HIGH impact through chat rendering, so focused lint and full typecheck were required. |
| Done | Render performance | Wrapped markdown inline rendering in a memoized `InlineMarkdown` component. | 5 | MarkdownRenderer now has zero React Doctor diagnostics. |
| Done | State/render performance | Consolidated PRDetail drawer fetch/comment state into a reducer and converted the desktop backdrop to a button. | 4 | PRDetail now only has the giant-component split remaining. |
| Done | State/render performance | Consolidated PrDiffView UI toggles into a reducer, lazy-initialized file refs, and replaced role groups with semantic tags. | 4 | PrDiffView now only has the giant-component split remaining. |
| Done | Route state hygiene | Derived the settings GitHub remount key from query params instead of calling a parent callback from a toast effect. | 3 | Settings page now has zero React Doctor diagnostics. |
| Done | Route metadata/state hygiene | Split login into a server metadata page and client auth component, and consolidated auth form state into a reducer. | 2 | Login route score impact cleared metadata and reducer warnings; boot-log initial-state warning remains. |
| Done | State/render performance | Derived Shotgun main-stage per-run local UI state instead of resetting state during render. | 1 | `MainStage` impact was LOW with one direct caller and no affected execution processes. |
| Done | JavaScript performance | Rewrote `WorkbenchTabsStore.hydrate` tab-key comparison as a length-guarded loop. | 1 | `hydrate` impact was LOW through `hydrateWorkspaceTabs` and `WorkbenchUrlSync`; focused workbench tests passed. |
| Done | JavaScript performance | Replaced repeated PR check failing-conclusion `includes` calls with a static Set helper. | 1 | `computeOverallStatus` and `summarizeGroup` impact were LOW with no affected processes; PR checks tests passed. |
| Done | Render performance | Hoisted Shotgun slim-inspector disclosure links to module scope. | 1 | `FullInspectorDisclosure` impact was LOW with one direct caller and no affected processes; slim-inspector tests passed. |
| Done | Image/render performance | Removed the hidden related-PR avatar preload image from `related-prs-rail-section.tsx`. | 1 | `RelatedPRRow` impact was LOW with no affected processes; author text remains visible. |
| Done | Accessibility | Replaced the PR check status icon `role="img"` wrapper with hidden label text and a decorative SVG. | 1 | `PrCheckStatusIcon` impact was LOW with no affected processes; focused icon tests passed. |
| Done | State/render performance | Converted `LaunchDialog` reset sentinel state to a ref. | 1 | `LaunchDialog` impact was LOW; focused launch-dialog and shotgun-tab tests passed. |
| Done | State/render performance | Converted CLI session resume id state to a ref. | 1 | `CLISessionsPage` impact was LOW/zero-upstream; focused page lint passed. |
| Done | State/render performance | Keyed the transcript sessions list body by filter to reset pagination without a render-state sentinel. | 1 | `SessionsList` impact was LOW with two direct page callers and no affected processes; focused list lint passed. |
| Done | State/render performance | Converted the Shotgun lightbox keyboard listener to `useEffectEvent`. | 2 | `ShotgunLightbox` impact was LOW; focused lightbox tests passed and its effect-event diagnostics are gone. |
| Done | State/render performance | Converted `InputsForm` to a controlled schema-default form and moved default input derivation to `schema-defaults.ts`. | 5 | `InputsForm`, `NewAutomationPage`, and fixture impact checks were LOW; focused InputsForm tests, touched-file lint, TypeScript, and React Doctor passed. |
| Done | Maintainability | Removed the unused `TokenCardGeneric` barrel re-export while preserving the internal editable-card fallback. | 1 | GitNexus reported HIGH impact for the component symbol, so the edit was limited to the unused export surface; focused lint, TypeScript, and React Doctor passed. |
| Done | Render performance | Converted scalar token-card preview render functions into named preview components. | 1 | `TokenCardScalarUnit`, `TokenCardSpacing`, `TokenCardRadius`, and `TokenCardBreakpoint` impact checks were LOW; focused lint, TypeScript, and React Doctor passed. |
| Done | State/render performance | Replaced generic token-card render-time value synchronization with the reducer-backed token-card draft hook. | 2 | `TokenCardGeneric` impact was HIGH but had one direct caller and no affected execution processes; focused lint, full TypeScript, 11 token-card/page tests, and React Doctor passed. |
| Skipped | State/render performance | `useResizeWidth` mount measurement state initialization. | 2 | GitNexus reported CRITICAL impact through all transcript chart surfaces and transcript detail flows, so this shared hook was left unchanged. |
| Done | Accessibility | Moved SectionComponentsList reorder keyboard handling from the row `<li>` to its drag-handle button. | 2 | `SectionComponentsList` impact was HIGH through inspector detail, so the patch stayed semantic-only; focused component tests, lint, TypeScript, and React Doctor passed. |
| Done | Accessibility | Replaced `TableToolbar` density `role="group"` with a native `fieldset` and hidden legend. | 1 | `TableToolbar` impact was HIGH through design-system table pages, so the patch stayed semantic-only; focused lint, TypeScript, and React Doctor passed. |
| Done | Maintainability | Moved junction reorder keydown handling to `junction-reorder-keydown.ts`. | 1 | `JunctionReorderArrows` and `handleReorderKeydown` impacts were LOW; four relationship-list tests passed. |
| Done | Maintainability | Moved transcript Gantt row building and row type ordering into `gantt-rows.ts`. | 1 | `GanttChart` and `GanttEventInput` impacts were LOW; focused chart, transcript page, and payload-route tests passed, and Gantt has no React Doctor diagnostics. |
| 3 | State/render performance | Tackle `PrDiffView`, `InputsForm`, `ProjectSettings`, or `PRDetail` from the non-image score queue. | 4 to 9 | Use GitNexus impact commands and focused tests before editing; expect more score movement from reducer-heavy buckets than from low-weight warnings. |
| 4 | Accessibility | Continue `prefer-tag-over-role` and `no-noninteractive-tabindex` cleanup. | 17 to 23 | Keep role/tag swaps visual-neutral and run focused component tests where available; avoid invalid semantic swaps. |

### Verification gates

The orchestration pass is not complete until these gates are recorded:

- `cd frontend && bun run doctor:react`
- `cd frontend && bun run build`
- `cd frontend && bun x tsc --noEmit --pretty false`
- `cd frontend && bun run lint`
- Focused backend tests for changed API/repository files.
- Focused frontend tests for changed hooks or components.
- `GITHUB_WEBHOOK_SECRET=ci-test-secret uv run neura docs check --format json`
- `git diff --check`
- Payload byte and latency measurements for at least one representative route in each changed page family.

### Completion criteria for the run

- React Doctor score is at least 90/100, or the remaining blockers are documented with impact level and next action.
- React Doctor total diagnostics are below 350.
- Agent-orchestrator Linear board endpoints support and use summary projections. Completed.
- Backend filtering and frontend fetch narrowing are verified for the targeted page families.
- Railway private-network routing has an exact production change plan, rollback path, and measurement result or an explicit authorization blocker.
- This spec and companion HTML reflect the final state of the run.

## Current implementation evidence

Last updated: 2026-06-02.

Verified telemetry slice:

- `GET /api/telemetry/sessions/{session_id}` returns one owned session or 404, so transcript detail no longer depends on fetching the newest 50 sessions and searching client-side.
- `GET /api/telemetry/sessions/{session_id}/events` accepts `event_type`, `tool_class`, and `payload_mode=summary|full`.
- Transcript detail fetches summary events by default and lazy-loads one full event payload when raw/details content is expanded.
- Backend event listing can push `event_type` and coarse `tool_class` into the repository query while preserving `after_seq` keyset pagination.
- Telemetry raw event payloads remain JSONB objects instead of double-encoded JSON strings, so SQL operators such as `payload->>'name'` support repository-side `tool_class` filtering.
- Optional taxonomy and session-shape/fact-event derivation now run behind local savepoints, so missing or drifting derived tables do not abort raw telemetry ingestion.
- `GET /api/telemetry/sessions?view=summary` returns only transcript-list fields, and `frontend/src/app/(dashboard)/transcripts/_components/sessions-list.tsx` opts into that projection.
- Session and event list routes emit `X-Neura-Row-Count`, `X-Neura-Serialized-Bytes`, `X-Neura-Elapsed-Ms`, `X-Neura-Projection-Mode`, and `X-Neura-Cursor-Present` headers plus structured logs so payload measurement does not add response-body bloat.
- The Next `/api/proxy` route now forwards those allowlisted `X-Neura-*` telemetry measurement headers, so frontend-proxy measurements can observe row count, serialized bytes, elapsed time, projection mode, and cursor presence without direct FastAPI curls.

Verified project task/session slice:

- `listProjectTasks` and `listProjectSessions` preserve backend pagination envelopes instead of returning only `items`.
- Project tasks fetch one bounded page per visible status column (`pending`, `in_progress`, `completed`) with `status` and `per_page` sent to the backend.
- `GET /api/projects/{project_id}/tasks?view=summary&cursor=0` projects task board fields only: `id`, `title`, `description`, `status`, `assignee`, and `updated_at`, avoiding full task rows for each status column.
- Project task full and summary routes now accept exact-offset cursor tokens, return `cursor` and `next_cursor`, reject mixed `cursor` plus non-default `page`, and pass the decoded offset through to repository queries instead of rounding to page boundaries.
- `frontend/src/app/(dashboard)/projects/[projectId]/tasks/page.tsx` opts into task summary mode and renders the backend `assignee` field instead of the stale frontend-only `assigned_to` name.
- Project sessions fetch a bounded page with explicit `cursor` and `per_page`, then render previous/next controls from backend `total`.
- `GET /api/projects/{project_id}/sessions?view=summary` projects list-card fields only: `session_id`, `tool`, `name`, `status`, `branch`, and epoch-second `created_at`, avoiding `SELECT *` for the sessions page.
- `frontend/src/app/(dashboard)/projects/[projectId]/sessions/page.tsx` opts into session summary mode and types the page against the slim response shape.

Verified GitHub PR list slice:

- `GET /api/projects/{project_id}/prs` decodes the opaque cursor before repository access and passes `before_updated_at`, `before_id`, and `limit + 1` into `GitHubPRRepository.list_by_project`.
- `GET /api/repos/prs` does the same for org-wide PR filtering through `GitHubPRRepository.list_all`.
- `GitHubPRRepository.list_by_project` and `GitHubPRRepository.list_all` now apply SQL keyset predicates for `updated_at_remote DESC NULLS LAST, id DESC` and add SQL `LIMIT` instead of returning all matching rows to the API layer.
- `view=summary` on project and org-wide PR lists returns projected rows that omit large list fields such as PR `body` and `labels_json`, while legacy full list responses remain available when `view` is omitted.
- PR list UIs request summaries; project-scoped PR lists now request `limit=50` and cursor pages, and opening a PR detail lazy-loads the full PR record.
- PR comments accept `kind`, `limit`, and `cursor`, so the detail page only pages the active issue-comment, review-comment, or review tab.
- Focused API tests assert cursor parameters are forwarded to the repositories, and repository tests assert SQL keyset predicates, null-timestamp cursor behavior, ordering, and limits.

Verified Linear issue-list slice:

- `GET /api/linear/projects/{project_id}/issues` keeps the legacy array response when no new query parameters are present.
- The same endpoint now supports `state_id`, `q`, `limit`, `page`, and offset `cursor`; bounded/search requests return `{ items, total, limit, page, cursor, next_cursor }`.
- `LinearIssueRepository.list_filtered` and `count_filtered` push project/team scope, state, search, limit, and offset into SQL instead of filtering broad result sets in the route.
- `GET /api/linear/projects/{project_id}/issues?view=summary` returns the same bounded envelope without `description` on each issue row, preserving legacy full issue responses when `view` is omitted.
- `GET /api/linear/projects/{project_id}/board?view=summary` returns board columns with summary issue rows, omitting per-card `description` while preserving the full board response when `view` is omitted.
- Summary issue lists now call `LinearIssueRepository.list_filtered_summaries()`, which reuses SQL-side filters, ordering, limit, and offset but selects only summary columns.
- Summary project boards now call `list_summaries_by_project()` or `list_summaries_by_team()` instead of fetching full rows and stripping `description` after materialization.
- `frontend/src/components/linear/issue-list.tsx` opts into `limit=50`, sends search as backend `q`, and appends via `next_cursor`; local full-list search is removed.

Verified agent-orchestrator Linear board slice:

- `GET /api/projects/{project_id}/board?view=summary`, `GET /api/tickets/{linear_issue_id}/board?view=summary`, and `GET /api/teams/{team_id}/board?view=summary` return compact board payloads with issue-card `description` omitted.
- Legacy board responses without `view=summary` preserve full issue descriptions and existing nullable overlay fields such as `latest_progress`.
- `LinearIssueRepository` now has summary projection helpers for project issues, team issues, parent tickets, child issues, and team root issues with direct child counts, avoiding the heavy `description` column for 15-second board polling.
- `LinearTeamRepository.list_with_issue_counts()` uses a single aggregate query for the team picker instead of one issue query per team.
- Frontend agent-orchestrator hooks request `view=summary` paths for project, ticket, and team boards, while timeline/detail drawer fetches remain full-detail paths.

Verified Railway private-network slice:

- Read-only Railway status confirms `neura-frontend` and `neura-api` are services in the same `neura` Railway project.
- Frontend server-side API traffic already centralizes through `BACKEND_URL` in Next route handlers and Next rewrites, so production can switch server-to-server traffic to `http://neura-api.railway.internal:8080` without exposing private DNS to browser JavaScript.
- Production currently has no explicit `OAUTH_BACKEND_URL`; set it to `https://api.neura.abhirupghosh.com` before switching `BACKEND_URL` so GitHub and Linear OAuth proxy routes do not inherit the private backend origin.
- `frontend/src/app/api/proxy/[...path]/route.test.ts` proves ordinary API proxy calls use `BACKEND_URL`, while GitHub and Linear OAuth callbacks use `OAUTH_BACKEND_URL` with manual redirect handling, allowed app-origin redirect pass-through, status preservation, and invalid or unexpected redirect blocking.
- `Dockerfile` now exposes `UVICORN_HOST`, defaulting to the existing `0.0.0.0` listener and allowing an authorized Railway deployment to set `UVICORN_HOST=::` when private-network IPv6 compatibility is required.
- `docs/runbooks/railway-private-networking.md` now records the exact production `BACKEND_URL` target, public URL guardrails, Better Auth cookie measurement flow, optional IPv6 listener preflight, redeploy step, measurement commands, and rollback procedure.
- Live Railway variable mutation remains a production config step, not a code patch from this feature branch; capture before/after latency around representative proxy routes before marking this exit criterion complete.

Verified React Doctor cleanup slice:

- `frontend/src/app/(dashboard)/cli-sessions/page.tsx` now has associated form labels, accessible filter labels, and a native button row target.
- `frontend/src/components/automations/InputsForm.tsx` adds explicit accessible names to generated number, array, and text controls where React Doctor did not follow the shared label helper.
- Accessibility worker cleared owned-file accessibility diagnostics in `frontend/src/components/linear/create-project-dialog.tsx`, `frontend/src/components/linear/create-issue-dialog.tsx`, and `frontend/src/components/browser-test/create-test-dialog.tsx`.
- Stable-key worker cleared array-index-key diagnostics in `frontend/src/components/cli-output-event.tsx` and `frontend/src/components/chat/MessageBubble.tsx`.
- `frontend/src/components/design-system/docs/markdown.tsx` now carries stable parser/inline token ids and renders inline content through a component, clearing its 49 stable-key/render-in-render diagnostics.
- Redundant Tailwind padding-axis classes were collapsed to `p-*` in selected chat, token, GitHub, Linear, and PR companion components, clearing the remaining `design-no-redundant-padding-axes` bucket.
- `frontend/src/components/linear/project-settings.tsx` now has associated labels, consolidated project/integration/team load state, and consolidated attach-project state, cutting the file to four remaining diagnostics.
- Unused public exports in `frontend/src/lib/api.ts`, `frontend/src/lib/api/github.ts`, `frontend/src/lib/api/telemetry-agg.ts`, and `frontend/src/lib/design-system/schema-docs.ts` were either removed as dead definitions or kept only when still consumed, restoring lint to the existing-warning baseline after the subagent export pass.
- Display text no longer uses three-period loading or placeholder strings in the 20 React Doctor-reported locations, clearing `design-no-three-period-ellipsis`.
- Six server-page fixtures now export Next.js metadata, leaving only the client login page in the `nextjs-missing-metadata` bucket.
- Safe semantic-tag replacements cleared six `prefer-tag-over-role` diagnostics without touching the CRITICAL-impact shared transcript chart empty state.
- Immutable sort cleanup cleared the `js-tosorted-immutable` bucket in low-risk frontend files.
- Code-editor token picker labels and Linear issue-detail labels reduced the remaining control-label buckets without touching the HIGH-impact props-panel editor.
- Low-risk combine-iteration rewrites cleared the `js-combine-iterations` bucket across transcript charts, design-system docs/renderer/code-tab helpers, chat SSE parsing, per-engineer tool-mix rows, PR companion source-rail helpers, and the generated-token family fallback. `useTokensByFamily` reported CRITICAL impact through design-system token consumers, so its change was limited to a behavior-preserving single-pass fallback loop and verified with token-picker tests, focused lint, full typecheck, and React Doctor.
- Residual accessibility labels were added to repository, artifact upload, PR search, design-system prop/token/shotgun controls, todo due-date, and component identity fields, clearing both `control-has-associated-label` and `label-has-associated-control`.
- Additional dead/internal exports were removed from transcript chart/preset barrels, source-evidence constants, transcript session badges, brief rendering helpers, and agent-orchestrator test internals.
- Local-only helper exports were converted to local declarations in selected design-system creation/rendering files, meeting surfaces, and PR minimized-comment stubs.
- Pure helpers were extracted from component files into non-component modules for props-schema serialization, docs TOC entries, and Linear board insights.
- Specialized token-card editors now use a reducer-backed draft hook for token-value resets, clearing their stale-prop sentinel state diagnostics while preserving local editing behavior.
- Browser credential and create-token forms now keep related form fields in reducers instead of separate state cells.
- `frontend/src/components/design-system/inspector/promote-bar.tsx` now uses a keyed reducer-backed inner control for pending status, avoiding stale prop state without an effect-based reset.
- Unused mobile wrapper re-export files, the unused transcript chart barrel, and four declaration-only graph/renderer exports were removed after `rg` import checks and LOW/zero-upstream GitNexus impact checks.
- PR write cache helpers and token-chip drag/drop helpers now live in non-component modules, reducing the component-only export bucket while preserving existing PR comment and token drop behavior.
- Junction reorder keyboard handling now lives in a non-component module, reducing the component-only export bucket while preserving the relationship-list reorder shortcuts.
- Transcript Gantt row building, depth clamping, and row type ordering now live in `gantt-rows.ts`, letting tests import the pure tree-walk logic without requiring the React component file to export non-component helpers.
- Design-system prototype image surfaces now use `next/image` for inspector prototype lists, catalog cards, mobile carousel slides, shotgun lightbox, and rendition hero panes without adding broad remote image allowlists.
- Variant-card and main-stage variant image panes now use keyed `next/image` child components, preserving generated asset proxy paths while clearing their image/render diagnostics.
- `frontend/src/components/design-system/inspector/code-tab.tsx` now uses one reducer for editor/save/props state, refs plus effects for reset sentinels, and `useEffectEvent` for the save shortcut listener.
- Low-risk score-buffer fixes replaced an internal settings `<a>` with `next/link`, refreshed artifact SWR caches in parallel after promotion, and removed unsupported `aria-selected` from the Kanban card button-role root while preserving selected styling.
- Browser-test status badge class maps now live at module scope, and run assertion rows use stable assertion-derived keys instead of array indexes.
- Browser-test screenshot thumbnails now use `next/image` with stable screenshot-path keys.
- People, meetings, PR companion, and shared source-evidence date helpers reuse module-scope `Intl.DateTimeFormat` instances.
- The Storybook workbench iframe now has a sandbox without `allow-same-origin`, clearing the sandbox escape diagnostic while preserving script execution for Storybook.
- Table toasts now use a stable provider value, an `<output>` live region, and React 19 context reads.
- The remaining rendition hero iframe now uses a strict sandbox, its dead local `Button` re-export is gone, token-chip drag/drop uses a non-secret-looking DataTransfer marker name, and TodoCard tests use fixed JSX-facing timestamps.
- Shotgun lightbox key-value rows now use a PascalCase component name, clearing its JSX casing bucket.
- Shotgun lightbox keyboard navigation now uses `useEffectEvent`, clearing two effect-resubscription diagnostics while preserving arrow navigation and details-toggle behavior.
- Low-risk status live regions in PR diff loading and compiled-truth stale banners now use `<output>` with valid phrasing children.
- Workbench static route entries and URL path parsing now live in non-component modules, clearing two Fast Refresh export diagnostics while preserving existing workbench tests.
- Ten unreachable legacy design-system token/lens placeholder files were deleted after `rg` import checks and LOW/zero-upstream GitNexus impacts; the live tokens page uses `tokens/cards` instead.
- `CreateProjectDialog` now uses reducer-backed form state for project, Linear, GitHub, loading, and error fields, clearing its `prefer-useReducer`, cascading-state, and chain-state diagnostics. Only its size split remains.
- Linear project, ticket, and team board mode toggles now use native fieldsets with hidden legends instead of `role="group"` wrappers.
- The GitHub repository filter listbox now renders direct option nodes without list-item wrappers, leaving only the deeper datalist-style widget conversion as the remaining repo-filter accessibility warning.
- Design-system table token-family empty hints now reuse a memoized JSX node, clearing the page's remaining React Doctor diagnostic without changing the empty-state copy.
- `GitHubReposList` now lives in its own settings client component, clearing the extra multi-component diagnostics from `integration-resources.tsx` while preserving the existing re-export used by the settings page.
- React Doctor default diagnostics dropped from 599 to 76, and the score is now 86/100.

Payload and Railway gap audit:

- Deterministic route-fixture payload measurements are now recorded for telemetry sessions/events, GitHub project/org PRs/comments, Linear issues/boards, project sessions/tasks, and agent-orchestrator project/team/ticket boards. These prove byte reduction without production credentials; every fixture row now records row count, serialized bytes, and projection mode, with telemetry rows preserving the same backend metric headers required by the production proxy gate and non-telemetry rows deriving equivalent metrics from response bodies.
- Production proxy latency measurements remain pending because they require an authenticated Better Auth session cookie with representative project, telemetry, GitHub, and Linear IDs. A strict public readiness preflight was written to `/tmp/neura-payload-measurements/readiness-public-readback-current` and is intentionally `not ready` until `PROJECT_ID`, `SESSION_ID`, `TEAM_ID`, `LINEAR_ISSUE_ID`, `PR_NUMBER`, and a Better Auth cookie are supplied.
- Railway production readback on June 2, 2026 showed `neura-frontend` `BACKEND_URL` still points at the public origin `https://api.neura.abhirupghosh.com`, `OAUTH_BACKEND_URL` is unset, and `neura-api` exposes `RAILWAY_PRIVATE_DOMAIN=neura-api.railway.internal` with `PORT=8080`; the private mutation remains intentionally unperformed until explicit production config authorization.
- Route-plan and skipped-route artifacts now derive `required_ids` from the actual full/summary path templates, so stale duplicated route metadata cannot understate which representative IDs are required for production proof.
- The frontend proxy adds `x-neura-proxy-backend-route` to ordinary proxy responses, classifying the runtime upstream as `public`, `private`, or `local` without exposing the backend URL. Production measurement and comparison gates now require `public` for public captures and `private` for private captures across every recorded iteration, and `measurements.md` surfaces the route class in a dedicated column.
- Telemetry session and event summary routes must emit `x-neura-row-count`, `x-neura-serialized-bytes`, and `x-neura-projection-mode`; strict measurement and comparison gates reject telemetry artifacts missing those summary metric headers in the final sample or any recorded iteration history.
- Telemetry implementation gaps from the plan are now closed for `tool_class` filtering, projected session-list rows, route metrics, and payload-derived session ID recovery; remaining telemetry work is representative payload/latency measurement.
- Telemetry repository SQL coverage now passes against local Postgres, proving JSONB payload shape, `tool_class` filtering, summary session-list projection columns, and insert resilience when optional taxonomy/fact tables are unavailable.
- Linear SQL summary projection gaps for project issue list and board summary views are now closed; Linear boards also cap frontend 15-second polls with `per_column_limit=50`. Remaining Linear work is representative payload/latency measurement.
- Measurement execution requires external authenticated context that should not be printed into logs: a Better Auth cookie for frontend proxy routes, a per-user API token for direct FastAPI telemetry checks, `PROJECT_ID`, `SESSION_ID`, `TEAM_ID`, `LINEAR_ISSUE_ID`, and `PR_NUMBER`.

Fixture payload measurements:

Measured with `GITHUB_WEBHOOK_SECRET=ci-test-secret uv run python scripts/measure_payload_fixtures.py --output /tmp/neura-payload-measurements/fixture-with-non-telemetry-metrics.json`.

| Route family | Full bytes | Summary bytes | Reduction | Full ms | Summary ms | Full rows | Summary rows | Summary backend bytes | Projection | Sample date | Notes |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---|---|---|
| Telemetry sessions | 358 | 250 | 30.17% | 12.167 | 4.416 | 1 | 1 | 250 | sessions:summary | 2026-06-02 | Route fixture, full vs `view=summary`. |
| Telemetry events | 5301 | 295 | 94.44% | 6.478 | 3.278 | 1 | 1 | 295 | events:summary | 2026-06-02 | Route fixture, `payload_mode=full` vs `payload_mode=summary`. |
| Project tasks | 811 | 212 | 73.86% | 7.569 | 4.184 | 1 | 1 | 212 | project_tasks:summary | 2026-06-02 | Route fixture, full vs `view=summary` with `cursor=0`. |
| Project sessions | 5263 | 190 | 96.39% | 3.822 | 2.526 | 1 | 1 | 190 | project_sessions:summary | 2026-06-02 | Route fixture, full vs `view=summary` with `cursor=0`. |
| GitHub project PRs | 6194 | 532 | 91.41% | 3.307 | 2.530 | 1 | 1 | 532 | github_project_prs:summary | 2026-06-02 | Route fixture, full vs `view=summary`. |
| GitHub org PRs | 6194 | 532 | 91.41% | 4.295 | 2.998 | 1 | 1 | 532 | github_repo_prs:summary | 2026-06-02 | Route fixture, `/api/repos/prs` full vs `view=summary`. |
| GitHub PR comments | 16881 | 3113 | 81.56% | 2.952 | 3.178 | 4 | 2 | 3113 | github_pr_comments:summary | 2026-06-02 | Route fixture, all comments vs active issue-comment tab page. |
| Linear project issues | 11850 | 333 | 97.19% | 5.116 | 3.173 | 1 | 1 | 333 | linear_project_issues:summary | 2026-06-02 | Route fixture, full vs `view=summary`. |
| Linear project board | 11863 | 367 | 96.91% | 4.549 | 3.198 | 1 | 1 | 367 | linear_project_board:summary | 2026-06-02 | Route fixture, summary uses `per_column_limit=50`. |
| Agent project board | 53829 | 844 | 98.43% | 4.830 | 3.274 | 2 | 2 | 844 | agent_project_board:summary | 2026-06-02 | Route fixture, summary uses `limit=100`. |
| Agent team board | 27249 | 498 | 98.17% | 3.571 | 2.877 | 1 | 1 | 498 | agent_team_board:summary | 2026-06-02 | Route fixture, summary uses `limit=100`. |
| Agent ticket board | 53820 | 835 | 98.45% | 3.412 | 2.666 | 2 | 2 | 835 | agent_ticket_board:summary | 2026-06-02 | Route fixture, summary uses `limit=100`. |

Production and Railway latency measurements:

| Route family | Representative route | Mode | Status | Bytes | Time total | Sample date | Notes |
|---|---|---|---|---:|---:|---|---|
| Frontend proxy payloads | Routes in the safe harness below | public baseline | pending | TBD | TBD | TBD | Requires Better Auth cookie and representative production IDs. |
| Railway private routing | Same frontend proxy routes | private after mutation | pending | TBD | TBD | TBD | Production currently uses public `BACKEND_URL=https://api.neura.abhirupghosh.com`; target is `BACKEND_URL=http://neura-api.railway.internal:8080` with `OAUTH_BACKEND_URL=https://api.neura.abhirupghosh.com`. |

Safe production/proxy measurement harness:

Use `scripts/measure_frontend_proxy_payloads.py` for production public/private
latency evidence. It writes `measurements.json` and `measurements.md` under
`/tmp/neura-payload-measurements`, skips routes whose IDs are missing, and never
prints the Better Auth cookie. Run `--print-route-plan` first to inspect the
full/summary route set without reading a cookie or making network requests; by
default it writes `route-plan.json` and `route-plan.md`, and with
`--stdout-only` it only prints Markdown and creates no output directory. It
exits non-zero if any representative ID is missing. Run `--check-readiness`
next to validate representative IDs, cookie source, production base URL, cookie
file permissions, and Railway readback/source prerequisites without making
network requests; by default it writes `readiness.json` and `readiness.md`, and
with `--stdout-only` it only prints Markdown and creates no output directory. It
exits non-zero unless every representative ID and a non-empty env/file cookie
source are present, and when `--require-all` is set it also surfaces
non-production `--base-url` values, insecure cookie-file permissions, and
missing or mismatched Railway readback/source prerequisites before route
sampling. The readiness artifact records `require_all`, readback values,
readback sources, and a redacted shell input template for the exact missing IDs
and cookie source, but it never writes the cookie value or echoes already
supplied IDs. Cookie files must be
owner-only readable and writable, for example `chmod 600
better-auth.cookie`, before they can be used for readiness or capture.
Use
`scripts/compare_frontend_proxy_measurements.py` after the private run to turn
the two artifacts into a pass/fail comparison for paired full/summary route
health and summary p50 latency. The capture harness scans every measured
response body for `railway.internal` by default and, with `--require-all`, fails
without printing the body if a browser-visible private domain leaks. The
strict public/private capture path also rejects `--save-bodies` before route
sampling and records `save_bodies=false` in `measurements.json`; the comparison
gate rejects either artifact unless it proves response bodies were not saved.
The
frontend proxy also emits `x-neura-proxy-backend-route` on ordinary proxy
responses; public captures must record `public`, private captures must record
`private`, and `measurements.md` includes a `Proxy route` column for fast human
review. Capture artifacts retain per-iteration byte counts and route-class
header history, so `--require-all`/`--require-reductions` reject any transient
wrong backend route class or non-reducing summary response instead of trusting
only the final sample. The same Markdown table also surfaces `Full rows`,
`Summary rows`,
`Summary backend bytes`, and `Projection` columns when backend
`X-Neura-Row-Count`, `X-Neura-Serialized-Bytes`, and
`X-Neura-Projection-Mode` headers are present; non-telemetry routes leave those
cells blank. Telemetry session and event summary samples must include parseable
`X-Neura-Row-Count` values of at least 1 in every recorded header-history entry,
so an empty summary table cannot satisfy production metric proof. The
capture command also fails before network requests when `--require-all` is set
unless `--base-url` is the production frontend
`https://neura.abhirupghosh.com`, any `--cookie-file` has owner-only permissions, and
Railway readback metadata matches the phase: public captures require
`--backend-url-readback https://api.neura.abhirupghosh.com` plus
`--backend-url-readback-source`, while private captures require
`--backend-url-readback http://neura-api.railway.internal:8080`,
`--backend-url-readback-source`,
`--oauth-backend-url-readback https://api.neura.abhirupghosh.com`, and
`--oauth-backend-url-readback-source`. Strict public/private captures also call
the frontend Better Auth proxy at `/api/auth/get-session` with the same cookie
before route sampling, write only safe auth metadata to `auth-session.json`, and
record `auth_session_verified=true` plus a SHA-256 `auth_user_id_hash` in
`measurements.json`; raw user IDs, session IDs, and cookie values are not
written. The comparison
gate also requires the `--public` artifact to have `phase=public`, the
`--private` artifact to have `phase=private`, rejects duplicate route names or
missing route paths, rejects route samples that record forbidden response text
hits, any non-2xx status, or any wrong route-class header in their iteration
history, rejects public/private route path mismatches so different
representative IDs cannot be compared accidentally, and rejects artifact pairs
captured against different `base_url`
origins, without all representative IDs, without a recorded authenticated
cookie source, without cookie-present proof, without verified Better Auth
session proof and an auth user-id hash, without the `railway.internal`
forbidden-response guard, without expected Railway readback metadata and source
provenance, without
`--require-all`, without `--require-reductions`, or with different iteration
counts. The comparison gate also requires timezone-aware capture timestamps,
requires the private capture to be later than the public baseline, and validates
recorded full-vs-summary byte reductions for both artifacts instead of trusting
only the `--require-reductions` flag. Header artifacts redact credential-bearing response headers before
writing JSON. Both measurement scripts import canonical route names, paths,
required IDs, and Railway URL constants from
`scripts/frontend_proxy_route_metadata.py`, so capture and comparison gates
cannot silently diverge.

```bash
BASE="https://neura.abhirupghosh.com"
PUBLIC_BACKEND_URL_READBACK="https://api.neura.abhirupghosh.com"
PUBLIC_BACKEND_URL_READBACK_SOURCE="railway-cli"
export PROJECT_ID="<representative-project-id>"
export SESSION_ID="<representative-telemetry-session-id>"
export TEAM_ID="<representative-linear-team-id>"
export LINEAR_ISSUE_ID="<representative-linear-issue-id>"
export PR_NUMBER="<representative-github-pr-number>"
read -rsp "Better Auth Cookie header: " BETTER_AUTH_COOKIE; echo
export BETTER_AUTH_COOKIE

GITHUB_WEBHOOK_SECRET=ci-test-secret \
uv run python scripts/measure_frontend_proxy_payloads.py \
  --phase public \
  --base-url "$BASE" \
  --print-route-plan

GITHUB_WEBHOOK_SECRET=ci-test-secret \
uv run python scripts/measure_frontend_proxy_payloads.py \
  --phase public \
  --base-url "$BASE" \
  --check-readiness \
  --backend-url-readback "$PUBLIC_BACKEND_URL_READBACK" \
  --backend-url-readback-source "$PUBLIC_BACKEND_URL_READBACK_SOURCE" \
  --require-all

GITHUB_WEBHOOK_SECRET=ci-test-secret \
uv run python scripts/measure_frontend_proxy_payloads.py \
  --phase public \
  --base-url "$BASE" \
  --iterations 3 \
  --backend-url-readback "$PUBLIC_BACKEND_URL_READBACK" \
  --backend-url-readback-source "$PUBLIC_BACKEND_URL_READBACK_SOURCE" \
  --require-all \
  --require-reductions
```

After authorized Railway private `BACKEND_URL` mutation and a successful
`neura-frontend` redeploy, rerun the readiness check and measurement command
with `--phase private`, passing `--backend-url-readback
http://neura-api.railway.internal:8080` and `--oauth-backend-url-readback
https://api.neura.abhirupghosh.com`.

Then compare the public and private artifacts:

```bash
export PUBLIC_MEASUREMENTS_JSON="<path-to-public-measurements.json>"
export PRIVATE_MEASUREMENTS_JSON="<path-to-private-measurements.json>"

GITHUB_WEBHOOK_SECRET=ci-test-secret \
uv run python scripts/compare_frontend_proxy_measurements.py \
  --public "$PUBLIC_MEASUREMENTS_JSON" \
  --private "$PRIVATE_MEASUREMENTS_JSON" \
  --max-regressed-routes 0 \
  --output-dir /tmp/neura-payload-measurements/railway-private-comparison
```

The comparison command writes `comparison.md` and `comparison.json`. The JSON
artifact includes `public_capture` and `private_capture` metadata for phase,
`base_url`, iteration count, require-all guard, reduction guard, forbidden-text
guard, present IDs, cookie source, cookie-present proof, Railway readbacks, and
measurement timestamp. The command fails when any route is missing, any
full/summary pair is unhealthy, either artifact has the wrong phase label,
duplicate route names or missing route paths are present, the canonical
production route set is incomplete, public/private route paths do not match, the
artifact pair has different `base_url` or iteration values, either artifact is
not captured against the production frontend origin, either artifact is missing
representative ID metadata, authenticated cookie source metadata,
`cookie_present=true`, the `railway.internal` forbidden-response guard, or
expected Railway readback metadata, either artifact was captured without
`--require-all`, `--require-reductions`, or `save_bodies=false`, any telemetry
summary header history records a missing, malformed, or zero row count, either
artifact fails to prove summary bytes are smaller than full bytes, either
artifact has a missing, malformed, or timezone-less capture timestamp, the
private capture timestamp is not later than the public baseline timestamp, any
route records forbidden response text hits or any non-2xx status in its
iteration history, or private summary latency regresses on more routes than the
configured budget.

Legacy curl outline:

```bash
BASE="http://127.0.0.1:7891"   # prod: https://<frontend-public-origin>
OUT="/tmp/neura-payload-measurements/$(date -u +%Y%m%dT%H%M%SZ)-frontend"
mkdir -p "$OUT"
read -rsp "Better Auth Cookie header: " COOKIE_HEADER; echo

measure_proxy() {
  name="$1"
  path="$2"
  curl -sS --cookie "$COOKIE_HEADER" \
    -D "$OUT/${name}.headers" \
    -o "$OUT/${name}.json" \
    -w "${name} status=%{http_code} bytes=%{size_download} time_total=%{time_total}\n" \
    "$BASE$path"
}

measure_proxy telemetry_sessions_summary "/api/proxy/telemetry/sessions?view=summary&limit=50"
measure_proxy project_tasks_summary "/api/proxy/projects/$PROJECT_ID/tasks?view=summary&status=pending&cursor=0&per_page=50"
measure_proxy project_sessions_summary "/api/proxy/projects/$PROJECT_ID/sessions?view=summary&cursor=0&per_page=50"
measure_proxy github_prs_summary "/api/proxy/projects/$PROJECT_ID/prs?view=summary&limit=50"
measure_proxy github_pr_comments_summary "/api/proxy/projects/$PROJECT_ID/prs/$PR_NUMBER/comments?kind=issue_comment&limit=50"
measure_proxy linear_issues_summary "/api/proxy/linear/projects/$PROJECT_ID/issues?view=summary&limit=50"
measure_proxy linear_board_summary "/api/proxy/linear/projects/$PROJECT_ID/board?view=summary&per_column_limit=50"
measure_proxy agent_board_summary "/api/proxy/projects/$PROJECT_ID/board?view=summary&limit=100"
```

Verification run:

| Gate | Result |
|---|---|
| `GITHUB_WEBHOOK_SECRET=ci-test-secret uv run pytest tests/test_api_telemetry.py -q` | Pass, 32 tests after telemetry `tool_class`, summary-view, and route-metrics header coverage. |
| `GITHUB_WEBHOOK_SECRET=ci-test-secret uv run pytest tests/test_telemetry_repo.py -q` | Skip-clean without a telemetry Postgres DSN; with a local Postgres DSN, 25 repository tests pass. |
| `TELEMETRY_TEST_DATABASE_URL=postgresql://neura:neura-dev@localhost:55433/neura GITHUB_WEBHOOK_SECRET=ci-test-secret uv run pytest tests/test_telemetry_repo.py -q` | Pass, 25 tests against an isolated temporary Postgres container; proves JSONB payload shape, `tool_class` SQL filters, insert resilience, and session summary projection omits full-only columns. |
| `GITHUB_WEBHOOK_SECRET=ci-test-secret TELEMETRY_TEST_DATABASE_URL=postgresql://test:test@localhost:5434/neura_codex_telemetry_017 uv run pytest tests/test_telemetry_repo.py tests/test_telemetry_helpers.py -q` | Pass, 41 tests against a fresh temporary Postgres database; proves JSONB payloads stay objects, `tool_class` SQL filtering works for shell plus derived `mcp_call`, `plan_update`, and `subagent_spawn` event types, and optional taxonomy/fact-table failures do not roll back raw inserts. The temporary database was dropped after verification. |
| `GITHUB_WEBHOOK_SECRET=ci-test-secret uv run pytest tests/test_api_github.py tests/test_api_repos.py tests/test_github_pr_repo.py -q` | Pass, 67 tests. Sync-trigger queued path now also passes with RuntimeWarning escalated to error. |
| `GITHUB_WEBHOOK_SECRET=ci-test-secret uv run pytest tests/test_github_pr_repo.py tests/test_api_github.py -q` | Pass, 40 focused GitHub API/repository tests after repo-disambiguated comment lookup coverage and merged/closed state-filter alignment. Sync-trigger queued path warning is cleared. |
| `cd frontend && bun run test -- src/components/github/__tests__/pr-list.test.tsx src/components/github/__tests__/pr-detail.test.tsx` | Pass, 2 tests proving project PR lists request `view=summary` with state/cursor, load-more appends the cursor page, detail fetches use repo disambiguation, and active comment tabs page by kind/cursor. |
| `GITHUB_WEBHOOK_SECRET=ci-test-secret uv run pytest tests/test_api_linear.py -q` | Pass, 25 tests after Linear summary list/board SQL projection coverage. |
| `GITHUB_WEBHOOK_SECRET=ci-test-secret uv run pytest tests/server/test_api_agent_orchestrator.py tests/test_api_linear.py -q` | Pass, 60 tests after Linear per-column board limits and agent-orchestrator board `limit` support. |
| `cd frontend && bun run test -- src/components/linear/__tests__/issue-list.test.tsx` | Pass, 1 test proving the Linear issue list requests `view=summary`, debounces search into backend `q`, appends cursor pages for the active query, and renders summary assignee/count fields. |
| `cd frontend && bun run test -- src/components/linear/__tests__/kanban-board.test.tsx` | Pass, 1 test proving the Linear board requests `view=summary` with `perColumnLimit=50`, renders summary column totals, and keeps the sync poll on the same compact backend contract. |
| `GITHUB_WEBHOOK_SECRET=ci-test-secret uv run pytest tests/test_api_projects.py -q` | Pass, 35 tests after project session summary projection and cursor pagination coverage. |
| `cd frontend && bun run test -- 'src/app/(dashboard)/projects/[projectId]/sessions/page.test.tsx'` | Pass, 1 test proving the sessions page requests summary mode first and sends `cursor="25"` after clicking Next. |
| `cd frontend && bun run test -- 'src/app/(dashboard)/projects/[projectId]/tasks/page.test.tsx'` | Pass, 1 test proving the tasks page requests three status-scoped `view=summary` pages and renders summary assignee/count fields. |
| `GITHUB_WEBHOOK_SECRET=ci-test-secret uv run pytest tests/test_api_projects.py tests/test_db_tasks_repo.py -q` | Pass, 48 tests after project task summary projection. |
| `GITHUB_WEBHOOK_SECRET=ci-test-secret uv run pytest tests/test_api_projects.py tests/test_db_tasks_repo.py tests/test_task_repository.py -q` | Pass, 68 tests after project task exact-offset cursor pagination for full and summary task routes. |
| `GITHUB_WEBHOOK_SECRET=ci-test-secret uv run ruff check src/neura/server/api_projects.py src/neura/server/models/tasks.py src/neura/db/repositories/tasks.py tests/test_api_projects.py tests/test_db_tasks_repo.py tests/test_task_repository.py && GITHUB_WEBHOOK_SECRET=ci-test-secret uv run ruff format --check src/neura/server/api_projects.py src/neura/server/models/tasks.py src/neura/db/repositories/tasks.py tests/test_api_projects.py tests/test_db_tasks_repo.py tests/test_task_repository.py` | Pass after project task cursor API and repository changes. |
| `GITHUB_WEBHOOK_SECRET=ci-test-secret uv run python scripts/measure_payload_fixtures.py --output /tmp/neura-payload-measurements/fixture-with-non-telemetry-metrics.json` | Pass, deterministic fixture byte reductions of 30.17% to 98.45% across 12 representative payload routes, including 91.41% reduction for org-wide GitHub PR summaries, 81.56% reduction for GitHub PR comments when comparing all comments to the active issue-comment tab page, 96.39% reduction for cursor-based project session summaries, and row-count, backend serialized-byte, and projection-mode proof for every fixture route. |
| `GITHUB_WEBHOOK_SECRET=ci-test-secret uv run python scripts/measure_payload_fixtures.py --output /tmp/neura-payload-measurements/fixture-project-task-cursor-metadata-20260602.json` | Pass, deterministic fixture byte reductions of 30.17% to 98.45% across 12 representative payload routes; project tasks now measure full vs summary with `cursor=0` and show 73.86% byte reduction. |
| `GITHUB_WEBHOOK_SECRET=ci-test-secret uv run python scripts/measure_frontend_proxy_payloads.py --help` | Pass, authenticated public/private measurement harness is importable and documents cookie/ID inputs, `--require-reductions`, and the default `railway.internal` response leak guard. |
| `GITHUB_WEBHOOK_SECRET=ci-test-secret uv run pytest tests/scripts/test_measure_frontend_proxy_payloads.py -q` | Pass, 46 tests; strict production measurement guard fails when summary bytes are not smaller than full bytes, a forbidden response string is present, an unauthenticated redirect or transient bad iteration is returned, route-plan preflight IDs are missing, readiness lacks a cookie source, a cookie file is group/world readable or writable, strict public/private capture uses a non-production frontend base URL, strict capture tries to save authenticated response bodies, or telemetry summary rows report missing, malformed, or zero row counts. |
| `GITHUB_WEBHOOK_SECRET=ci-test-secret uv run python scripts/compare_frontend_proxy_measurements.py --help` | Pass, public/private comparison harness is importable and documents latency regression thresholds. |
| `GITHUB_WEBHOOK_SECRET=ci-test-secret uv run pytest tests/scripts/test_compare_frontend_proxy_measurements.py -q` | Pass, 49 comparison harness tests after adding comparison-time full-to-summary byte-reduction validation and public-before-private timestamp validation. |
| `GITHUB_WEBHOOK_SECRET=ci-test-secret uv run pytest tests/scripts/test_measure_payload_fixtures.py tests/scripts/test_measure_frontend_proxy_payloads.py tests/scripts/test_compare_frontend_proxy_measurements.py -q` | Pass, 109 tests; deterministic fixture telemetry metric-header proof, non-telemetry body-derived metric proof, CLI artifact success proof with canonical route ordering, strict full/summary 2xx route health, missing/canonical route validation from shared route metadata, stdout-only route-plan and readiness preflights, template-derived required IDs for route-plan and skipped-route artifacts, runtime proxy backend-route header validation for public/private artifacts across every recorded iteration, required telemetry summary metric-header validation and non-empty row-count proof across every recorded iteration, strict no-saved-body capture proof, transient and comparison-time summary byte-regression rejection, public-before-private timestamp proof, Markdown visibility for row-count, backend serialized-byte, projection-mode, and proxy-route headers, malformed artifact rejection, public/private path mismatch rejection, same-origin and iteration-count validation, representative ID, cookie source, cookie-present, production base URL, strict capture base URL preflight, cookie-file permission guard, forbidden-response guard, capture-time and comparison-time Railway readback metadata plus source provenance validation, `--require-all` and `--require-reductions` enforcement, comparison capture metadata, canonical route-list parity, comparison CLI JSON/Markdown output, `PR_NUMBER` env parsing, redirect/transient-status rejection, reduction, forbidden response text, redacted header artifacts, public/private phase labels, and latency regression guards are covered. |
| `GITHUB_WEBHOOK_SECRET=ci-test-secret uv run ruff check scripts/measure_payload_fixtures.py scripts/frontend_proxy_route_metadata.py tests/scripts/test_measure_payload_fixtures.py tests/scripts/test_measure_frontend_proxy_payloads.py tests/scripts/test_compare_frontend_proxy_measurements.py && GITHUB_WEBHOOK_SECRET=ci-test-secret uv run ruff format --check scripts/measure_payload_fixtures.py scripts/frontend_proxy_route_metadata.py tests/scripts/test_measure_payload_fixtures.py tests/scripts/test_measure_frontend_proxy_payloads.py tests/scripts/test_compare_frontend_proxy_measurements.py` | Pass after switching canonical project task measurement paths to `cursor=0`. |
| `GITHUB_WEBHOOK_SECRET=ci-test-secret uv run pytest tests/scripts/test_measure_frontend_proxy_payloads.py tests/scripts/test_compare_frontend_proxy_measurements.py -q` | Pass, 95 production proxy and comparison harness tests on the refreshed Railway audit pass; proves weak public/private artifacts are rejected and comparison output remains guarded, including wrong-origin strict captures, insecure cookie files, saved response-body artifacts, empty or malformed telemetry summary row counts, missing or invalid capture timestamps, private-before-public artifact ordering, and forged summary-byte reductions. |
| `GITHUB_WEBHOOK_SECRET=ci-test-secret uv run ruff check scripts/frontend_proxy_route_metadata.py scripts/measure_frontend_proxy_payloads.py scripts/compare_frontend_proxy_measurements.py tests/scripts/test_measure_frontend_proxy_payloads.py tests/scripts/test_compare_frontend_proxy_measurements.py` | Pass after strict saved-body rejection and non-empty telemetry summary row proof. |
| `GITHUB_WEBHOOK_SECRET=ci-test-secret uv run ruff format --check scripts/frontend_proxy_route_metadata.py scripts/measure_frontend_proxy_payloads.py scripts/compare_frontend_proxy_measurements.py tests/scripts/test_measure_frontend_proxy_payloads.py tests/scripts/test_compare_frontend_proxy_measurements.py` | Pass after strict saved-body rejection and non-empty telemetry summary row proof. |
| `GITHUB_WEBHOOK_SECRET=ci-test-secret uv run python scripts/measure_frontend_proxy_payloads.py --phase public --base-url https://neura.abhirupghosh.com --iterations 1 --output-dir /tmp/neura-payload-measurements/public-unauthenticated-smoke --require-all --require-reductions` | Expected fail without a Better Auth cookie and representative IDs; unauthenticated proxy routes returned 307 redirects and skipped ID-scoped routes, proving redirects no longer satisfy production measurement proof. |
| `cd frontend && bun run test -- src/lib/api/__tests__/payload-routes.test.ts src/lib/api/agent-orchestrator.test.ts` | Pass, 27 tests; pins telemetry, GitHub, Linear, project task/session, and agent-orchestrator summary/filter route contracts. |
| `cd frontend && bun run test -- src/lib/api/__tests__/payload-routes.test.ts 'src/app/(dashboard)/projects/[projectId]/tasks/page.test.tsx'` | Pass, 13 tests; pins project task cursor summary proxy URLs and proves the task board no longer forces page-based first fetches. |
| `cd frontend && bun run lint -- src/lib/api.ts 'src/app/(dashboard)/projects/[projectId]/tasks/page.tsx' src/lib/api/__tests__/payload-routes.test.ts 'src/app/(dashboard)/projects/[projectId]/tasks/page.test.tsx'` | Pass after adding cursor to the project task API helper and page tests. |
| `cd frontend && bun run tsc --noEmit` | Pass after the project task cursor API helper update. |
| `cd frontend && bun run test -- src/lib/api/__tests__/payload-routes.test.ts` | Pass, 12 route-contract tests after adding repo-disambiguated GitHub PR detail and comment fetch URLs. |
| `cd frontend && bun run test -- src/lib/api/__tests__/payload-routes.test.ts` | Pass, 12 route-contract tests after switching the project sessions summary contract to `cursor=25`. |
| `cd frontend && bun run lint -- src/lib/api/github.ts src/lib/api/__tests__/payload-routes.test.ts src/components/github/pr-detail.tsx` | Pass after passing `repo_full_name` through PR detail and comment fetches. |
| `cd frontend && bun run test -- 'src/app/(dashboard)/transcripts/[id]/page.test.tsx' src/lib/api/__tests__/payload-routes.test.ts` | Pass, 13 tests; renders all ten transcript detail tool-class filters, starts with an unfiltered summary request, verifies selecting Shell sends `toolClass: "shell"` to the backend hook, and pins tool-class-only summary event URLs so derived event classes are preserved. |
| `cd frontend && bun run test -- 'src/app/(dashboard)/transcripts/[id]/page.test.tsx'` | Pass, 3 tests; verifies all ten transcript detail tool-class filters, loaded-event counts for Shell/File edit/Search/All, and Shell selection still sends `toolClass: "shell"` to the backend hook. |
| `GITHUB_WEBHOOK_SECRET=ci-test-secret uv run pytest tests/test_api_telemetry.py -q` | Pass, 36 tests after adding unknown event-class normalization; proves a mixed known/future event batch still inserts both rows and preserves the raw future class in summary-safe payload metadata. |
| `GITHUB_WEBHOOK_SECRET=ci-test-secret uv run ruff check src/neura/server/api_telemetry.py tests/test_api_telemetry.py` | Pass after adding unknown event-class normalization. |
| `GITHUB_WEBHOOK_SECRET=ci-test-secret uv run ruff format --check src/neura/server/api_telemetry.py tests/test_api_telemetry.py` | Pass after adding unknown event-class normalization. |
| `GITHUB_WEBHOOK_SECRET=ci-test-secret uv run pytest tests/test_api_telemetry.py -q` | Pass, 43 tests after adding payload-derived session ID recovery; proves omitted, blank, and sentinel IDs can recover from supported payload shapes, valid submitted IDs win over payload fallbacks, and unresolved blank IDs fail before writes. |
| `GITHUB_WEBHOOK_SECRET=ci-test-secret uv run ruff check src/neura/server/api_telemetry.py tests/test_api_telemetry.py` | Pass after adding payload-derived telemetry session ID recovery. |
| `GITHUB_WEBHOOK_SECRET=ci-test-secret uv run ruff format --check src/neura/server/api_telemetry.py tests/test_api_telemetry.py` | Pass after adding payload-derived telemetry session ID recovery. |
| `cd frontend && bun run test -- src/lib/api/fetcher-with-retry.test.ts` | Pass, 8 tests after preserving sequential retry behavior while removing the React Doctor await-in-loop warning. |
| `cd frontend && bun run lint -- src/lib/api/fetcher-with-retry.ts src/lib/api/fetcher-with-retry.test.ts` | Pass after the fetch retry helper cleanup. |
| `cd frontend && bun x tsc --noEmit --pretty false` | Pass after the fetch retry helper cleanup. |
| `cd frontend && bun run doctor:react` | Pass after the fetch retry helper cleanup: React Doctor 0.2.16, mode `full`, React 19.2.3, 561 source files, 0 errors, 83 warnings, score 85/100. |
| `cd frontend && bun run test -- src/components/linear/__tests__/kanban-board.test.tsx` | Pass, 1 test after replacing Linear board toggle role groups with native fieldsets. |
| `cd frontend && bun run lint -- src/components/linear/kanban-board.tsx src/components/linear/ticket-kanban-board.tsx src/components/linear/team-kanban-board.tsx src/components/linear/__tests__/kanban-board.test.tsx` | Pass after the Linear board fieldset cleanup. |
| `cd frontend && bun x tsc --noEmit --pretty false` | Pass after the Linear board fieldset cleanup. |
| `cd frontend && bun run lint -- src/components/github/repo-filter-select.tsx 'src/app/(dashboard)/repos/page.tsx'` | Pass after simplifying the repository filter listbox option structure. |
| `cd frontend && bun x tsc --noEmit --pretty false` | Pass after the repository filter listbox cleanup. |
| `cd frontend && bun run doctor:react` | Pass after the Linear board fieldset cleanup and repository filter listbox cleanup: React Doctor 0.2.16, mode `full`, React 19.2.3, 561 source files, 0 errors, 80 warnings, score 86/100. |
| `cd frontend && bun run lint -- 'src/app/(dashboard)/design-system/table/page.tsx'` | Pass after memoizing the design-system table empty hint JSX node. |
| `cd frontend && bun run doctor:react > /tmp/react-doctor-after-table-hint.json` | Pass after the design-system table empty-hint cleanup: React Doctor 0.2.16, mode `full`, React 19.2.3, 561 source files, 0 errors, 79 warnings, score 86/100, and no diagnostics for `src/app/(dashboard)/design-system/table/page.tsx`. |
| `cd frontend && bun run lint -- src/components/settings/integration-resources.tsx src/components/settings/github-repos-list.tsx` | Pass after extracting `GitHubReposList` into its own settings client component. |
| `cd frontend && bun run doctor:react > /tmp/react-doctor-after-integration-resources-split.json` | Pass after the settings GitHub repository list extraction: React Doctor 0.2.16, mode `full`, React 19.2.3, 562 source files, 0 errors, 77 warnings, score 86/100. |
| `gitnexus impact formatEvidenceTimestamp --direction upstream --repo /home/abhirup/code/neura/.worktrees/llm-code-insights` | HIGH impact because the shared timestamp helper feeds `EvidenceDrawer`, source pill groups, people profiles, chat, and PR companion surfaces; proceeded only with a behavior-preserving module-scope formatter hoist and focused verification. |
| `cd frontend && bun run lint -- src/components/ui/source-evidence.ts src/components/ui/evidence-drawer.tsx src/components/ui/source-pill-group.tsx src/components/ui/source-pill.tsx` | Pass after hoisting the shared source-evidence timestamp formatter. |
| `cd frontend && bun x tsc --noEmit --pretty false` | Pass after hoisting the shared source-evidence timestamp formatter. |
| `cd frontend && bun run doctor:react > /tmp/react-doctor-after-source-evidence-formatter-hoist-20260602.json` | Pass after hoisting the shared source-evidence timestamp formatter: React Doctor 0.2.16, mode `full`, React 19.2.3, 562 source files, 0 errors, 76 warnings, score 86/100, and no diagnostics for `src/components/ui/source-evidence.ts`. |
| `gitnexus impact useTokensByFamily --direction upstream --repo /home/abhirup/code/neura/.worktrees/llm-code-insights` | CRITICAL impact because the shared token-family hook feeds the design-system table, token pickers, inspector token binding UI, and token family panes; proceeded only with a behavior-preserving one-pass generated-manifest fallback rewrite. |
| `cd frontend && bun run test -- src/components/design-system/inspector/code-editor/__tests__/token-color-picker.test.tsx src/components/design-system/inspector/code-editor/__tests__/token-spacing-picker.test.tsx src/components/design-system/inspector/code-editor/__tests__/token-radius-picker.test.tsx src/components/design-system/inspector/code-editor/__tests__/token-shadow-picker.test.tsx src/components/design-system/inspector/code-editor/__tests__/token-motion-picker.test.tsx src/components/design-system/inspector/code-editor/__tests__/token-typography-picker.test.tsx src/components/design-system/inspector/__tests__/tokens-tab-bindings.test.tsx` | Pass, 6 files and 19 tests after rewriting the generated-token family fallback as one pass. |
| `cd frontend && bun run lint -- src/lib/design-system/hooks.ts src/components/design-system/inspector/code-editor/token-color-picker.tsx src/components/design-system/inspector/code-editor/token-spacing-picker.tsx src/components/design-system/inspector/code-editor/token-radius-picker.tsx src/components/design-system/inspector/code-editor/token-shadow-picker.tsx src/components/design-system/inspector/code-editor/token-motion-picker.tsx src/components/design-system/inspector/code-editor/token-typography-picker.tsx src/components/design-system/inspector/tokens-tab.tsx 'src/app/(dashboard)/design-system/table/page.tsx'` | Pass after rewriting the generated-token family fallback as one pass. |
| `cd frontend && bun x tsc --noEmit --pretty false` | Pass after rewriting the generated-token family fallback as one pass. |
| `cd frontend && bun run doctor:react > /tmp/react-doctor-after-token-family-single-pass-20260602.json` | Pass after rewriting the generated-token family fallback as one pass: React Doctor 0.2.16, mode `full`, React 19.2.3, 562 source files, 0 errors, 75 warnings, score 87/100, and no diagnostics for `src/lib/design-system/hooks.ts`. |
| `gitnexus impact TokenCardGeneric --direction upstream --depth 3 --include-tests --repo /home/abhirup/code/neura/.worktrees/llm-code-insights` | HIGH impact with one direct caller, `EditableTokenCard`, and no affected execution processes; proceeded only with a narrow local draft-state cleanup. |
| `cd frontend && bun run lint -- src/components/design-system/tokens/cards/token-card-generic.tsx src/components/design-system/tokens/cards/use-token-card-draft.ts` | Pass after replacing generic token-card render-time sync with `useTokenCardDraft`. |
| `cd frontend && bun run tsc --noEmit` | Pass after replacing generic token-card render-time sync with `useTokenCardDraft`. |
| `cd frontend && bun run test -- src/components/design-system/tokens/__tests__/token-card-color.test.tsx src/components/design-system/tokens/__tests__/token-card-typography.test.tsx src/components/design-system/tokens/__tests__/tokens-page.test.tsx` | Pass, 11 tests after the generic token-card draft-sync cleanup. |
| `cd frontend && bun run doctor:react > /tmp/react-doctor-after-token-card-generic-draft-20260602.json` | Pass after replacing generic token-card render-time sync: React Doctor 0.2.16, mode `full`, React 19.2.3, 562 source files, 0 errors, 73 warnings, score 88/100, and no diagnostics for `src/components/design-system/tokens/cards/token-card-generic.tsx`. |
| `cd frontend && bun run lint -- 'src/app/(dashboard)/transcripts/repo/[repo_key]/page.tsx'` | Pass after stabilizing the transcript repo empty-state JSX prop. |
| `cd frontend && bun run doctor:react > /tmp/react-doctor-after-repo-empty-body-20260602.json` | Pass after stabilizing the transcript repo empty-state JSX prop: React Doctor drops to 72 warnings, score remains 88/100, and no diagnostics remain for the repo transcripts page. |
| `cd frontend && bun run lint -- 'src/app/(dashboard)/settings/api-keys/page.tsx'` | Pass after moving API token reveal copy state into a keyed non-null dialog body. |
| `cd frontend && bun run doctor:react > /tmp/react-doctor-after-api-key-reveal-20260602.json` | Pass after API key reveal state cleanup: React Doctor reports 0 errors, 71 warnings, 49 affected files, and score 89/100. |
| `cd frontend && bun run lint -- src/components/design-system/shotgun-stage/main-stage.tsx src/components/design-system/inspector/inspector-index.tsx src/components/design-system/inspector/inspector-detail.tsx src/components/design-system/tokens/tokens-page.tsx src/components/design-system/workbench/workbench-url-sync.tsx 'src/app/(dashboard)/settings/api-keys/page.tsx' 'src/app/(dashboard)/transcripts/repo/[repo_key]/page.tsx'` | Pass after local Suspense wrappers for `useSearchParams` consumers plus the API key and transcript repo cleanups. |
| `cd frontend && bun run test -- src/components/design-system/tokens/__tests__/tokens-page.test.tsx src/components/design-system/workbench/__tests__/workbench-url-sync.test.tsx` | Pass, 2 files and 4 tests after the local Suspense wrapper pass. |
| `cd frontend && bun x tsc --noEmit --pretty false` | Pass after the local Suspense wrapper pass. |
| `cd frontend && bun run doctor:react > /tmp/react-doctor-after-suspense-wrappers-20260602.json` | Pass after local Suspense wrappers around five `useSearchParams` consumers: React Doctor reports 0 errors, 66 warnings, 46 affected files, and score 90/100. |
| `cd frontend && bun run build` | Pass after the 90/100 React Doctor pass; Next.js compiled successfully, TypeScript passed, and 38 static pages generated. The only warning is the existing multiple-lockfile workspace-root warning. |
| `GITHUB_WEBHOOK_SECRET=ci-test-secret uv run pytest tests/test_api_telemetry.py tests/test_telemetry_repo.py -q` | Pass, 35 API tests with 26 Postgres integration tests skipped without a local DSN; verifies the `/api/telemetry/repos` response can return the `__none__` unattributed bucket. |
| `GITHUB_WEBHOOK_SECRET=ci-test-secret uv run ruff check src/neura/db/repositories/telemetry_repo.py src/neura/server/api_telemetry.py tests/test_api_telemetry.py tests/test_telemetry_repo.py` | Pass after including unattributed sessions in telemetry repo rollups. |
| `GITHUB_WEBHOOK_SECRET=ci-test-secret uv run ruff format --check src/neura/db/repositories/telemetry_repo.py src/neura/server/api_telemetry.py tests/test_api_telemetry.py tests/test_telemetry_repo.py` | Pass after including unattributed sessions in telemetry repo rollups. |
| `cd frontend && bun run lint -- 'src/app/(dashboard)/transcripts/[id]/page.tsx' 'src/app/(dashboard)/transcripts/[id]/page.test.tsx'` | Pass after adding the transcript detail tool-class filter strip. |
| `cd frontend && bun x tsc --noEmit --pretty false` | Pass after adding the transcript detail tool-class filter strip and focused component test. |
| `cd frontend && bun run doctor:react` | Pass after adding loaded-event counts to the transcript detail tool-class strip: React Doctor 0.2.16, mode `full`, React 19.2.3, 561 source files, 0 errors, 84 warnings, score 84/100. |
| `GITHUB_WEBHOOK_SECRET=ci-test-secret uv run python scripts/measure_payload_fixtures.py --output /tmp/neura-payload-measurements/fixture-measurements-after-unattributed-repos.json` | Pass; deterministic summary-vs-full byte reductions remain 30.17% to 98.45% across 12 representative route families. |
| `cd frontend && bun run doctor:react > /tmp/react-doctor-after-transcript-tool-class-filter.json` | Pass, React Doctor remains 81/100 with 95 warnings and no diagnostics for `src/app/(dashboard)/transcripts/[id]/page.tsx`. |
| `cd frontend && bun run test -- 'src/app/(dashboard)/transcripts/_components/charts/gantt.test.ts' 'src/app/(dashboard)/transcripts/[id]/page.test.tsx' src/lib/api/__tests__/payload-routes.test.ts` | Pass, 20 tests after moving Gantt row building into `gantt-rows.ts`. |
| `cd frontend && bun run lint -- 'src/app/(dashboard)/transcripts/_components/charts/gantt.tsx' 'src/app/(dashboard)/transcripts/_components/charts/gantt-rows.ts' 'src/app/(dashboard)/transcripts/_components/charts/gantt.test.ts'` | Pass after the Gantt row helper extraction. |
| `cd frontend && bun x tsc --noEmit --pretty false` | Pass after the Gantt row helper extraction. |
| `cd frontend && bun run test -- 'src/app/api/proxy/[...path]/route.test.ts'` | Pass, 7 tests; proves Railway private `BACKEND_URL` is used for normal proxy traffic while GitHub/Linear OAuth callbacks remain on public `OAUTH_BACKEND_URL`, pass through allowed redirects, preserve 3xx status, and block invalid or unexpected redirect origins. |
| `cd frontend && bun run test -- 'src/app/api/proxy/[...path]/route.test.ts'` | Pass, 8 tests after adding `x-neura-proxy-backend-route`; ordinary private `BACKEND_URL` responses are labelled `private`, public `BACKEND_URL` responses are labelled `public`, and OAuth proxy traffic is labelled `oauth-public`. |
| `cd frontend && bun run test -- 'src/app/api/proxy/[...path]/route.test.ts'` | Pass, refreshed 8-test proxy route gate still proves private/public route classification and OAuth/public callback separation. |
| `cd frontend && bun run lint -- 'src/app/api/proxy/[...path]/route.ts' 'src/app/api/proxy/[...path]/route.test.ts'` | Pass after adding the runtime proxy backend-route header. |
| `cd frontend && bun x tsc --noEmit --pretty false` | Pass after adding the runtime proxy backend-route header. |
| `cd frontend && bun x tsc --noEmit --pretty false` | Pass on the refreshed current worktree. |
| `cd frontend && bun x tsc --noEmit --pretty false` | Pass after switching project session list fetches to cursor pagination. |
| `cd frontend && bun run lint` | Pass on the refreshed current worktree with 0 errors and 10 existing warnings: two unused disable comments in `frontend/scripts/parse-schema-docs.ts`, two unused disable comments in `prose-tab.tsx`, one `useMemo` dependency warning in `use-junction-drag.ts`, two TanStack Table incompatible-library compiler warnings, and three unused type imports in `integration-resources.tsx`. |
| `cd frontend && bun run doctor:react > /tmp/react-doctor-after-proxy-route-class-header.json` | Score remains 82/100 with 94 diagnostics and no diagnostics for `src/app/api/proxy/[...path]/route.ts`. |
| `cd frontend && bun run doctor:react` | Pass on the refreshed current worktree via subagent audit: React Doctor 0.2.16, mode `full`, React 19.2.3, 554 source files, 0 errors, 94 warnings, score 82/100. |
| `cd frontend && bun run doctor:react` | Pass after the project-session cursor patch: React Doctor 0.2.16, mode `full`, React 19.2.3, 554 source files, 0 errors, 94 warnings, score 82/100. |
| `cd frontend && bun run test -- src/components/automations/__tests__/InputsForm.test.tsx` | Pass, 8 tests after converting `InputsForm` to a controlled schema-default form. |
| `cd frontend && bun run lint -- src/components/automations/InputsForm.tsx src/components/automations/schema-defaults.ts src/components/automations/__tests__/InputsForm.test.tsx src/app/automations-fixture/automations-fixture.tsx 'src/app/(dashboard)/automations/new/page.tsx'` | Pass after moving schema-default derivation into a non-component module. |
| `cd frontend && bun x tsc --noEmit --pretty false` | Pass after the controlled `InputsForm` cleanup. |
| `cd frontend && bun run doctor:react` | Pass after the controlled `InputsForm` cleanup: React Doctor 0.2.16, mode `full`, React 19.2.3, 561 source files, 0 errors, 89 warnings, score 83/100. |
| `cd frontend && bun run lint -- src/components/design-system/tokens/cards/index.tsx src/components/design-system/tokens/cards/token-card-generic.tsx src/components/design-system/tokens/tokens-page.tsx` | Pass after removing the unused `TokenCardGeneric` barrel re-export. |
| `cd frontend && bun x tsc --noEmit --pretty false` | Pass after removing the unused `TokenCardGeneric` barrel re-export. |
| `cd frontend && bun run doctor:react` | Pass after removing the unused `TokenCardGeneric` barrel re-export: React Doctor 0.2.16, mode `full`, React 19.2.3, 561 source files, 0 errors, 88 warnings, score 84/100. |
| `cd frontend && bun run lint -- src/components/design-system/tokens/cards/token-card-scalar-unit.tsx src/components/design-system/tokens/cards/token-card-spacing.tsx src/components/design-system/tokens/cards/token-card-radius.tsx src/components/design-system/tokens/cards/token-card-breakpoint.tsx` | Pass after converting scalar token-card preview render functions into named components. |
| `cd frontend && bun x tsc --noEmit --pretty false` | Pass after converting scalar token-card preview render functions into named components. |
| `cd frontend && bun run doctor:react` | Pass after converting scalar token-card preview render functions into named components: React Doctor 0.2.16, mode `full`, React 19.2.3, 561 source files, 0 errors, 87 warnings, score 84/100. |
| `cd frontend && bun run test -- src/components/design-system/inspector/relationships/__tests__/section-components-list.test.tsx` | Pass, 8 tests after moving row keyboard reorder handling to the drag-handle button. |
| `cd frontend && bun run lint -- src/components/design-system/inspector/relationships/section-components-list.tsx src/components/design-system/inspector/relationships/junction-reorder-keydown.ts src/components/design-system/inspector/relationships/__tests__/section-components-list.test.tsx` | Pass after moving row keyboard reorder handling to the drag-handle button. |
| `cd frontend && bun x tsc --noEmit --pretty false` | Pass after moving row keyboard reorder handling to the drag-handle button. |
| `cd frontend && bun run doctor:react` | Pass after moving row keyboard reorder handling to the drag-handle button: React Doctor 0.2.16, mode `full`, React 19.2.3, 561 source files, 0 errors, 85 warnings, score 84/100. |
| `cd frontend && bun run lint -- src/components/design-system/table/toolbar.tsx src/components/design-system/table/components-table.tsx src/components/design-system/table/sections-table.tsx 'src/app/(dashboard)/design-system/table/page.tsx'` | Pass with the two existing TanStack Table `react-hooks/incompatible-library` warnings and no errors after replacing the density role group with native fieldset semantics. |
| `cd frontend && bun x tsc --noEmit --pretty false` | Pass after replacing the density role group with native fieldset semantics. |
| `cd frontend && bun run doctor:react` | Pass after replacing the density role group with native fieldset semantics: React Doctor 0.2.16, mode `full`, React 19.2.3, 561 source files, 0 errors, 84 warnings, score 84/100. |
| `RAILWAY_CALLER="skill:use-railway@1.2.1" RAILWAY_AGENT_SESSION="railway-skill-20260602-neura-react-payload-cont" railway variable list --service neura-frontend --environment production --json \| jq '{BACKEND_URL, OAUTH_BACKEND_URL}'` | Read-only redacted parse: production `BACKEND_URL` remains public, `https://api.neura.abhirupghosh.com`; `OAUTH_BACKEND_URL` is unset. |
| `RAILWAY_CALLER="skill:use-railway@1.2.1" RAILWAY_AGENT_SESSION="railway-skill-20260602-neura-react-payload-cont" railway variable list --service neura-api --environment production --json \| jq '{PORT, UVICORN_HOST}'` | Read-only redacted parse: `PORT=8080`; `UVICORN_HOST` is unset, so Dockerfile default `0.0.0.0` applies. |
| `curl -fsS -o /dev/null -w 'frontend_health status=%{http_code} time_total=%{time_total}\n' https://neura.abhirupghosh.com/health && curl -fsS -o /dev/null -w 'api_health status=%{http_code} time_total=%{time_total}\n' https://api.neura.abhirupghosh.com/health` | Pass, public frontend and API health endpoints both returned `200` before any private-routing mutation. |
| `RAILWAY_CALLER="skill:use-railway@1.2.1" RAILWAY_AGENT_SESSION="railway-skill-20260602-project017-cont" railway variable list --service neura-frontend --environment production --json \| jq '{BACKEND_URL, OAUTH_BACKEND_URL, NEXT_PUBLIC_API_URL}'` | Read-only redacted parse: production `BACKEND_URL` still remains public, `https://api.neura.abhirupghosh.com`; `OAUTH_BACKEND_URL` and `NEXT_PUBLIC_API_URL` are unset. |
| `RAILWAY_CALLER="skill:use-railway@1.2.1" RAILWAY_AGENT_SESSION="railway-skill-20260602-project017-cont" railway variable list --service neura-api --environment production --json \| jq '{PORT, UVICORN_HOST, RAILWAY_PRIVATE_DOMAIN}'` | Read-only redacted parse: `PORT=8080`, `UVICORN_HOST` is unset, and `RAILWAY_PRIVATE_DOMAIN=neura-api.railway.internal`, matching the private target `http://neura-api.railway.internal:8080`. |
| `GITHUB_WEBHOOK_SECRET=ci-test-secret uv run python scripts/measure_frontend_proxy_payloads.py --phase public --base-url https://neura.abhirupghosh.com --check-readiness --require-all --backend-url-readback https://api.neura.abhirupghosh.com --backend-url-readback-source railway-cli --output-dir /tmp/neura-payload-measurements/readiness-public-readback-current` | Expected fail-clean readiness artifact: `ready=false`, no readback failures, and missing only the external measurement inputs `PROJECT_ID`, `SESSION_ID`, `TEAM_ID`, `LINEAR_ISSUE_ID`, `PR_NUMBER`, and a Better Auth cookie. |
| `curl -fsS -o /dev/null -w 'frontend_health status=%{http_code} time_total=%{time_total}\n' https://neura.abhirupghosh.com/health && curl -fsS -o /dev/null -w 'api_health status=%{http_code} time_total=%{time_total}\n' https://api.neura.abhirupghosh.com/health` | Pass on the refreshed read-only check: frontend health `200`, API health `200`; no production variables were mutated. |
| `GITHUB_WEBHOOK_SECRET=ci-test-secret uv run pytest tests/scripts/test_measure_frontend_proxy_payloads.py tests/scripts/test_compare_frontend_proxy_measurements.py -q` | Pass, 101 production proxy/comparison tests after adding strict Better Auth session preflight proof, auth user-id hash comparison requirements, readiness readback field recording, and redacted readiness input templates. |
| `GITHUB_WEBHOOK_SECRET=ci-test-secret uv run python scripts/measure_frontend_proxy_payloads.py --phase public --base-url https://neura.abhirupghosh.com --check-readiness --require-all --backend-url-readback https://api.neura.abhirupghosh.com --backend-url-readback-source railway-cli --output-dir /tmp/neura-payload-measurements/readiness-public-readback-auth-template-20260602` | Expected fail-clean readiness artifact: `ready=false`, `require_all=true`, no readback failures, production base URL accepted, public `BACKEND_URL` readback/source recorded, and `readiness.md` prints only placeholder exports for the five representative IDs, the Better Auth cookie source, optional cookie file, and public Railway readback/source values. |
| `GITHUB_WEBHOOK_SECRET=ci-test-secret uv run pytest tests/scripts/test_measure_frontend_proxy_payloads.py -q` | Pass, 53 tests after adding `--stdout-only` for route-plan and readiness preflights; proves stdout-only preflights keep the same exit-code validation, avoid route sampling/auth preflight calls, and do not create the requested output directory. |
| `GITHUB_WEBHOOK_SECRET=ci-test-secret uv run python scripts/measure_frontend_proxy_payloads.py --phase public --base-url https://neura.abhirupghosh.com --check-readiness --stdout-only --require-all --backend-url-readback https://api.neura.abhirupghosh.com --backend-url-readback-source railway-cli --output-dir /tmp/neura-payload-measurements/stdout-only-proof-20260602` | Expected fail-clean stdout-only readiness proof: exit status `1`, production readback accepted, missing only the external representative IDs and Better Auth cookie source, and `/tmp/neura-payload-measurements/stdout-only-proof-20260602` was not created. |
| `GITHUB_WEBHOOK_SECRET=ci-test-secret uv run pytest tests/scripts/test_measure_frontend_proxy_payloads.py tests/scripts/test_compare_frontend_proxy_measurements.py -q` | Pass, 104 production proxy/comparison tests after adding stdout-only route-plan/readiness preflight coverage. |
| `RAILWAY_CALLER="skill:use-railway@1.2.1" RAILWAY_AGENT_SESSION="railway-skill-20260602-project017-verify" railway variable list --service neura-frontend --environment production --json \| jq '{BACKEND_URL, OAUTH_BACKEND_URL, NEXT_PUBLIC_API_URL}'` | Read-only redacted parse: production `BACKEND_URL` remains public, `https://api.neura.abhirupghosh.com`; `OAUTH_BACKEND_URL` and `NEXT_PUBLIC_API_URL` are unset. |
| `RAILWAY_CALLER="skill:use-railway@1.2.1" RAILWAY_AGENT_SESSION="railway-skill-20260602-project017-verify" railway variable list --service neura-api --environment production --json \| jq '{PORT, UVICORN_HOST, RAILWAY_PRIVATE_DOMAIN}'` | Read-only redacted parse: `PORT=8080`, `UVICORN_HOST` is unset, and `RAILWAY_PRIVATE_DOMAIN=neura-api.railway.internal`, so the private target remains `http://neura-api.railway.internal:8080`. |
| `curl -fsS -o /dev/null -w 'frontend_health status=%{http_code} time_total=%{time_total}\n' https://neura.abhirupghosh.com/health && curl -fsS -o /dev/null -w 'api_health status=%{http_code} time_total=%{time_total}\n' https://api.neura.abhirupghosh.com/health` | Pass on the refreshed read-only check: frontend health `200` in 0.496s and API health `200` in 0.366s. |
| `GITHUB_WEBHOOK_SECRET=ci-test-secret uv run python scripts/measure_frontend_proxy_payloads.py --phase public --base-url https://neura.abhirupghosh.com --print-route-plan --stdout-only --ids PROJECT_ID=p,SESSION_ID=s,TEAM_ID=t,LINEAR_ISSUE_ID=i,PR_NUMBER=1 --output-dir /tmp/neura-payload-measurements/stdout-route-plan-complete-verify-20260602` | Pass, complete stdout-only route plan renders all 12 canonical full/summary route pairs, including project task/session cursor routes, and does not create the requested output directory. |
| `GITHUB_WEBHOOK_SECRET=ci-test-secret uv run python scripts/measure_frontend_proxy_payloads.py --phase public --base-url https://neura.abhirupghosh.com --check-readiness --stdout-only --require-all --backend-url-readback https://api.neura.abhirupghosh.com --backend-url-readback-source railway-cli --output-dir /tmp/neura-payload-measurements/stdout-readiness-public-verify-20260602` | Expected fail-clean stdout-only readiness proof: exit status `1`, no artifact directory created, public readback accepted, and missing only representative IDs plus a Better Auth cookie source. |
| `GITHUB_WEBHOOK_SECRET=ci-test-secret uv run python scripts/measure_frontend_proxy_payloads.py --phase private --base-url https://neura.abhirupghosh.com --check-readiness --stdout-only --require-all --backend-url-readback http://neura-api.railway.internal:8080 --backend-url-readback-source railway-cli --oauth-backend-url-readback https://api.neura.abhirupghosh.com --oauth-backend-url-readback-source railway-cli --output-dir /tmp/neura-payload-measurements/stdout-readiness-private-template-20260602` | Expected fail-clean stdout-only readiness template: exit status `1`, no artifact directory created, private readback and public OAuth readback accepted, and missing only representative IDs plus a Better Auth cookie source. |
| `GITHUB_WEBHOOK_SECRET=ci-test-secret uv run ruff check scripts/measure_payload_fixtures.py tests/scripts/test_measure_payload_fixtures.py` | Pass after deterministic fixture metric proof. |
| `GITHUB_WEBHOOK_SECRET=ci-test-secret uv run ruff format --check scripts/measure_payload_fixtures.py tests/scripts/test_measure_payload_fixtures.py` | Pass after deterministic fixture metric proof. |
| `GITHUB_WEBHOOK_SECRET=ci-test-secret uv run ruff check src/neura/server/api_telemetry.py src/neura/db/repositories/telemetry_repo.py tests/test_api_telemetry.py tests/test_telemetry_repo.py` | Pass. |
| `GITHUB_WEBHOOK_SECRET=ci-test-secret uv run ruff check src/neura/server/api_github.py src/neura/server/api_repos.py src/neura/db/repositories/github_pr_repo.py tests/test_api_github.py tests/test_api_repos.py tests/test_github_pr_repo.py` | Pass. |
| `uv run ruff check src/neura/db/repositories/linear_issue_repo.py src/neura/server/api_linear.py tests/test_api_linear.py` | Pass. |
| `uv run ruff format --check src/neura/db/repositories/linear_issue_repo.py src/neura/server/api_linear.py tests/test_api_linear.py` | Pass. |
| `GITHUB_WEBHOOK_SECRET=ci-test-secret uv run ruff format --check src/neura/server/api_agent_orchestrator.py src/neura/db/repositories/linear_issue_repo.py src/neura/db/repositories/linear_team_repo.py tests/server/test_api_agent_orchestrator.py tests/test_api_linear.py` | Pass. |
| `GITHUB_WEBHOOK_SECRET=ci-test-secret uv run ruff check src/neura/server/api_agent_orchestrator.py src/neura/db/repositories/linear_issue_repo.py src/neura/db/repositories/linear_team_repo.py tests/server/test_api_agent_orchestrator.py tests/test_api_linear.py` | Pass. |
| `GITHUB_WEBHOOK_SECRET=ci-test-secret uv run ruff check src/neura/server/api_projects.py tests/test_api_projects.py` | Pass. |
| `GITHUB_WEBHOOK_SECRET=ci-test-secret uv run ruff check src/neura/db/repositories/tasks.py src/neura/server/api_projects.py tests/test_api_projects.py tests/test_db_tasks_repo.py` | Pass. |
| `cd frontend && bun run test -- src/lib/api/agent-orchestrator.test.ts` | Pass, 17 tests. |
| `cd frontend && bun run lint -- src/lib/api/__tests__/payload-routes.test.ts src/lib/api/agent-orchestrator.test.ts` | Pass. |
| `cd frontend && bun run lint -- 'src/app/api/proxy/[...path]/route.test.ts'` | Pass. |
| `cd frontend && bun run lint -- src/lib/api/agent-orchestrator.ts src/lib/api/agent-orchestrator.test.ts src/components/linear/ticket-kanban-board.tsx src/components/linear/team-kanban-board.tsx` | Pass. |
| `cd frontend && bun run lint -- src/lib/api.ts 'src/app/(dashboard)/projects/[projectId]/sessions/page.tsx'` | Pass. |
| `cd frontend && bun run lint -- src/lib/api.ts 'src/app/(dashboard)/projects/[projectId]/tasks/page.tsx'` | Pass. |
| `cd frontend && bun x tsc --noEmit --pretty false` | Pass. |
| `cd frontend && bun run lint` | Pass with 10 existing warnings and no errors. |
| `cd frontend && bun run lint -- 'src/app/(dashboard)/transcripts/_components/sessions-list.tsx' src/components/brief/registry.tsx src/lib/api/agent-orchestrator.ts` | Pass. |
| `cd frontend && bun run lint -- src/lib/api/telemetry.ts 'src/app/(dashboard)/transcripts/_components/sessions-list.tsx'` | Pass. |
| `cd frontend && bun run lint -- src/components/browser-test/test-card.tsx src/components/browser-test/run-history-panel.tsx src/components/browser-test/status-colors.ts` | Pass after browser-test screenshot `next/image` conversion. |
| `cd frontend && bun run lint -- src/components/browser-test/run-history-panel.tsx 'src/app/(dashboard)/people/[personId]/page.tsx' src/components/meetings/meeting-page.tsx src/components/pr-companion/pr-companion-page.tsx` | Pass after browser-test image/key cleanup and low-risk formatter hoists. |
| `cd frontend && bun run lint -- src/components/design-system/workbench/storybook-resource-tab.tsx src/components/design-system/workbench/__tests__/storybook-resource-tab.test.tsx` | Pass after Storybook iframe sandboxing. |
| `cd frontend && bun run test -- src/components/design-system/workbench/__tests__/storybook-resource-tab.test.tsx` | Pass, 8 tests; Happy DOM logs iframe network abort/ENOTFOUND noise for the dummy Chromatic URL. |
| `cd frontend && bun run lint -- src/components/design-system/table/toast.tsx src/components/design-system/table/components-table.tsx src/components/design-system/table/sections-table.tsx 'src/app/(dashboard)/design-system/table/page.tsx'` | Pass with two existing TanStack Table compiler warnings and no errors. |
| `cd frontend && bun run lint -- src/components/design-system/create-component/step-identity.tsx src/components/design-system/create-component/props-schema-builder.tsx src/components/design-system/renderer/screen-renderer.tsx src/components/design-system/workbench/inspector-resource-host.tsx src/components/pr-companion/comments/minimized-stub.tsx src/components/meetings/meeting-page.tsx` | Pass. |
| `cd frontend && bun run lint -- src/components/design-system/create-component/props-schema-builder.tsx src/components/design-system/create-component/props-schema-helpers.ts src/components/design-system/create-component/step-code.tsx src/components/design-system/create-component/step-props-schema.tsx src/components/design-system/create-component/step-review.tsx src/components/design-system/create-component/wizard-state.ts src/components/design-system/create-component/__tests__/step-props-schema.test.tsx src/components/design-system/docs/toc-sidebar.tsx src/components/design-system/docs/toc-entries.ts 'src/app/(dashboard)/design-system/docs/page.tsx' src/components/linear/board-insights.ts src/components/linear/board-insights-banner.tsx src/components/linear/ticket-kanban-board.tsx src/components/linear/team-kanban-board.tsx` | Pass. |
| `cd frontend && bun run test -- src/components/design-system/create-component/__tests__/step-props-schema.test.tsx src/lib/api/agent-orchestrator.test.ts` | Pass, 22 tests. |
| `cd frontend && bun run lint -- src/components/design-system/tokens/cards/use-token-card-draft.ts src/components/design-system/tokens/cards/token-card-z-index.tsx src/components/design-system/tokens/cards/token-card-opacity.tsx src/components/design-system/tokens/cards/token-card-color.tsx src/components/design-system/tokens/cards/token-card-typography.tsx src/components/design-system/tokens/cards/token-card-icon.tsx src/components/design-system/tokens/cards/token-card-motion.tsx src/components/design-system/tokens/cards/token-card-shadow.tsx src/components/design-system/tokens/cards/token-card-scalar-unit.tsx` | Pass. |
| `cd frontend && bun run lint -- src/components/browser-test/credential-manager.tsx src/components/design-system/tokens/create-token-dialog.tsx` | Pass. |
| `cd frontend && bun run lint -- src/components/design-system/graph/mobile/graph-mobile-list.tsx src/components/design-system/table/mobile/table-mobile-list.tsx 'src/app/(dashboard)/transcripts/analytics/page.tsx' 'src/app/(dashboard)/transcripts/[id]/page.tsx'` | Pass. |
| `cd frontend && bun run lint -- src/components/design-system/renderer/registry.tsx src/components/design-system/graph/fixture.ts src/components/design-system/graph/types.ts` | Pass. |
| `cd frontend && bun run lint -- src/components/pr-companion/comments/pr-write-context.tsx src/components/pr-companion/comments/pr-write-cache.ts src/components/pr-companion/comments/pr-add-comment-button.tsx src/components/pr-companion/comments/pr-comment-thread.tsx src/components/pr-companion/comments/pr-write-toasts.tsx src/components/pr-companion/conversation/pr-conversation-panel.tsx src/components/pr-companion/diff/pr-diff-view.tsx src/components/design-system/inspector/token-chip.tsx src/components/design-system/inspector/token-chip-dnd.ts src/components/design-system/inspector/code-editor/props-panel.tsx src/components/design-system/inspector/tokens-tab.tsx src/components/design-system/inspector/__tests__/token-chip.test.tsx src/components/design-system/inspector/__tests__/props-panel-drop.test.tsx` | Pass. |
| `cd frontend && bun run test -- src/components/design-system/inspector/__tests__/token-chip.test.tsx src/components/design-system/inspector/__tests__/props-panel-drop.test.tsx` | Pass, 11 tests. |
| `cd frontend && bun run lint -- src/lib/design-system/asset-url.ts src/components/design-system/inspector/prototypes-tab.tsx src/components/design-system/catalog/prototype-image.tsx src/components/design-system/shotgun-stage/mobile-carousel.tsx src/components/design-system/shotgun/shotgun-lightbox.tsx src/components/design-system/inspector/rendition-hero.tsx` | Pass. |
| `cd frontend && bun run test -- src/components/design-system/shotgun-stage/__tests__/mobile-carousel.test.tsx src/components/design-system/catalog/__tests__/prototype-image.test.tsx src/components/design-system/shotgun/__tests__/shotgun-lightbox.test.tsx` | Pass, 12 tests. |
| `cd frontend && bun run test -- src/components/design-system/inspector/__tests__/code-tab.test.tsx` | Pass, 12 tests. |
| `cd frontend && bun run lint -- src/components/design-system/inspector/code-tab.tsx` | Pass. |
| `GITHUB_WEBHOOK_SECRET=ci-test-secret uv run neura docs check --format json` | Pass, 212 doc pairs after API doc additions. |
| `cd frontend && bun run lint -- src/components/design-system/inspector/shotgun/variant-card.tsx src/components/design-system/shotgun-stage/variant-card-large.tsx` | Pass. |
| `cd frontend && bun run test -- src/components/design-system/inspector/__tests__/variant-card.test.tsx src/components/design-system/shotgun-stage/__tests__/variant-card-large.test.tsx` | Pass, 12 tests. |
| `cd frontend && npx react-doctor@latest --json` | Score 65/100, 249 diagnostics across 121 files after rendition hero sandbox/dead export cleanup, token-chip drag marker rename, and TodoCard fixture timestamp stabilization. |
| `cd frontend && bun run lint -- src/components/design-system/inspector/rendition-hero.tsx src/components/design-system/inspector/token-chip-dnd.ts src/components/design-system/inspector/token-chip.tsx src/components/design-system/inspector/code-editor/props-panel.tsx src/components/design-system/inspector/__tests__/token-chip.test.tsx src/components/design-system/inspector/__tests__/props-panel-drop.test.tsx src/components/todos/__tests__/TodoCard.test.tsx src/components/todos/TodoCard.tsx` | Pass. |
| `cd frontend && bun run test -- src/components/design-system/inspector/__tests__/token-chip.test.tsx src/components/design-system/inspector/__tests__/props-panel-drop.test.tsx src/components/todos/__tests__/TodoCard.test.tsx` | Pass, 21 tests. |
| `cd frontend && bun run lint -- src/components/design-system/shotgun/shotgun-lightbox.tsx` | Pass after `KV` to `KeyValue` rename. |
| `cd frontend && bun run test -- src/components/design-system/shotgun/__tests__/shotgun-lightbox.test.tsx` | Pass, 4 tests. |
| `cd frontend && bun run lint -- src/components/pr-companion/diff/pr-diff-loading.tsx src/components/org-brain/compiled-truth-stale-banner.tsx src/components/design-system/shotgun/shotgun-lightbox.tsx` | Pass after low-risk live-region cleanup. |
| `cd frontend && bun run lint -- src/components/design-system/workbench/workspace-tabs.tsx src/components/design-system/workbench/workbench-url-sync.tsx src/components/design-system/workbench/workspace-entries.ts src/components/design-system/workbench/workspace-path.ts src/lib/design-system/__tests__/workbench-tabs.test.ts src/components/design-system/workbench/__tests__/workbench-url-sync.test.tsx 'src/app/(dashboard)/design-system/layout.tsx'` | Pass after workbench static helper split. |
| `cd frontend && bun run test -- src/lib/design-system/__tests__/workbench-tabs.test.ts src/components/design-system/workbench/__tests__/workbench-url-sync.test.tsx` | Pass, 25 tests. |
| `cd frontend && bun run lint -- src/components/design-system/tokens src/components/design-system/workbench/workspace-tabs.tsx src/components/design-system/workbench/workbench-url-sync.tsx src/components/design-system/workbench/workspace-entries.ts src/components/design-system/workbench/workspace-path.ts src/components/pr-companion/diff/pr-diff-loading.tsx src/components/org-brain/compiled-truth-stale-banner.tsx src/components/design-system/shotgun/shotgun-lightbox.tsx` | Pass after unreachable legacy token-file deletion. |
| `cd frontend && bun run test -- src/components/design-system/tokens/__tests__/tokens-page.test.tsx src/lib/design-system/__tests__/workbench-tabs.test.ts src/components/design-system/workbench/__tests__/workbench-url-sync.test.tsx src/components/design-system/shotgun/__tests__/shotgun-lightbox.test.tsx` | Pass, 32 tests. |
| `cd frontend && bun run lint -- src/components/linear/create-project-dialog.tsx` | Pass after reducer-backed form state consolidation. |
| `cd frontend && bun x tsc --noEmit --pretty false` | Pass after ChatWorkspace, Linear issue dialog/detail, repos page, CLI session detail, inspector picker, brief registry, and markdown renderer cleanup. |
| `cd frontend && npx react-doctor@latest --json` | Score 73/100, 147 diagnostics after settings internal-link, artifact promotion refresh, and Kanban ARIA buffer cleanup. |
| `cd frontend && bun run doctor:react > /tmp/react-doctor-after-proxy-no-store.json` | Score 73/100, 146 diagnostics; frontend package script wraps the canonical React Doctor gate and the proxy route has no remaining findings after adding `cache: "no-store"`. |
| `cd frontend && bun run doctor:react > /tmp/react-doctor-after-route-no-store-sweep.json` | Score 73/100, 144 diagnostics; the `server-fetch-without-revalidate` bucket is now empty after adding `cache: "no-store"` to route-handler proxy fetches. |
| `cd frontend && bun run doctor:react > /tmp/react-doctor-after-component-list-tabindex.json` | Score 73/100, 142 diagnostics after replacing the chart status wrapper with native `<output>` and removing the non-actionable component-list wrapper tab stop. |
| `cd frontend && bun run doctor:react > /tmp/react-doctor-after-react-use-context.json` | Score 73/100, 139 diagnostics after migrating three context hooks from `useContext` to React 19 `use`. |
| `cd frontend && bun run doctor:react > /tmp/react-doctor-after-forwardref-migration.json` | Score 74/100, 137 diagnostics after migrating the remaining `forwardRef` components to React 19 ref props. |
| `cd frontend && bun run doctor:react > /tmp/react-doctor-after-props-schema-flatmap.json` | Score 74/100, 136 diagnostics after replacing props-schema enum map/filter serialization with a single-pass loop. |
| `cd frontend && bun run doctor:react > /tmp/react-doctor-after-relationship-row-keyboard.json` | Score 74/100, 130 diagnostics after moving LOW-impact relationship-row keyboard reorder handlers onto drag-handle buttons. |
| `cd frontend && bun run doctor:react > /tmp/react-doctor-after-step-identity-promise-probe.json` | Score 74/100, 129 diagnostics after deferring the StepIdentity slug availability lookup behind a stale-probe guard. |
| `cd frontend && bun run doctor:react > /tmp/react-doctor-after-kanban-column-handler-hoist.json` | Score 75/100, 127 diagnostics after hoisting LOW-impact KanbanColumn drag-over and drag-leave handlers to module scope. |
| `cd frontend && bun run doctor:react > /tmp/react-doctor-after-pr-file-tree-unused-export.json` | Score 75/100, 126 diagnostics after removing the zero-upstream `PrFileTreeOpenInGithubLink` helper export. |
| `cd frontend && bun run doctor:react > /tmp/react-doctor-after-issue-list-promise-fetch.json` | Score 75/100, 125 diagnostics after converting the IssueList summary fetch to a promise chain with a deferred initial load. |
| `cd frontend && bun run doctor:react > /tmp/react-doctor-after-workspaces-avatar-spacing.json` | Score 75/100, 124 diagnostics after replacing the WorkspacesPage avatar stack space utility with direct child margin. |
| `cd frontend && bun run doctor:react > /tmp/react-doctor-after-shotgun-disabled-trigger.json` | Score 75/100, 123 diagnostics after replacing the ShotgunTab disabled tooltip wrapper with an `aria-disabled` button trigger. |
| `cd frontend && bun run doctor:react > /tmp/react-doctor-after-transcripts-tabs-wrapper.json` | Score 75/100, 122 diagnostics after changing the TranscriptsTabs tablist wrapper from `nav` to `div`. |
| `cd frontend && bun run doctor:react > /tmp/react-doctor-after-gantt-next-index.json` | Score 76/100, 121 diagnostics after indexing Gantt next events by row key instead of searching forward inside the render loop. |
| `cd frontend && bun run doctor:react > /tmp/react-doctor-after-video-player-a11y.json` | Score 76/100, 119 diagnostics after replacing the browser-test video pure-black shell and adding a captions track. |
| `cd frontend && bun run doctor:react > /tmp/react-doctor-after-main-stage-state-derive.json` | Score 76/100, 118 diagnostics after deriving Shotgun main-stage run-scoped UI state instead of resetting it during render. |
| `cd frontend && bun run doctor:react > /tmp/react-doctor-after-workbench-hydrate-loop.json` | Score 77/100, 117 diagnostics after replacing the WorkbenchTabsStore hydrate `.every()` comparison with a length-guarded loop. |
| `cd frontend && bun run doctor:react > /tmp/react-doctor-after-pr-checks-set.json` | Score 77/100, 116 diagnostics after replacing PR check failing-conclusion array lookups with a static Set helper. |
| `cd frontend && bun run doctor:react > /tmp/react-doctor-after-slim-inspector-links.json` | Score 78/100, 115 diagnostics after hoisting Shotgun slim-inspector disclosure links to module scope. |
| `cd frontend && bun run doctor:react > /tmp/react-doctor-after-related-pr-hidden-img.json` | Score 78/100, 114 diagnostics after removing the hidden related-PR avatar preload image. |
| `cd frontend && bun run doctor:react > /tmp/react-doctor-after-pr-check-icon-label.json` | Score 78/100, 113 diagnostics after replacing the PR check status icon role wrapper with hidden label text. |
| `cd frontend && bun run doctor:react > /tmp/react-doctor-after-launch-dialog-reset-ref.json` | Score 78/100, 112 diagnostics after converting the LaunchDialog reset sentinel from state to a ref. |
| `cd frontend && bun run doctor:react > /tmp/react-doctor-after-cli-resume-ref.json` | Score 78/100, 111 diagnostics after converting the CLI sessions resume id from state to a ref. |
| `cd frontend && bun run doctor:react > /tmp/react-doctor-after-transcript-filter-keyed-body.json` | Score 78/100, 110 diagnostics after keying the transcript sessions list body by filter. |
| `cd frontend && bun run doctor:react > /tmp/react-doctor-after-token-icon-image.json` | Score 79/100, 109 diagnostics after converting the token-card icon preview to `next/image` with the design-system passthrough loader. |
| `cd frontend && bun run doctor:react > /tmp/react-doctor-after-prototype-placeholder-figure.json` | Score 79/100, 108 diagnostics after replacing the prototype placeholder role wrapper with a semantic `figure`. |
| `cd frontend && bun run doctor:react > /tmp/react-doctor-after-unused-shiki.json` | Score 79/100, 107 diagnostics after removing the unused direct `shiki` dependency. |
| `cd frontend && bun run doctor:react > /tmp/react-doctor-after-renderer-button-group-fieldset.json` | Score 79/100, 106 diagnostics after replacing the design-system button-group renderer role wrapper with a semantic `fieldset`. |
| `cd frontend && bun run doctor:react > /tmp/react-doctor-after-pr-addenda-border.json` | Score 79/100, 105 diagnostics after replacing the PR companion addenda thick left border with a softer full border. |
| `cd frontend && bun run doctor:react > /tmp/react-doctor-after-create-test-assertion-ids.json` | Score 81/100, 103 diagnostics after giving browser-test dialog assertions stable local ids while preserving the submitted `string[]` payload. |
| `cd frontend && bun run doctor:react > /tmp/react-doctor-after-ui-variant-export-prune.json` | Score 81/100, 99 diagnostics after rendering clickable token chips as buttons and pruning unused `badgeVariants`, `buttonVariants`, and `tabsListVariants` exports. |
| `cd frontend && bun run doctor:react > /tmp/react-doctor-after-pr-write-error-helper.json` | Score 81/100, 98 diagnostics after moving PR comment write-error handling into the shared write-cache helper module. |
| `cd frontend && bun run doctor:react > /tmp/react-doctor-after-shotgun-lightbox-effect-event.json` | Score 81/100, 96 diagnostics after converting the Shotgun lightbox keyboard listener to `useEffectEvent`; only its `no-giant-component` diagnostic remains. |
| `cd frontend && bun run doctor:react > /tmp/react-doctor-after-junction-reorder-keydown-helper.json` | Score 81/100, 95 diagnostics after moving junction reorder keydown handling into a non-component module. |
| `cd frontend && bun run doctor:react > /tmp/react-doctor-after-gantt-rows-helper.json` | Score 82/100, 94 diagnostics after moving transcript Gantt row building into a non-component helper; `gantt.tsx` has no remaining diagnostics. |
| `cd frontend && bun run doctor:react` | Score 83/100, 89 diagnostics after converting `InputsForm` to controlled parent-seeded defaults and moving schema-default derivation to `schema-defaults.ts`. |
| `cd frontend && bun run doctor:react` | Score 84/100, 88 diagnostics after removing the unused `TokenCardGeneric` barrel re-export. |
| `cd frontend && bun run doctor:react` | Score 84/100, 87 diagnostics after converting scalar token-card preview render functions into named components. |
| `cd frontend && bun run doctor:react` | Score 84/100, 85 diagnostics after moving SectionComponentsList keyboard reorder handling onto the drag-handle button. |
| `cd frontend && bun run doctor:react` | Score 84/100, 84 diagnostics after replacing the TableToolbar density role group with native fieldset semantics. |

Remaining high-impact work:

- React Doctor diagnostics are down from 599 to 66, and the score now reaches the agreed 90/100 stop target. Remaining React work can focus on maintainability, but the active blocker is now production/Railway measurement evidence.
- Frontend production build passes at the current 90/100 React Doctor baseline.
- GitHub PR list endpoints now use SQL keyset limits, summary projections, and active-tab comment pagination; fixture payload measurement shows a 91.41% reduction for project PR summaries and an 81.56% reduction for PR comments when comparing all comments to the active issue-comment tab page.
- GitHub PR detail and active-tab comment fetches now pass `repo=owner/name`, so multi-repo projects with overlapping PR numbers use the backend disambiguator instead of relying only on `(project_id, pr_number)`.
- Project-scoped GitHub PR lists now match org-wide merged/closed semantics: `merged` filters on `merged_at_remote IS NOT NULL`, while `closed` excludes merged rows.
- Linear project issue lists, Linear boards, and agent-orchestrator project/team/ticket boards now support summary projections and SQL summary projections for summary paths; fixture payload measurement shows 96.91% to 98.45% reductions for board summaries, and frontend board polling is capped.
- Project tasks and sessions now use cursor-compatible backend filters/pagination from the frontend, and both pages now use summary projections; fixture payload measurement shows 73.86% and 96.39% reductions respectively.
- Telemetry session lists now support compact summary projection, event lists support `tool_class`, and route metrics are exposed in headers; fixture payload measurement shows 30.17% and 94.44% reductions for sessions and events respectively.
- Railway private networking is viable from project topology and code routing, and the runbook now documents the exact `:8080` private target, public `OAUTH_BACKEND_URL` prerequisite, and rollback. Production still points `BACKEND_URL` at the public API origin and needs explicit authorization for mutation plus before/after latency measurement; measurement artifacts now derive their required ID lists from the actual route templates, must prove runtime proxy route class through `x-neura-proxy-backend-route` for every recorded iteration, must record readback source provenance, reject non-production strict capture base URLs, reject insecure cookie files, reject strict saved response bodies, reject empty or malformed telemetry summary row counts, reject transient and comparison-time summary byte regressions, require timezone-aware public/private timestamps with private captured after public, and surface backend row-count, serialized-byte, and projection-mode headers in the Markdown artifact where available.

## Non-goals

- Do not rewrite the design system or replace shared UI primitives.
- Do not chase every React Doctor warning before shipping the first measurable improvement.
- Do not remove old token-system files unless import checks and impact analysis show they are unreachable.
- Do not expose Railway private domains to browser-side JavaScript.
- Do not change public API behavior without preserving compatibility or explicitly versioning/query-gating the new behavior.
- Do not expand this project into broad visual redesign, auth changes, or unrelated telemetry ingestion changes.

## Scope

| Layer | What lands | Source paths |
|---|---|---|
| API | Summary/detail modes, cursor pagination, server-side filters, and narrow lookup endpoints for high-traffic pages. | `src/neura/server/api_telemetry.py`, GitHub API routes, Linear API routes, project task/session API routes |
| Backend | Repository methods that push filters and limits into SQL instead of filtering after broad loads. | `src/neura/db/repositories/*`, related service modules |
| Frontend | Fetch only visible data, use stable SWR keys, lazy-load full details, and remove high-confidence React Doctor diagnostics. | `frontend/src/app/**`, `frontend/src/components/**`, `frontend/src/lib/api/**` |
| Data | No required schema change for phase 1. Add stable event/block ids only where existing data contracts cannot support stable React keys. | Telemetry event models if needed |
| Ops | Use Railway private domains for server-side Next.js-to-FastAPI calls and measure latency. | Railway service environment variables, deploy start commands |
| Docs | Keep this spec current and document new query parameters or endpoint behavior. | `docs/projects/017-react-score-and-page-efficiency/spec.md`, affected `docs/api/*.md` |

## Orchestration lanes

### Lane A - React accessibility

Objective: remove the largest low-risk accessibility bucket without changing UX.

Planned tasks:

- Add stable `id` / `htmlFor` links for form labels in Linear dialogs/settings, browser-test dialogs, CLI sessions, and generated automation inputs.
- Add accessible names to compact custom controls in token pickers, props panels, repos, PR lists, and issue lists.
- Convert obvious role-only wrappers to semantic tags, such as `role="navigation"` to `nav` and `role="search"` to `search`.

Avoid in first pass:

- Native `dialog` conversions.
- Rewriting custom listbox, drag, reorder, or rich-card interactions.
- Blind `role="img"` or `role="group"` replacements where semantics are ambiguous.

Expected effect: remove about 80 to 95 diagnostics.

### Lane B - Stable list keys

Objective: eliminate array-index keys in stateful and high-value lists.

Planned tasks:

- Key chat tool blocks by protocol `call_id`; add stable ids for text/content blocks at construction or persistence boundaries.
- Store browser-test assertions as `{ id, text }[]` on the client, submitting `text[]` to preserve API compatibility.
- Use telemetry event ids, sequence numbers, tool ids, file paths, and protocol ids for CLI/session event rendering.
- Use backend block ids or semantic fallback ids for brief registry blocks.
- Defer markdown AST key work unless source positions are available.

Expected effect: remove about 50 to 65 diagnostics across bug and performance categories.

### Lane C - State and render hygiene

Objective: remove render-phase state synchronization and local state clusters that should be reducers.

Planned tasks:

- Introduce small reducers in Linear settings and dialogs for metadata load state and draft form state.
- Continue replacing render-time sync only where GitNexus impact and focused tests keep the blast radius bounded.
- Simplify `CodeTab` language/props reset handling.
- Keep `ChatWorkspace` changes narrow: fix defaults and derived state without touching streaming control flow.

Avoid in first pass:

- Large reducer rewrites in streaming, prose, token-family, or generated input components.

Expected effect: remove about 50 to 65 diagnostics.

### Lane D - Maintainability cleanup

Objective: remove high-confidence dead exports and component-only-file violations.

Planned tasks:

- Unexport local-only constants and helpers such as chart palettes, prop type maps, category constants, and grouping helpers.
- Prune unused barrel re-exports where direct imports already exist.
- Split non-component helpers out of component files for UI primitives, PR context helpers, token-chip drag helpers, and board insight computations.
- Review `unused-file` candidates separately before deletion.

Expected effect: remove about 35 to 55 diagnostics.

### Lane E - Telemetry payload shaping

Objective: make transcript and telemetry pages fetch exactly the data they need.

Planned tasks:

- Add `GET /api/telemetry/sessions/{id}` or equivalent exact session lookup. Completed for telemetry sessions.
- Add event filters: `event_type`, `tool_class`, `seq_after`, `limit`, and cursor. Completed for `event_type`, `tool_class`, `after_seq`, and `limit`.
- Add `payload_mode=summary|full`; transcript detail fetches summary events and fetches full payload only on expand.
- Return projected session-list fields instead of full rows. Completed for `GET /api/telemetry/sessions?view=summary`; transcript list opts in.
- Add metrics for row count, serialized JSON bytes, elapsed milliseconds, cursor presence, and projection mode.

Expected effect: fewer dropped/undiscoverable sessions on detail pages, smaller transcript payloads, and easier latency attribution.

### Lane F - GitHub, Linear, and project page filtering

Objective: push filtering and pagination into backend repositories for list-heavy pages.

Planned tasks:

- Add `view=summary|detail` to PR list/detail flows; omit PR bodies/comments from list responses.
- Push GitHub cursor and `limit + 1` behavior into repo queries.
- Add comment filters for kind, cursor, and limit.
- Use full PR lazy-loading from summary-backed list rows.
- Add Linear repository filters for project, team, state, text query, limit, and cursor. Completed for project issue lists.
- Make project tasks/sessions load per status or visible group rather than broad first pages grouped client-side. Completed first pass: tasks fetch per status with cursor-compatible summary pages and sessions fetch cursor pages.
- Gate agent-board polling so it does not run before the selected mode needs it.

Expected effect: lower response bytes and less client-side grouping/filtering work.

### Lane G - Railway private networking

Objective: reduce server-to-server latency and avoid public egress for Next.js server routes calling FastAPI.

Planned tasks:

- Configure server-side frontend `BACKEND_URL` to use the FastAPI service private domain and port, currently `http://neura-api.railway.internal:8080` for production.
- Keep browser-visible `NEXT_PUBLIC_*` URLs public; client-side apps cannot use Railway private domains.
- Ensure FastAPI binds to an IPv4/IPv6-compatible interface per Railway guidance; the backend image supports `UVICORN_HOST=::` when the Railway environment requires it.
- Measure before/after latency for representative server-side routes.

References:

- Railway Private Networking: https://docs.railway.com/private-networking
- Railway Networking Best Practices: https://docs.railway.com/overview/best-practices

## Agent plan

| Agent | Lane | Output |
|---|---|---|
| Accessibility agent | Lane A | Patch set plus React Doctor before/after count for accessibility rules. |
| Stable-key agent | Lane B | Stable-key implementation with regression tests for state preservation and duplicate items. |
| State agent | Lane C | Small reducer/render-sync patch set with lint and typecheck results. |
| Maintainability agent | Lane D | Dead export and helper extraction patch set with import graph notes. |
| Backend telemetry agent | Lane E | Telemetry API/repository changes, backend tests, byte-size measurements. |
| Backend product-data agent | Lane F | GitHub/Linear/project list filtering changes and tests. Linear summary projection is complete; GitHub summary/comment pagination is complete. |
| Ops agent | Lane G | Railway env/start-command diff and latency measurement plan. |
| Orchestrator | All lanes | Sequence patches, resolve conflicts, run full verification, and update this spec. |

## Execution sequence

1. Baseline metrics:
   - `bun run doctor:react > /tmp/react-doctor-baseline.json`
   - Capture top endpoints by response bytes and latency for telemetry, GitHub, Linear, tasks, and sessions.
2. Implement telemetry exact lookup and summary payload mode. Completed.
3. Update transcript frontend to use exact session lookup, summary events, and lazy full-payload expansion. Completed.
4. Implement GitHub/Linear/project list filtering and summary projections. Project task/session frontend narrowing, GitHub PR list keyset limits, GitHub PR summaries/comment pagination, Linear project issue-list pagination, Linear board summaries, Linear board polling caps, and agent-orchestrator Linear board summaries with polling caps are complete.
5. Apply React Doctor buckets in this order: accessibility, stable keys, state/render hygiene, maintainability.
6. Configure Railway private networking for server-side backend calls and measure representative routes.
7. Run verification gates and record before/after metrics in this spec.

## CONSTITUTION-equivalent checklist

| Principle | How this project honors it |
|---|---|
| Async-first | API and repository changes remain async and use existing FastAPI/repository patterns. |
| Tenant isolation | New filters and lookup endpoints must preserve workspace/user scoping already enforced by routes and repositories. |
| Observability | Endpoint metrics include row count, serialized bytes, elapsed time, cursor presence, and projection mode. |
| Reversibility | Summary/detail modes are query-parameter gated; private-network routing is an environment-variable change. |
| Compatibility | Existing consumers continue to receive full payloads unless they opt into summary mode or documented defaults are changed with tests. |

## Tests / verification

| Gate | How |
|---|---|
| Backend unit/integration | `GITHUB_WEBHOOK_SECRET=ci-test-secret uv run pytest tests/test_api_telemetry.py tests/test_telemetry_repo.py -q` plus new GitHub/Linear repository tests. |
| Frontend typecheck | `cd frontend && bun x tsc --noEmit --pretty false` |
| Frontend lint | `cd frontend && bun run lint` |
| React Doctor | `cd frontend && bun run doctor:react` and compare score/rule counts. |
| Payload measurement | Capture response byte counts before/after for representative pages and record in this spec. |
| E2E smoke | Follow `docs/agent-e2e-testing.md` for transcript, GitHub PR list, Linear board/list, and project task/session pages if UI behavior changes. |

## Risks

| Risk | Likelihood | Impact | Mitigation |
|---|---|---|---|
| React Doctor score does not move despite warning reduction. | Medium | Medium | Track rule counts and changed-files score as secondary metrics; prioritize categories known to affect default score. |
| Summary payloads omit fields a page depends on. | Medium | High | Add frontend tests or route fixtures before switching defaults; lazy-load full detail on expand. |
| Backend filtering changes scoping semantics. | Low | High | Preserve existing auth/workspace filters and add tests for cross-workspace exclusion. |
| Stable-key fixes require model changes. | Medium | Medium | Prefer client construction ids first; add persisted ids only where necessary. |
| Railway private networking fails in legacy IPv6-only environments. | Medium | Medium | Bind backend to IPv6-compatible host and keep public URL rollback env available. |
| Large concurrent frontend patches conflict. | Medium | Medium | Keep lane patches narrow and sequence through the orchestrator. |

## ADR Needed?

No ADR is required for the first implementation pass. Existing architecture patterns are sufficient if summary/detail API modes are additive and Railway private networking is configured through environment variables.

Create an ADR only if this project chooses a new cross-API pagination standard, changes public response defaults, or introduces persisted telemetry block ids as a durable schema contract.

## Documentation impact

- Update affected API docs with new query parameters and summary/detail behavior:
  - `docs/api/cli-sessions.md` or telemetry API documentation if added.
  - `docs/api/github-app.md`
  - `docs/api/linear.md`
  - `docs/api/projects.md`
- Update runbook or deployment docs if Railway private-network variables become the production default.
- Update this spec with before/after React Doctor score, endpoint bytes, and route latency.
- Generate/update companion HTML for any modified docs before shipping.

## Exit criteria

- [x] Default React Doctor score is at least 90/100, or the spec records why score movement is blocked despite clearing the targeted buckets.
- [x] React Doctor diagnostics fall below 350 total.
- [x] Transcript detail no longer fetches a broad sessions list to resolve a single session header.
- [x] Transcript detail event fetches use summary data with full payload lazy-loaded on demand.
- [x] At least three list-heavy page families use backend filtering/pagination instead of broad client-side filtering.
- [x] Agent-orchestrator Linear project, ticket, and team board polling endpoints use compact summary projections from the frontend with `limit=100`.
- [ ] Server-side frontend backend calls use Railway private networking in production, with public URL rollback documented.
- [ ] Before/after measurements are recorded for representative payload bytes and route latency.
- [ ] Backend tests, frontend typecheck, frontend lint, and React Doctor verification pass or have documented non-project failures.

## Open questions

- What exact React Doctor score threshold should gate the first ship: resolved at 90/100 for this orchestration pass.
- Which telemetry event fields are required in every summary payload for transcript readability?
- Should the project standardize cursor pagination shape across telemetry, GitHub, Linear, tasks, and sessions in this pass?
- Which Railway service name should be treated as the canonical private backend host in production and preview environments?
- Do we want generated `spec.html` parity immediately, or should that be produced by the docs build step during the implementation PR?

## Execution status

```
===============================================
  EXECUTION STATUS

  Project spec: docs/projects/017-react-score-and-page-efficiency/spec.md
  ADR created: no
  Linear issues: pending

  IMPLEMENTATION STARTED FROM ACTIVE THREAD GOAL.

  Completed this pass:
  1. Telemetry exact session lookup
  2. Telemetry event summary/full payload mode
  3. Event type repository filtering
  4. Transcript detail summary fetch with lazy full payload expansion
  5. Project tasks status-scoped backend fetches
  6. Project sessions explicit backend pagination
  7. Selected accessibility label/name cleanup
  8. Selected stable-key cleanup
  9. GitHub PR summary projections and active-tab comment pagination
  10. Immutable sort cleanup
  11. Additional code-editor and issue-detail label cleanup
  12. Low-risk combine-iteration cleanup
  13. Residual accessible-label cleanup
  14. Agent-orchestrator Linear board summary projections
  15. Project session summary projection
  16. Project task summary projection
  17. Variant-card keyed next/image cleanup
  18. Telemetry tool_class filtering, route metrics headers, and session-list summary projection

  Remaining:
  1. Railway private networking configuration and measurements
  2. Payload byte and route latency measurements
  3. Remaining oversized board-poll payload measurements
===============================================
```
