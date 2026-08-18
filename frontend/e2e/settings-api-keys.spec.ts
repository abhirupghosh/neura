import { expect, test, type Page } from "@playwright/test";

const baseURL = process.env.E2E_BASE_URL || "https://localhost:7893";

/**
 * Mock-driven coverage for the /settings/api-keys self-service flow.
 *
 * The backend `/api/me/api-tokens` contract is fulfilled here against the
 * documented list/create/delete-one shape so this spec keeps passing even
 * if the real backend isn't reachable from the e2e harness.
 */

interface MockToken {
  id: string;
  name: string;
  fingerprint: string;
  issued_at: string;
  last_used_at: string | null;
}

interface MockMint {
  token: string;
  fingerprint: string;
  name: string;
}

interface MockState {
  tokens: MockToken[];
  mints: MockMint[];
  mintIndex: number;
  maxTokens: number;
  leftoverApiToken: string | null;
  leftoverFingerprint: string | null;
  forceMintConflict: boolean;
  forceDelete404Ids: string[];
}

function emptyState(overrides: Partial<MockState> = {}): MockState {
  return {
    tokens: [],
    mints: [],
    mintIndex: 0,
    maxTokens: 10,
    leftoverApiToken: null,
    leftoverFingerprint: null,
    forceMintConflict: false,
    forceDelete404Ids: [],
    ...overrides,
  };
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
  await page.route("**/api/proxy/me/api-tokens**", async (route) => {
    const method = route.request().method();
    const url = new URL(route.request().url());
    const now = new Date().toISOString();

    if (method === "GET") {
      await route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          tokens: state.tokens,
          max_tokens: state.maxTokens,
        }),
      });
      return;
    }

    if (method === "POST") {
      if (state.forceMintConflict || state.tokens.length >= state.maxTokens) {
        await route.fulfill({
          status: 409,
          contentType: "application/json",
          body: JSON.stringify({
            detail: `at most ${state.maxTokens} active API tokens are allowed`,
          }),
        });
        return;
      }
      const minted = state.mints[state.mintIndex] ?? state.mints[state.mints.length - 1];
      state.mintIndex += 1;
      let name = minted.name;
      try {
        const body = route.request().postDataJSON() as { name?: string };
        if (body?.name) name = body.name;
      } catch {
        // empty body is fine
      }
      const id = `tok-${state.mintIndex}`;
      state.tokens.push({
        id,
        name,
        fingerprint: minted.fingerprint,
        issued_at: now,
        last_used_at: null,
      });
      await route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          id,
          name,
          token: minted.token,
          fingerprint: minted.fingerprint,
          issued_at: now,
        }),
      });
      return;
    }

    if (method === "DELETE") {
      const tokenId = url.pathname.split("/").pop() ?? "";
      const existing = state.tokens.find((token) => token.id === tokenId);
      if (!existing || state.forceDelete404Ids.includes(tokenId)) {
        await route.fulfill({
          status: 404,
          contentType: "application/json",
          body: JSON.stringify({ detail: "API token not found" }),
        });
        return;
      }
      state.tokens = state.tokens.filter((token) => token.id !== tokenId);
      if (
        state.leftoverApiToken &&
        state.leftoverFingerprint &&
        existing.fingerprint === state.leftoverFingerprint
      ) {
        state.leftoverApiToken = null;
      }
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

test("self-service API key flow: mint two, revoke one", async ({ page }) => {
  const state = emptyState({
    mints: [
      {
        token: "fdd95d02c3eb4e410c0c3118952b636b04764aeed2b911111111111111111111",
        fingerprint: "a1b2c3d4e5f6",
        name: "Laptop",
      },
      {
        token: "9b3a17ef8c2d4e570c0c3118952b636b04764aeed2b922222222222222222222",
        fingerprint: "9b3a17ef8c2d",
        name: "Claude Code",
      },
    ],
  });

  await installAuthFixture(page);
  await installTokenFixture(page, state);

  await page.goto("/settings/api-keys");

  await expect(
    page.getByRole("heading", { name: "API keys", exact: true })
  ).toBeVisible();
  await expect(page.getByTestId("empty-token-card")).toBeVisible();

  await page.getByRole("button", { name: "Generate token" }).click();
  await page.getByLabel("Name").fill("Laptop");
  await page.getByRole("button", { name: "Create token" }).click();
  await expect(
    page.getByRole("heading", { name: "Your new API token (shown once)" })
  ).toBeVisible();
  await expect(page.getByTestId("revealed-token")).toHaveText(
    state.mints[0].token
  );

  await page.getByRole("button", { name: "Copy token" }).click();
  await expect(page.getByRole("button", { name: "Copied" })).toBeVisible();
  await expect(page.getByTestId("revealed-token-save")).toContainText(
    "~/.config/neura/api-token",
  );
  await expect(page.getByTestId("revealed-token-save")).toContainText(
    state.mints[0].token,
  );

  await page.getByRole("button", { name: "I've copied it" }).click();
  await expect(
    page.getByRole("heading", { name: "Your new API token (shown once)" })
  ).toBeHidden();
  await expect(page.getByTestId("active-token-card")).toBeVisible();
  await expect(page.getByTestId("token-fingerprint")).toHaveText(
    state.mints[0].fingerprint
  );

  const setupCard = page.getByTestId("mcp-setup-card");
  await expect(setupCard).toBeVisible();
  await expect(page.getByTestId("mcp-setup-hint")).toBeHidden();
  await expect(page.getByTestId("mcp-snippet-claude-code")).toContainText(
    "https://api.neura.abhirupghosh.com/mcp/agent-workbench/"
  );
  await expect(page.getByTestId("mcp-snippet-claude-code")).toContainText(
    "${NEURA_API_TOKEN}"
  );
  await expect(page.getByTestId("mcp-snippet-token-file")).toContainText(
    "~/.config/neura/api-token",
  );
  const guideLink = page.getByTestId("mcp-setup-guide-link");
  await expect(guideLink).toBeVisible();
  await expect(guideLink).toHaveAttribute(
    "href",
    "https://api.neura.abhirupghosh.com/mcp/agent-workbench/setup"
  );
  await expect(guideLink).toHaveAttribute("target", "_blank");
  await expect(guideLink).toHaveAttribute("rel", "noopener noreferrer");

  await page.getByRole("button", { name: "Generate token" }).click();
  await page.getByLabel("Name").fill("Claude Code");
  await page.getByRole("button", { name: "Create token" }).click();
  await expect(page.getByTestId("revealed-token")).toHaveText(
    state.mints[1].token
  );
  await page.getByRole("button", { name: "I've copied it" }).click();

  const rows = page.getByTestId("token-row");
  await expect(rows).toHaveCount(2);
  await expect(rows.nth(0)).toContainText("Laptop");
  await expect(rows.nth(1)).toContainText("Claude Code");

  await rows.nth(0).getByRole("button", { name: "Revoke" }).click();
  await expect(
    page.getByRole("heading", { name: "Revoke API token?" })
  ).toBeVisible();
  await page.getByRole("button", { name: "Revoke token" }).click();
  await expect(page.getByTestId("token-row")).toHaveCount(1);
  await expect(page.getByTestId("token-row")).toContainText("Claude Code");
  await expect(page.getByTestId("empty-token-card")).toBeHidden();
});

test("revoke of a migrated token clears leftover users.api_token", async ({
  page,
}) => {
  const leftover =
    "aae95d02c3eb4e410c0c3118952b636b04764aeed2b900000000000000000000";
  const state = emptyState({
    leftoverApiToken: leftover,
    leftoverFingerprint: "aae95d02c3eb",
    tokens: [
      {
        id: "tok-migrated",
        name: "Migrated",
        fingerprint: "aae95d02c3eb",
        issued_at: "2026-01-01T00:00:00.000Z",
        last_used_at: null,
      },
    ],
  });

  await installAuthFixture(page);
  await installTokenFixture(page, state);
  await page.goto("/settings/api-keys");

  await expect(page.getByTestId("token-row")).toContainText("Migrated");
  await page.getByRole("button", { name: "Revoke" }).click();
  await expect(
    page.getByText("Anything still using this value will get 401.")
  ).toBeVisible();
  await page.getByRole("button", { name: "Revoke token" }).click();

  await expect(page.getByTestId("empty-token-card")).toBeVisible();
  expect(state.leftoverApiToken).toBeNull();
});

test("mint at cap shows the 409 error", async ({ page }) => {
  const state = emptyState({ forceMintConflict: true });

  await installAuthFixture(page);
  await installTokenFixture(page, state);
  await page.goto("/settings/api-keys");

  await page.getByRole("button", { name: "Generate token" }).click();
  await page.getByRole("button", { name: "Create token" }).click();

  await expect(page.getByRole("status")).toContainText(
    "at most 10 active API tokens are allowed"
  );
  await expect(page.getByTestId("empty-token-card")).toBeVisible();
});

test("revoke of a foreign token id shows the 404 error", async ({ page }) => {
  const state = emptyState({
    tokens: [
      {
        id: "tok-foreign",
        name: "Laptop",
        fingerprint: "deadbeef0001",
        issued_at: "2026-01-01T00:00:00.000Z",
        last_used_at: null,
      },
    ],
    forceDelete404Ids: ["tok-foreign"],
  });

  await installAuthFixture(page);
  await installTokenFixture(page, state);
  await page.goto("/settings/api-keys");

  await page.getByRole("button", { name: "Revoke" }).click();
  await page.getByRole("button", { name: "Revoke token" }).click();

  await expect(page.getByRole("status")).toContainText("API token not found");
  await expect(page.getByTestId("token-row")).toHaveCount(1);
});
