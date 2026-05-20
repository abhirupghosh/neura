---
doc_id: runbook.agent-e2e-testing
title: Agent End-to-End Frontend Testing
section: runbooks
type: runbook
doc_kind: runbook
status: maintained
sync_mode: manual
owners:
- team: platform
created_at: '2026-05-10'
last_updated: '2026-05-20'
last_reviewed_at: '2026-05-20'
review_due_at: '2026-06-20'
review_cadence: 90d
human_summary: Runbook for agent-led browser validation of Neura frontend changes
  using a local frontend against production auth and API services.
machine_summary: Agent E2E frontend testing runbook covering Better Auth test users,
  Playwright video evidence, minimum chat/project UI coverage, and PR comment evidence.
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
  related_to: []
disclosure_group: runbooks
source_paths:
  md: docs/agent-e2e-testing.md
  html: docs/agent-e2e-testing.html
metadata_quality:
  state: needs_human_review
  inferred_from:
  - .docs-pairs.yaml
  - existing document content
  review_required_fields:
  - owners
  - systems
  - related_docs
  - created_at
  - machine_summary
changelog:
- date: '2026-05-20'
  author: docs-metadata-backfill
  change_type: metadata_backfill
  summary: Added required metadata, review ownership, typed relationship fields, and
    initialized the page changelog.
  content_changed: false
  reviewers: []
  related_pr: null
order: 20
summary: Runbook for agent-led browser validation of Neura frontend changes using
  a local frontend against production auth and API services.
---

# Agent End-to-End Frontend Testing

This runbook is for Codex, Claude Code, and other agents validating Neura UI changes. Use it when a PR touches `frontend/`, frontend proxy routes, auth/session behavior, project flows, chat, artifacts, or any user-visible workflow.

## Evidence Standard

For frontend changes, the agent should leave a PR comment that includes:

- What environment was tested: production, local backend, or local frontend against production services.
- Test account email prefix, never the password.
- The user flow covered.
- The assertion that proved success.
- A link to the video artifact, or a same-machine video path when no PR artifact host exists yet.

Do not commit generated screenshots, Playwright traces, WebM files, or MP4 files. Write them under `/tmp/neura-e2e/<run-id>/`.

## Prerequisites

- `railway` CLI logged in to the Neura Railway workspace.
- `gh` CLI logged in to `abhirupghosh/neura`.
- `bun`, Node.js, `ffmpeg`, and Playwright Chromium installed.
- A feature branch. Do not test destructive flows against real customer or integration data.

Quick access checks:

```bash
railway whoami
railway link --project neura --environment production
railway service status --all
gh auth status
```

## Recommended Harness

For the current internal app, the most reliable agent test harness is:

1. Run the local Next.js frontend from the branch under test.
2. Point it at production `neura-auth` and production `neura-api`.
3. Create an ephemeral Better Auth user with a unique `@abhirupghosh.com` email.
4. Exercise the UI in Playwright with video recording enabled.
5. Convert Playwright's WebM recording to H.264 MP4.
6. Comment on the PR with the results and video location.

This catches branch-specific frontend regressions while using real auth, real backend behavior, real model calls, and the same proxy contract production uses.

## Start Local Frontend Against Production Services

Better Auth uses secure cookies, so run the local frontend over HTTPS when testing production auth.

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

Use a unique test email and password per run:

```text
codex-e2e-<yyyymmddhhmmss>@abhirupghosh.com
CodexE2E-<yyyymmddhhmmss>-Neura!
```

When creating users through the local frontend proxy, production `neura-auth` validates the origin. In Playwright, route auth requests with production forwarded headers while keeping the browser on local HTTPS:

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

await context.request.post("https://localhost:7893/api/auth/sign-up/email", {
  headers: {
    "x-forwarded-host": "neura.abhirupghosh.com",
    "x-forwarded-proto": "https",
  },
  data: { email, password, name: "Codex E2E" },
});
```

Never reuse a human user's session for automated E2E.

## Minimum UI Flow For Chat Changes

For chat or project frontend changes, record and assert this flow:

1. Sign in as the ephemeral test user.
2. Open `/projects`.
3. Create a new project with no Linear integration and no GitHub repository.
4. Open the new project card.
5. Open the project `Chat` tab.
6. Open and close the artifact picker.
7. Open the model/reasoning picker and choose the expected reasoning level.
8. Send a deterministic prompt whose expected answer is not already visible on the page.
9. Wait for the assistant response.
10. Verify persisted chat messages through `/api/proxy/chats/:id/messages`.

Example deterministic prompt:

```text
Answer with the word formed by joining the first letters of: Bravo, Echo, Tango, Alpha. Output only that word.
```

Expected assistant response: `BETA`.

The assertion should check both DOM visibility and persisted backend state:

```js
await page.getByText("BETA", { exact: true }).waitFor({ timeout: 120000 });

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

## Recording Video

Use Playwright's built-in video recorder:

```js
const context = await browser.newContext({
  ignoreHTTPSErrors: true,
  viewport: { width: 1440, height: 950 },
  recordVideo: { dir: runDir, size: { width: 1440, height: 950 } },
});
```

After `context.close()`, convert the generated WebM to MP4:

```bash
WEBM="$(find "$RUN_DIR" -maxdepth 1 -name '*.webm' | head -1)"
MP4="$RUN_DIR/neura-e2e.mp4"
ffmpeg -y -i "$WEBM" -movflags +faststart -pix_fmt yuv420p "$MP4"
ffprobe -v error -select_streams v:0 \
  -show_entries stream=codec_name,width,height,duration \
  -of default=noprint_wrappers=1 "$MP4"
```

## PR Comment Template

If the test ran in GitHub Actions, upload the video with `actions/upload-artifact` and link the workflow run. If the test ran locally, use the MP4 path and say it is a local artifact until a hosted artifact exists.

```markdown
E2E frontend validation completed.

Environment: local frontend on this branch against production neura-auth and neura-api
Test user: codex-e2e-<timestamp>@abhirupghosh.com
Flow: sign in -> create project -> open project chat -> artifact picker -> model/reasoning picker -> send deterministic prompt
Assertion: assistant response persisted as complete with expected content `BETA`
Video: /tmp/neura-e2e/<run-id>/neura-e2e.mp4
```

Post it with:

```bash
gh pr comment <PR_NUMBER_OR_URL> --body-file /tmp/neura-e2e/<run-id>/pr-comment.md
```

## When To Use Full Production

Use `https://neura.abhirupghosh.com` directly only when validating an already-deployed change. For branch PR testing, prefer the local frontend against production services so the video proves the PR code path.

Do not connect real Linear, GitHub, or Slack integrations in routine smoke tests. Cover those only when the PR explicitly changes that integration, and state exactly what account/workspace/repo/channel was touched.

## Mobile testing

Phase 1 of the mobile-friendly initiative (NEURA-503) ships a dedicated Playwright config that emulates five real-world devices. Specs live under `frontend/e2e/mobile/` and are driven by per-project device presets, not by `page.setViewportSize`.

### Device matrix

| Project | Preset | Viewport (Playwright) | DPR | Why |
|---------|--------|----------------------|-----|-----|
| `iPhone SE` | `devices['iPhone SE']` | 320 x 568 | 2 | Smallest phone we support; catches text overflow and 1-col edge cases. |
| `iPhone 14` | `devices['iPhone 14']` | 390 x 664 | 3 | Modal iPhone size; primary phone target. |
| `Pixel 7` | `devices['Pixel 7']` | 412 x 839 | 2.625 | Modal Android size; Chrome Mobile UA. |
| `iPad Mini` | `devices['iPad Mini']` | 768 x 1024 | 2 | Sits exactly on Tailwind `md` (768) — proves the rail renders without a separate tablet breakpoint. |
| `iPad Pro 11` | `devices['iPad Pro 11']` | 834 x 1194 | 2 | Larger tablet — catches layouts that break only with extra width. |

All five presets in the current `@playwright/test` package already ship `isMobile: true` and `hasTouch: true`, so the config takes them as-is. If a future Playwright pin drops touch from the iPad presets, override per-project with `hasTouch: true`.

**Engine pin:** every project is forced to Chromium (overriding the default WebKit for iPhone / iPad presets). This keeps CI's `bunx playwright install --with-deps chromium` step honest and avoids pulling WebKit and its system deps for every PR. If you need Safari-only behavior (Safari-specific CSS bugs, iOS scroll quirks), add a separate `playwright.mobile.webkit.config.ts` rather than promoting this one.

### How the mobile config differs from desktop

| Concern | `playwright.config.ts` (desktop) | `playwright.mobile.config.ts` (mobile) |
|---------|----------------------------------|----------------------------------------|
| `testDir` | `./e2e` | `./e2e/mobile` |
| Projects | 1 (Desktop Chrome 1440x950) | 5 device presets |
| Viewport source | Explicit `viewport: { width, height }` | Driven by each project's `devices[...]` preset |
| Touch | No | Yes (`hasTouch: true` on all projects) |
| `video` | `on` (1440x950) | `on` (device-native size — no fixed override) |
| `screenshot` | trace only | `only-on-failure` (avoid green-run bloat) |
| `outputDir` | `/tmp/neura-e2e/playwright` | `/tmp/neura-e2e/mobile` |
| `timeout` | 150s | 180s (SSE waits on smaller devices can be slower) |

### Running locally

The mobile config supports two run modes — pick one:

**Mode A — Unauthed (default, no setup):**

```bash
cd frontend
bun run e2e:mobile
```

Playwright spins up its own `bun run dev` over plain HTTP at `127.0.0.1:7894` and runs only the unauthed assertions (`login page stacks the form`, `no horizontal page scroll`). The authed sidebar test auto-skips because `E2E_AUTH_AVAILABLE` is unset. This is what CI runs — no secrets required.

**Mode B — Authed against production (full coverage):**

Spin the HTTPS frontend per "Start Local Frontend Against Production Services" above, then in another terminal:

```bash
cd frontend
E2E_BASE_URL=https://localhost:7893 E2E_AUTH_AVAILABLE=1 bun run e2e:mobile
```

The `E2E_BASE_URL` env var tells the mobile config to **skip** the webServer block and use the URL you already brought up. `E2E_AUTH_AVAILABLE=1` enables the sidebar test (which creates an ephemeral Better Auth user).

**Other flags:**

```bash
bun run e2e:mobile --project="iPhone 14"            # single device
bun run e2e:mobile --project="iPad Mini" --grep "sidebar"
```

MP4 videos land in `/tmp/neura-e2e/mobile/<project>/<test>/video.webm` per Playwright defaults; convert to MP4 with the `ffmpeg` snippet in "Recording Video" above if you need to attach them. The per-run convention from desktop still applies — write any post-processed artifacts under `/tmp/neura-e2e/<run-id>/` and never commit them.

### Touch / gesture handling

Phone projects emulate touch — use the touchscreen API, not the mouse, when you need to assert tap or swipe behavior:

```js
// Tap a button by selector
const btn = page.getByTestId("composer-send");
const box = await btn.boundingBox();
if (box) {
  await page.touchscreen.tap(box.x + box.width / 2, box.y + box.height / 2);
}

// Swipe-down (e.g. close a sheet) — synthesize a touch via CDP / dispatchEvent
await page.evaluate(() => {
  const el = document.querySelector('[data-testid="mobile-sidebar-content"]');
  if (!el) return;
  const rect = el.getBoundingClientRect();
  const startY = rect.top + 24;
  const endY = rect.top + rect.height + 200;
  const touch = (type: string, y: number) =>
    el.dispatchEvent(
      new TouchEvent(type, {
        bubbles: true,
        cancelable: true,
        touches: [
          new Touch({ identifier: 0, target: el, clientX: rect.left + 32, clientY: y }),
        ],
      })
    );
  touch("touchstart", startY);
  touch("touchmove", endY);
  touch("touchend", endY);
});

// Drag-style gesture: tap-start, mouse.move (works in mobile contexts), tap-end
await page.touchscreen.tap(100, 200);
await page.mouse.move(100, 400, { steps: 12 });
```

Prefer `page.touchscreen.tap` over `locator.click()` whenever the assertion is specifically about touch dispatch. For everyday interactions, `locator.click()` works fine on mobile projects.

### Linear evidence pattern

For mobile-flagged PRs, post one MP4 per device per surface to the Linear ticket so reviewers can scrub through without spinning up the harness. Each upload is a three-step MCP flow:

1. `mcp__claude_ai_Linear__prepare_attachment_upload` — request a signed URL for the MP4 (pass filename, MIME `video/mp4`, byte size).
2. PUT the MP4 bytes to the signed URL with `curl -X PUT --data-binary @file.mp4 -H "Content-Type: video/mp4" "<signed-url>"`.
3. `mcp__claude_ai_Linear__create_attachment_from_upload` — finalize, attaching to the Linear ticket (NEURA-xxx) with a title like `iPhone 14 – chat send`.

Capture the per-device pass/fail summary in the same Linear comment, plus the CI run URL so the human reviewer can correlate the video to the workflow log.

### CI

The `mobile-e2e` GitHub Actions job in `.github/workflows/ci.yml` runs `bun run e2e:mobile` on every PR. Failure-only video uploads land as an `actions/upload-artifact@v4` artifact under `/tmp/neura-e2e/`. Phase 7 (NEURA-509) wires this as a soft gate; promote to a required check via GitHub branch protection settings (see PR for the `gh api` snippet) once the suite has run green for ~10 PRs in a row.

### Lessons from wave 2 (Phases 2-6)

The mobile-friendly initiative shipped six feature PRs and one audit PR. A few patterns kept surfacing — bake them into new specs and components instead of relearning each time.

1. **Auth-gate skips are silent.** Every spec that needs a live Better Auth session reads `process.env.E2E_AUTH_AVAILABLE` and `test.skip()` if unset. In CI this is fine, but on a local agent run the symptom is "27 passed, 14 skipped" with no indication the skips matter. **Always set `E2E_AUTH_AVAILABLE=1` when running locally against the harness** and look at the skip count, not just the pass count. The PR companion specs are the exception — they mock every backend route, so they should always seed the fixture cookie even when real auth is available (see `gotoPrPage` in `e2e/mobile/pr.spec.ts`).

2. **CSS-hidden DOM nodes still match Playwright locators.** When the same component is rendered twice with `hidden lg:flex` (desktop branch) and `lg:hidden` (mobile branch), `.getByTestId('foo').first()` picks the desktop one because it's first in DOM order. **Scope the locator to the visible-branch ancestor**: `page.getByTestId('inspector-mobile-tabs').getByTestId('hero-tab-live')`. The inspector index, inspector detail, and DS catalog all double-render this way; treat double-rendering as the norm.

3. **Pierre Shadow DOM needs CSS injection.** The PR companion's inline file comments render inside a Pierre Shadow DOM that doesn't inherit the page's Tailwind `.dark` class. Phase 3 fixed this by injecting a `<style>` tag at the Shadow root with hard-coded dark theme tokens. If you write a new spec that asserts on text color inside Pierre, evaluate inside the Shadow root: `page.locator('pierre-thread').evaluate(el => getComputedStyle(el.shadowRoot.querySelector('.thread-line')).color)`.

4. **Touch emulation has gotchas.**
   - Pierre's hover tracker fires on `mouseenter`, which Playwright's `touchscreen.tap` doesn't simulate. Use `locator.click()` for Pierre interactions, even on phone projects.
   - CSS scroll-snap doesn't repaint reliably in headless Chromium when triggered via JavaScript. To prove a swipe-snap landed at the next column, scroll first and then `await page.waitForFunction(() => element.scrollLeft === expectedX)` instead of asserting on layout immediately.

5. **Nested sidebars eat tablet width.** iPad Mini (768px) is exactly Tailwind `md`. If a feature layout has its own internal sidebar (chat, design-system), pushing both the global Neura rail AND the feature sidebar to `md:block` leaves the content column under 300px wide. **Default feature sidebars to `lg:block` and rely on a tablet chip-bar or Sheet trigger below `lg`.** The chat `ChatSidebar` and design-system `lens-rail` both moved this way in Phase 7.

6. **Backfilling evidence for previously-skipped specs.** When a Wave 2 phase shipped without auth-gated evidence (because the agent slot couldn't reach prod neura-auth), backfill via the runbook harness:
   - Spin the local HTTPS frontend pointed at production neura-auth + neura-api.
   - Run `E2E_BASE_URL=https://localhost:7893 E2E_AUTH_AVAILABLE=1 bun run e2e:mobile --project="<device>" e2e/mobile/<surface>.spec.ts`.
   - Per-device WebM + screenshots land under `E2E_MOBILE_OUTPUT_DIR` (default `/tmp/neura-e2e/mobile/`).
   - Convert WebM → MP4 with the `ffmpeg` block above, then upload to the corresponding Linear ticket using the three-step MCP flow.
