import { expect, test } from "@playwright/test";

const meetingId =
  process.env.NEURA_PHASE3_E2E_MEETING_ID ||
  process.env.PHASE3_E2E_MEETING_ID ||
  "";
const generatedStamp = (
  process.env.NEURA_PHASE3_E2E_RUN_ID ||
  new Date().toISOString().replace(/[-:TZ.]/g, "").slice(0, 14)
)
  .toLowerCase()
  .replace(/[^a-z0-9-]/g, "-");
const e2eEmail =
  process.env.NEURA_PHASE3_E2E_USER_EMAIL ||
  process.env.PHASE3_E2E_USER_EMAIL ||
  `codex-e2e-${generatedStamp}@abhirupghosh.com`;
const e2ePassword =
  process.env.NEURA_PHASE3_E2E_USER_PASSWORD ||
  process.env.PHASE3_E2E_USER_PASSWORD ||
  `CodexE2E-${generatedStamp}-Neura!`;

async function createOrSignInTestUser(page: import("@playwright/test").Page) {
  await page.route("**/api/auth/**", async (route) => {
    await route.continue({
      headers: {
        ...route.request().headers(),
        "x-forwarded-host": "neura.abhirupghosh.com",
        "x-forwarded-proto": "https",
      },
    });
  });

  const signUp = await page.context().request.post("/api/auth/sign-up/email", {
    headers: {
      "x-forwarded-host": "neura.abhirupghosh.com",
      "x-forwarded-proto": "https",
    },
    data: {
      email: e2eEmail,
      password: e2ePassword,
      name: "Codex Phase 3 E2E",
    },
  });

  const signIn = await page.context().request.post("/api/auth/sign-in/email", {
    headers: {
      "x-forwarded-host": "neura.abhirupghosh.com",
      "x-forwarded-proto": "https",
    },
    data: {
      email: e2eEmail,
      password: e2ePassword,
    },
  });
  expect(
    signIn.ok() || signUp.ok(),
    `sign-in failed: ${await signIn.text()}; sign-up status: ${signUp.status()}`
  ).toBeTruthy();

  return e2eEmail;
}

test("live Meeting Intelligence page approves a draft Linear action", async ({
  page,
}) => {
  test.setTimeout(180_000);
  test.skip(!meetingId, "NEURA_PHASE3_E2E_MEETING_ID or PHASE3_E2E_MEETING_ID is required");

  await createOrSignInTestUser(page);

  await page.goto(`/meetings/${meetingId}`);

  await expect(page.getByRole("heading", { name: /meeting|phase 3|identity/i })).toBeVisible();
  await expect(page.getByRole("heading", { name: "Action drafts" })).toBeVisible();
  await expect(
    page.getByRole("heading", { name: "Sapna to ship identity resolver by Friday" })
  ).toBeVisible();
  await expect(page.getByRole("button", { name: "Approve" })).toBeVisible();
  await expect(page.getByRole("button", { name: "Discard" })).toBeVisible();

  await page.getByRole("button", { name: "Approve" }).click();

  await expect(page.getByText(/Linear draft:/)).toBeVisible({ timeout: 60_000 });
  await expect(page.getByText(/from-neura/)).toBeVisible();
  await expect(page.getByText("approved", { exact: true })).toBeVisible();
});
