import { expect, test, type Page } from "@playwright/test";

const baseURL = process.env.E2E_BASE_URL || "https://localhost:7893";

/**
 * Mock-driven coverage for the /settings/api-keys self-service flow.
 *
 * The backend `/api/me/api-token` contract is owned by a parallel PR — we
 * fulfil it here against the documented shape so this spec keeps passing
 * even if the real backend isn't reachable from the e2e harness. The full
 * end-to-end auth happens in `project-and-personal-chat.spec.ts`.
 */

interface MockState {
  exists: boolean;
  fingerprint: string | null;
  issued_at: string | null;
  /** Successive POSTs return successive token values, one fingerprint each. */
  mints: { token: string; fingerprint: string }[];
  mintIndex: number;
}

async function installAuthFixture(page: Page) {
  await page.context().addCookies([
    {
      name: "better-auth.session_token",
      value: "api-keys-fixture-session",
      url: baseURL,
    },
  ]);
  await page.route("**/api/auth/**", async (route) => {
    await route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({
        session: {
          id: "session-1",
          token: "api-keys-fixture-session",
          userId: "user-1",
          expiresAt: "2099-01-01T00:00:00.000Z",
        },
        user: {
          id: "user-1",
          name: "API Keys E2E",
          email: "api-keys-e2e@abhirupghosh.com",
          role: "admin",
          isActive: true,
        },
      }),
    });
  });
}

async function installTokenFixture(page: Page, state: MockState) {
  await page.route("**/api/proxy/me/api-token", async (route) => {
    const method = route.request().method();
    const now = new Date().toISOString();

    if (method === "GET") {
      await route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          exists: state.exists,
          fingerprint: state.fingerprint,
          issued_at: state.issued_at,
        }),
      });
      return;
    }

    if (method === "POST") {
      const minted = state.mints[state.mintIndex] ?? state.mints[state.mints.length - 1];
      state.mintIndex += 1;
      state.exists = true;
      state.fingerprint = minted.fingerprint;
      state.issued_at = now;
      await route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          token: minted.token,
          fingerprint: minted.fingerprint,
          issued_at: now,
        }),
      });
      return;
    }

    if (method === "DELETE") {
      state.exists = false;
      state.fingerprint = null;
      state.issued_at = null;
      await route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({ revoked: true }),
      });
      return;
    }

    await route.fulfill({ status: 405, body: "Method not allowed" });
  });
}

test("self-service API key flow: mint, rotate, revoke", async ({ page }) => {
  const state: MockState = {
    exists: false,
    fingerprint: null,
    issued_at: null,
    mints: [
      {
        token: "fdd95d02c3eb4e410c0c3118952b636b04764aeed2b911111111111111111111",
        fingerprint: "a1b2c3d4e5f6",
      },
      {
        token: "9b3a17ef8c2d4e570c0c3118952b636b04764aeed2b922222222222222222222",
        fingerprint: "9b3a17ef8c2d",
      },
    ],
    mintIndex: 0,
  };

  await installAuthFixture(page);
  await installTokenFixture(page, state);

  await page.goto("/settings/api-keys");

  // Empty state — nothing should auto-mint.
  await expect(
    page.getByRole("heading", { name: "API keys", exact: true })
  ).toBeVisible();
  await expect(page.getByTestId("empty-token-card")).toBeVisible();

  // Generate the first token. The one-shot reveal must appear.
  await page.getByRole("button", { name: "Generate token" }).click();
  await expect(
    page.getByRole("heading", { name: "Your new API token (shown once)" })
  ).toBeVisible();
  await expect(page.getByTestId("revealed-token")).toHaveText(
    state.mints[0].token
  );

  // Copy button toggles into a "Copied" affordance.
  await page.getByRole("button", { name: "Copy" }).click();
  await expect(page.getByRole("button", { name: "Copied" })).toBeVisible();

  // Dismiss the dialog — the raw token must disappear and the fingerprint view
  // must be shown with the first fingerprint.
  await page.getByRole("button", { name: "I've copied it" }).click();
  await expect(
    page.getByRole("heading", { name: "Your new API token (shown once)" })
  ).toBeHidden();
  await expect(page.getByTestId("active-token-card")).toBeVisible();
  await expect(page.getByTestId("token-fingerprint")).toHaveText(
    state.mints[0].fingerprint
  );

  // MCP setup card: the snippet block must be present once the user has a
  // token, the Claude Code config (the default tab) must contain the production
  // MCP URL, and the public-guide link must point at the unauth setup path so
  // agents can fetch it directly.
  const setupCard = page.getByTestId("mcp-setup-card");
  await expect(setupCard).toBeVisible();
  // Hint only appears in the empty state, so it must be hidden now.
  await expect(page.getByTestId("mcp-setup-hint")).toBeHidden();
  await expect(page.getByTestId("mcp-snippet-claude-code")).toContainText(
    "https://api.neura.abhirupghosh.com/mcp/agent-workbench/"
  );
  await expect(page.getByTestId("mcp-snippet-claude-code")).toContainText(
    "${NEURA_API_TOKEN}"
  );
  const guideLink = page.getByTestId("mcp-setup-guide-link");
  await expect(guideLink).toBeVisible();
  await expect(guideLink).toHaveAttribute(
    "href",
    "https://api.neura.abhirupghosh.com/mcp/agent-workbench/setup"
  );
  await expect(guideLink).toHaveAttribute("target", "_blank");
  await expect(guideLink).toHaveAttribute("rel", "noopener noreferrer");

  // Rotate — the confirm dialog appears, confirming mints a new token and
  // reveals it again with the new fingerprint.
  await page.getByRole("button", { name: "Rotate" }).click();
  await expect(
    page.getByRole("heading", { name: "Rotate API token?" })
  ).toBeVisible();
  await page.getByRole("button", { name: "Rotate token" }).click();
  await expect(page.getByTestId("revealed-token")).toHaveText(
    state.mints[1].token
  );
  await page.getByRole("button", { name: "I've copied it" }).click();
  await expect(page.getByTestId("token-fingerprint")).toHaveText(
    state.mints[1].fingerprint
  );

  // Revoke — confirm dialog, then empty state returns.
  await page.getByRole("button", { name: "Revoke" }).click();
  await expect(
    page.getByRole("heading", { name: "Revoke API token?" })
  ).toBeVisible();
  await page.getByRole("button", { name: "Revoke token" }).click();
  await expect(page.getByTestId("empty-token-card")).toBeVisible();
  await expect(page.getByTestId("active-token-card")).toBeHidden();
});
