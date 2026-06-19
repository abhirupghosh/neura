---
doc_id: runbooks.agent-e2e-testing
title: Agent End-to-End Frontend Testing
section: runbooks
type: runbook
doc_kind: runbook
status: maintained
sync_mode: manual
owners:
- team: platform
created_at: '2026-05-10'
last_updated: '2026-06-19'
last_reviewed_at: '2026-05-20'
review_due_at: '2026-06-20'
review_cadence: 90d
human_summary: Runbook for agent-led browser validation of Neura frontend changes using local HTTPS frontend builds, production auth/API services, disposable Better Auth users, persisted chat assertions, and video evidence.
machine_summary: Agent E2E frontend testing runbook for Neura project chat and personal chat flows, covering local HTTPS harness, Better Auth forwarded headers, Playwright video capture, API persistence assertions, mobile device matrix, and PR/Linear evidence.
source_of_truth: markdown_frontmatter
generated_from: null
audiences:
- engineer
- agent
- reviewer
systems:
- frontend
- auth
- api
- browser-testing
related_docs:
  implements: []
  depends_on: []
  governed_by: []
  verified_by: []
  supersedes: []
  superseded_by: []
  related_to:
  - architecture.connector-readiness
  - decisions.0001-agent-workbench-mcp
disclosure_group: runbooks
metadata_quality:
  state: human_reviewed
  inferred_from: []
  review_required_fields: []
changelog:
- date: '2026-06-19'
  author: codex
  change_type: updated
  summary: Added reviewer login paths for PR preview and local HTTPS validation, clarified that Neura has disposable browser sessions and revocable per-user bearer tokens rather than PR-specific tokens, and documented secret-safe evidence handling.
  content_changed: true
  reviewers: []
  related_pr: '289'
- date: '2026-05-23'
  author: docs-overhaul-runbook-author
  change_type: updated
  summary: Phase 2 polish — restructured into Scope/Severity/Escalation/Changelog wrapper sections, preserved all operational content, normalized disclosure_group to procedure, deduplicated changelog entries.
  content_changed: true
  reviewers: []
  related_pr: null
- date: '2026-05-23'
  author: docs-overhaul-scaffolder
  change_type: updated
  summary: Migrated to docs/runbooks/ during Phase 1 of the documentation overhaul (project 012).
  content_changed: false
  reviewers: []
  related_pr: null
- date: '2026-05-20'
  author: codex
  change_type: updated
  summary: Rewrote the E2E runbook around current chat API/frontend tests, persisted message assertions, local HTTPS auth headers, mobile config, and evidence handoff rules.
  content_changed: true
  reviewers: []
  related_pr: null
- date: '2026-05-20'
  author: docs-metadata-backfill
  change_type: metadata_backfill
  summary: Added required metadata, review ownership, typed relationship fields, and initialized the page changelog.
  content_changed: false
  reviewers: []
  related_pr: null
order: 20
summary: Runbook for agent-led browser validation of Neura frontend changes using local HTTPS frontend builds, production auth/API services, disposable Better Auth users, persisted chat assertions, and video evidence.
source_paths:
  md: docs/runbooks/agent-e2e-testing.md
  html: docs/runbooks/agent-e2e-testing.html
---

# Agent End-to-End Frontend Testing

## Scope

Use this runbook when a PR changes `frontend/`, frontend proxy routes, auth/session behavior, project flows, chat, artifacts, graph-grounding display, model/reasoning controls, Neura intelligence surfaces, Slack-control visibility, or any user-visible workflow.

The canonical current flow is implemented in `frontend/e2e/project-and-personal-chat.spec.ts`: create a disposable user, create a project without Linear/GitHub, open project chat, exercise artifact and model/reasoning controls, send a deterministic prompt, verify the visible response, and verify persisted `/api/proxy/chats/:id/messages` state.

## Severity

* **SEV-3** — single PR's E2E run fails; reproduce locally and fix forward.
* **SEV-2** — recurring failure across multiple PRs in the same flow (sign-in, chat send, artifact picker); blocks PR merges. Notify the merge author and the `frontend-testing` agent owner.
* **SEV-1** — production frontend (https://neura.abhirupghosh.com) is failing the same flow; route to [`production-rollback`](production-rollback.md) rather than continuing E2E.

## Evidence Standard

Every frontend-affecting PR should leave review evidence with:

- environment tested;
- test account email prefix, never the password;
- auth path used: disposable browser user, existing human browser session, or revocable per-user bearer token;
- flow covered;
- assertion that proved success;
- video artifact location or CI artifact link;
- any skipped auth-gated mobile specs called out explicitly.

Never commit generated screenshots, traces, WebM files, or MP4 files. Keep them under `/tmp/neura-e2e/<run-id>/`.

## Code Surfaces Under Test

| Surface | Source |
|---|---|
| Chat API routes | `src/neura/server/api_chats.py` |
| Chat turn orchestration | `src/neura/agents/chat_agent.py` |
| Project-scoped MCP tool selection | `src/neura/mcp/toolset_selector.py` |
| Project chat page | `frontend/src/app/(dashboard)/projects/[projectId]/chat/page.tsx` |
| Personal chat page | `frontend/src/app/(dashboard)/chat/page.tsx` |
| Chat workspace/components | `frontend/src/components/chat/` |
| Desktop E2E | `frontend/e2e/project-and-personal-chat.spec.ts`, `frontend/e2e/chat-grounding.spec.ts` |
| Mobile E2E | `frontend/e2e/mobile/` |

## Prerequisites

- `railway` CLI logged in to the Neura Railway workspace.
- `gh` CLI logged in to `abhirupghosh/neura`.
- `bun`, Node.js, `ffmpeg`, and Playwright Chromium installed.
- Feature branch checked out.
- No real customer or integration data used unless the PR explicitly changes that integration.
- For PR preview testing, read [railway-preview-envs.md](railway-preview-envs.md) first. Preview frontend/API deployments share production `neura-auth` but use PR-scoped app services and databases.

Quick checks:

```bash
railway whoami
railway link --project neura --environment production
railway service status --all
gh auth status
cd frontend && bunx playwright install chromium
```

## Start Local Frontend Against Production Services

Better Auth production cookies are secure, so use local HTTPS when pointing the branch frontend at production auth/API.

```bash
RUN_DIR="/tmp/neura-e2e/$(date -u +%Y%m%d%H%M%S)"
mkdir -p "$RUN_DIR/certs"

openssl req -x509 -newkey rsa:2048 -sha256 -days 1 -nodes \
  -keyout "$RUN_DIR/certs/localhost-key.pem" \
  -out "$RUN_DIR/certs/localhost.pem" \
  -subj "/CN=localhost" \
  -addext "subjectAltName=DNS:localhost,IP:127.0.0.1"

API_AUTH_TOKEN="$(
  railway variable list --service neura-frontend --environment production --kv \
    | awk -F= '/^API_AUTH_TOKEN=/{print $2}'
)"

cd frontend
BACKEND_URL=https://neura-api.up.railway.app \
AUTH_SERVER_URL=https://neura-auth.up.railway.app \
NEXTAUTH_SECRET=dev-secret-for-testing \
API_AUTH_TOKEN="$API_AUTH_TOKEN" \
PORT=7893 \
bun run dev --hostname localhost --port 7893 \
  --experimental-https \
  --experimental-https-key "$RUN_DIR/certs/localhost-key.pem" \
  --experimental-https-cert "$RUN_DIR/certs/localhost.pem"
```

Do not print `API_AUTH_TOKEN` in logs or PR comments.

## Better Auth Test Users

Use a unique test account per run:

```text
codex-e2e-<yyyymmddhhmmss>@abhirupghosh.com
CodexE2E-<yyyymmddhhmmss>-Neura!
```

When creating users through the local frontend proxy, production auth expects production forwarded headers:

```js
await page.route("**/api/auth/**", async (route) => {
  await route.continue({
    headers: {
      ...route.request().headers(),
      "x-forwarded-host": "neura.abhirupghosh.com",
      "x-forwarded-proto": "https",
    },
  });
});

await page.context().request.post("/api/auth/sign-up/email", {
  headers: {
    "x-forwarded-host": "neura.abhirupghosh.com",
    "x-forwarded-proto": "https",
  },
  data: { email, password, name: "Codex E2E" },
});
```

Never reuse a human session for automated E2E.

## Human PR Preview Login

Use this path when a human reviewer needs to test a Railway PR preview directly instead of the local HTTPS harness.

1. Verify the preview `neura-frontend` and `neura-api` health checks are green from the PR checks or Railway.
2. Open the PR preview frontend URL from the Railway check.
3. Sign in on the preview origin. The backing auth service is production `neura-auth`, but the browser session must still be established or verified for the preview frontend origin.
4. Prefer a credentials/password login for an existing Neura reviewer account or an operator-created disposable test user. If the preview asks for a magic-link email and the email does not arrive, stop using the preview login path and run the local HTTPS harness above with a disposable `codex-e2e-*` user.
5. Do not paste browser cookies, magic links, API bearer tokens, preview URLs containing credentials, or passwords into a PR comment. Record only the account prefix, environment, flow, assertion, and video/artifact location.

There is no PR-specific Neura bearer token today. Neura has two auth tracks:

- Browser sessions from Better Auth. Use disposable users for automated E2E and existing human sessions for manual review.
- Per-user API bearer tokens for scripts and MCP/programmatic callers. If an authenticated script smoke is required, mint or use a revocable token for a disposable or operator-approved user, load it only into the local shell as `NEURA_USER_TOKEN`, and revoke or rotate it after the rollout window. Do not reuse the production shared `API_AUTH_TOKEN` as a human-review credential.

If a reviewer cannot receive auth email, prefer one of these paths in order:

1. Use credentials login on the PR preview origin for an existing reviewer or disposable test user.
2. Ask an operator to create or reset a disposable Better Auth test user out-of-band and pass the password through the approved secret manager, not Slack or GitHub.
3. Run the no-token deployment smoke from the unified intelligence activation runbook to prove reachability and auth denial while waiting for a real browser session.

## Minimum Project Chat Flow

1. Sign in as the disposable user.
2. Open `/projects`.
3. Create a project with no Linear integration and no GitHub repository.
4. Open the project card and switch to the `Chat` tab.
5. Confirm the project-chat copy is visible.
6. Open and close the artifact picker.
7. Open the model/reasoning picker and choose the expected reasoning level.
8. Send a deterministic prompt.
9. Verify the visible assistant response.
10. Verify persisted state through `/api/proxy/chats/:id/messages`.

Prompt:

```text
Answer with the word formed by joining the first letters of: Bravo, Echo, Tango, Alpha. Output only that word.
```

Expected response: `BETA`.

Persistence assertion:

```js
const messages = await page.evaluate(async (conversationId) => {
  const res = await fetch(`/api/proxy/chats/${conversationId}/messages`);
  if (!res.ok) throw new Error(`messages ${res.status}`);
  return res.json();
}, conversationId);

const assistant = [...messages].reverse().find((m) => m.role === "assistant");
if (!assistant || assistant.status !== "complete" || assistant.content !== "BETA") {
  throw new Error("assistant response did not persist correctly");
}
```

## Minimum Personal Chat Flow

After the project chat assertion passes:

1. Open `Personal Chat`.
2. Confirm personal-workspace copy is visible.
3. Send a second deterministic prompt.
4. Verify the conversation returned by `/api/proxy/chats?personal_only=true` has `project_id: null`.
5. Verify the persisted assistant response.

The current E2E spec uses `GLOBE` as the expected personal-chat response.

## Graph Grounding Flow

For graph-context, citation drawer, slash commands, or per-asker addenda changes, run or adapt `frontend/e2e/chat-grounding.spec.ts`. It covers:

- source pills and evidence drawer;
- graph-context panel entities and trace rows;
- per-asker addenda isolation between users;
- `/profile {name}` suggestion and submission.

## Record Video

Use Playwright video recording:

```js
const context = await browser.newContext({
  ignoreHTTPSErrors: true,
  viewport: { width: 1440, height: 950 },
  recordVideo: { dir: runDir, size: { width: 1440, height: 950 } },
});
```

After `context.close()`, convert WebM to MP4:

```bash
WEBM="$(find "$RUN_DIR" -maxdepth 1 -name '*.webm' | head -1)"
MP4="$RUN_DIR/neura-e2e.mp4"
ffmpeg -y -i "$WEBM" -movflags +faststart -pix_fmt yuv420p "$MP4"
ffprobe -v error -select_streams v:0 \
  -show_entries stream=codec_name,width,height,duration \
  -of default=noprint_wrappers=1 "$MP4"
```

## Mobile Testing

Mobile specs live under `frontend/e2e/mobile/` and run through `playwright.mobile.config.ts`. The device matrix is:

| Project | Viewport purpose |
|---|---|
| iPhone SE | 320px smallest supported phone |
| iPhone 14 | primary iPhone phone size |
| Pixel 7 | Android Chrome Mobile target |
| iPad Mini | 768px Tailwind `md` boundary |
| iPad Pro 11 | larger tablet width |

Unauthed CI/default run:

```bash
cd frontend
bun run e2e:mobile
```

Authed local run against the HTTPS harness:

```bash
cd frontend
E2E_BASE_URL=https://localhost:7893 E2E_AUTH_AVAILABLE=1 bun run e2e:mobile
```

Always inspect skip counts. Auth-gated mobile specs intentionally `test.skip()` when `E2E_AUTH_AVAILABLE` is unset.

## PR Comment Template

```markdown
E2E frontend validation completed.

Environment: local frontend on this branch against production neura-auth and neura-api
Test user: codex-e2e-<timestamp>@abhirupghosh.com
Auth path: disposable browser user
Flow: sign in -> create project -> open project chat -> artifact picker -> model/reasoning picker -> send deterministic prompt -> personal chat
Assertion: project assistant response persisted as complete with `BETA`; personal assistant response persisted with `project_id=null`
Video: /tmp/neura-e2e/<run-id>/neura-e2e.mp4
Skips: <none / list explicit auth-gated skips>
```

Post with:

```bash
gh pr comment <PR_NUMBER_OR_URL> --body-file /tmp/neura-e2e/<run-id>/pr-comment.md
```

## When To Use Full Production

Use `https://neura.abhirupghosh.com` directly only for already-deployed changes. For PR branch validation, prefer local frontend against production auth/API so the video proves the branch code path.

Do not connect real Linear, GitHub, or Slack integrations in routine smoke tests. Cover those only when the PR explicitly changes that integration, and state exactly which account, workspace, repo, or channel was touched.

## Escalation

* **SEV-1 trigger**: production frontend down on the canonical chat flow. Route to [`production-rollback`](production-rollback.md); do not continue E2E.
* **SEV-2 trigger**: same flow failing on three or more PRs in a row. Notify the `frontend-testing` and `frontend` agent owners; check whether a recent merge to `main` regressed the harness.
* **Code ownership**: `frontend/e2e/` specs and `playwright.config.ts` owned by `frontend-testing` agent. HTTPS harness setup owned by `frontend` agent.
* **Past incidents / linked work**: `docs/agent-e2e-testing.md` (legacy filename pre-migration) "Lessons from wave 2"; NEURA-501 mobile-friendly epic.

## Changelog

| Date | Author | Change |
|---|---|---|
| 2026-05-23 | docs-overhaul-runbook-author | Phase 2 polish — added Scope/Severity/Escalation wrappers, deduplicated changelog. |
| 2026-05-20 | codex | Rewrote around current chat API/frontend tests, persisted message assertions, local HTTPS auth headers, mobile config, and evidence handoff rules. |
