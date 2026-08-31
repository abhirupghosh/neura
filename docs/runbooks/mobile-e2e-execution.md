---
doc_id: runbooks.mobile-e2e-execution
title: "Runbook — Mobile E2E Execution"
section: runbooks
type: runbook
doc_kind: runbook
status: validated
sync_mode: manual
owners:
- team: platform
created_at: '2026-05-23'
last_updated: '2026-05-23'
last_reviewed_at: '2026-05-23'
review_due_at: '2026-08-21'
review_cadence: 90d
human_summary: Runbook for executing the Playwright mobile E2E suite locally (unauthed CI mode and HTTPS prod-pointed authed mode), capturing per-device video evidence, converting WebM to MP4, and interpreting CI mobile-e2e job failures.
machine_summary: Mobile E2E execution runbook covering frontend/playwright.mobile.config.ts device matrix (iPhone SE/14, Pixel 7, iPad Mini/Pro 11), bun run e2e:mobile invocation, HTTPS harness for auth-gated specs, /tmp/neura-e2e/mobile artifact handling, CI mobile-e2e job interpretation, and ffmpeg WebM-to-MP4 conversion.
source_of_truth: markdown_frontmatter
generated_from: null
audiences:
- engineer
- agent
- operator
systems:
- frontend
- e2e-testing
- mobile
- browser-testing
related_docs:
  implements: []
  depends_on: []
  governed_by: []
  verified_by: []
  supersedes: []
  superseded_by: []
  related_to:
  - runbooks.agent-e2e-testing
disclosure_group: procedure
source_paths:
  md: docs/runbooks/mobile-e2e-execution.md
  html: docs/runbooks/mobile-e2e-execution.html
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
  author: docs-overhaul-runbook-author
  change_type: updated
  summary: Authored body content during Phase 2 of docs overhaul.
  content_changed: true
  reviewers: []
  related_pr: null
order: 40
summary: Runbook for executing the Playwright mobile E2E suite locally and interpreting the CI mobile-e2e job.
---

# Runbook — Mobile E2E Execution

> **Companion HTML:** [mobile-e2e-execution.html](mobile-e2e-execution.html)

## Scope

Covers running Neura's Playwright mobile E2E suite — five device
profiles defined in `frontend/playwright.mobile.config.ts` — both
locally (developer-driven) and interpreting the CI `mobile-e2e` job
in `.github/workflows/ci.yml`. The companion desktop runbook is
[`agent-e2e-testing`][desktop-e2e]; this one covers the
mobile-specific config, output paths, and skip semantics.

**Device matrix** (per CLAUDE.md "Mobile testing" section):

| Project | Viewport | Why it's in the matrix |
|---|---|---|
| iPhone SE | 320 | Smallest supported phone |
| iPhone 14 | 390 | Primary iPhone target |
| Pixel 7 | 412 | Android Chrome Mobile target |
| iPad Mini | 768 | Sits exactly on Tailwind `md` boundary |
| iPad Pro 11 | 834 | Larger tablet width |

**In scope:** specs under `frontend/e2e/mobile/`. **Out of scope:**
desktop chat specs (`project-and-personal-chat.spec.ts`,
`chat-grounding.spec.ts`) — see [`agent-e2e-testing`][desktop-e2e].

## Alert / signal

Run mobile E2E:

* **Pre-merge** — any PR that touches `frontend/`, mobile-specific
  CSS (`frontend/src/app/globals.css`, Tailwind config), or anything
  layout-related. CI runs the `mobile-e2e` job automatically on
  every PR (`.github/workflows/ci.yml`).
* **Triggered** — a customer reports a layout bug on a specific
  device class; reproduce with the matching project.
* **Backfilling evidence** — a previously-skipped auth-gated mobile
  spec needs a video attached to its GitHub Issue per the
  "Lessons from wave 2" item 6 in `docs/agent-e2e-testing.md`.

Operator-side signals:

* CI's `mobile-e2e` job in `.github/workflows/ci.yml` reports
  `FAILED` for one or more device projects.
* `/tmp/neura-e2e/mobile/` or `$E2E_MOBILE_OUTPUT_DIR` contains
  `*-failed/` directories after a local run.

## Severity

* **SEV-3** — one device project fails on a spec that's not
  customer-blocking (e.g. a minor visual regression on iPad Mini).
  Fix forward in a follow-up PR.
* **SEV-2** — any mobile project fails on a sign-in or core chat
  spec, OR multiple devices fail the same spec. Block the PR until
  fixed.
* **SEV-1** — `bun run e2e:mobile` won't even start (Playwright
  install missing, port already in use, Postgres unreachable in the
  HTTPS-prod-pointed harness). Treat as a developer-environment
  issue, not a customer impact.

## Cause: CI mobile-e2e job failed

**Diagnosis.** A PR's CI summary shows `mobile-e2e` red. Pull the
failure artifacts:

```bash
gh run view <run-id> --log-failed | grep -A 30 "mobile-e2e"
gh run download <run-id> --name mobile-e2e-artifacts \
  --dir /tmp/neura-e2e/mobile-ci-<run-id>/
```

CI runs in unauthed mode against a local `bun run dev` over HTTP at
`127.0.0.1:7894`; auth-gated tests `test.skip()` via the
`HAS_AUTH` flag. So a CI failure on a non-auth-gated spec is
real; a CI skip on an auth-gated spec is expected.

**Recovery.**

1. **Reproduce locally** with the same unauthed config:
   ```bash
   cd frontend
   bun run e2e:mobile --project="<failing-device>"
   ```
   If the failure reproduces, the bug is real. If not, suspect a
   CI-environment difference (Chromium version, fonts).
2. **Inspect the failure artifacts.** Open the `*-failed` directory:
   ```bash
   ls /tmp/neura-e2e/mobile/<device>/<spec>-failed/
   # Expect: trace.zip, video.webm, screenshot-failure.png
   ```
   Playwright's trace viewer (`bunx playwright show-trace
   /tmp/neura-e2e/mobile/<device>/<spec>-failed/trace.zip`) is
   the best single tool for debugging.
3. **Fix the spec or the underlying frontend code.** Submit in the
   same PR; re-push triggers CI to rerun.
4. **If the spec is genuinely flaky** (passes 3 of 5 reruns):
   * Add a `test.fixme()` annotation citing the GitHub Issue
     (`owner/repo#number`).
   * Do NOT silence with `test.skip()` — `skip` is reserved for
     auth-gated specs in the unauthed harness.

## Cause: local run against HTTPS prod (authed)

**Diagnosis.** Running auth-gated mobile specs requires the HTTPS
harness from [`agent-e2e-testing`][desktop-e2e] §"Start Local
Frontend Against Production Services". Without it, `HAS_AUTH=0`
and every auth-gated spec auto-skips.

**Recovery.**

1. **Start the HTTPS harness** per [`agent-e2e-testing`][desktop-e2e].
   This brings up `https://localhost:7893` pointed at production
   `neura-auth` + `neura-api`.
2. **Create the ephemeral test user** with the
   `codex-e2e-<timestamp>@abhirupghosh.com` convention from the desktop
   runbook (use Better Auth's `/api/auth/sign-up/email` with
   forwarded headers).
3. **Run the authed mobile suite:**
   ```bash
   cd frontend
   E2E_BASE_URL=https://localhost:7893 \
   E2E_AUTH_AVAILABLE=1 \
     bun run e2e:mobile
   ```
   Note: `E2E_BASE_URL` must be `https://` because Better Auth
   production cookies are secure.
4. **Inspect skip counts.** A green run with 5 skips per device
   = the auth-gated subset didn't see `HAS_AUTH=1`. Re-check the
   env vars.
5. **Convert WebM artifacts for ticket attachment** (per
   CLAUDE.md):
   ```bash
   for webm in /tmp/neura-e2e/mobile/**/*.webm; do
     mp4="${webm%.webm}.mp4"
     ffmpeg -y -i "$webm" -movflags +faststart -pix_fmt yuv420p "$mp4"
   done
   ```
6. **Attach to the relevant GitHub Issue** (`owner/repo#number`) via
   the agent-workbench evidence upload flow (`create_evidence_upload`
   → presigned curl → `complete_evidence_upload`). Do NOT commit
   videos or screenshots —
   `.gitignore` already excludes `/tmp/neura-e2e/`, but be careful
   not to copy artifacts into the repo tree.

## Cause: Playwright won't start (developer-environment)

**Diagnosis.** `bun run e2e:mobile` errors before any spec runs.
Common patterns:

* `Error: browserType.launch: Executable doesn't exist` — Chromium
  not installed.
* `EADDRINUSE :::7894` — another `bun run dev` is running on the
  CI port.
* `Cannot find module @playwright/test` — `bun install` skipped
  optional deps.

**Recovery.**

1. **Reinstall Playwright browsers:**
   ```bash
   cd frontend
   bunx playwright install chromium
   ```
2. **Free the dev port:**
   ```bash
   lsof -i :7894 -t | xargs -r kill -9
   ```
3. **Reinstall dependencies cleanly:**
   ```bash
   cd frontend
   rm -rf node_modules
   bun install --frozen-lockfile
   ```
4. **Retry the suite.** If it still won't start, capture the full
   error output and file a developer-experience ticket.

## Escalation

* **SEV-1 trigger**: only an environment failure — escalate inside
  the team, not on-call. File a developer-experience issue.
* **SEV-2 trigger**: a mobile-blocking layout regression that
  reaches `main`. Notify the merge author of the offending PR;
  cherry-pick a fix to main within 4 hours.
* **Code ownership**: mobile config + specs owned by `frontend`
  agent (see `.claude/agents/frontend.md`). Frontend test infra
  owned by `frontend-testing` agent.
* **Past incidents / linked work**:
  * NEURA-501 (mobile-friendly initiative) — Phases 0-7 produced
    the current device matrix.
  * `docs/agent-e2e-testing.md` → "Lessons from wave 2" item 6
    covers backfilling auth-gated evidence.

## Changelog

| Date | Author | Change |
|---|---|---|
| 2026-05-23 | docs-overhaul-runbook-author | Authored content during Phase 2 of docs overhaul. |

[desktop-e2e]: agent-e2e-testing.md
