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
