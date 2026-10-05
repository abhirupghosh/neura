import { expect, test } from "@playwright/test";

/**
 * Mobile chat spec (NEURA-504, Phase 2 of the mobile-friendly initiative).
 *
 * Verifies `/chat` is fully usable on phone + tablet projects:
 *   - Sidebar surface matches the device class (Sheet trigger on phone, rail on tablet).
 *   - A deterministic prompt round-trips through SSE and persists.
 *   - IntelligencePicker renders as a vaul Drawer on phones (not a popover).
 *   - ArtifactPicker renders as a bottom Sheet on phones.
 *   - No horizontal page scroll on any device class.
 *
 * Project matrix lives in `frontend/playwright.mobile.config.ts`. Do NOT
 * call `page.setViewportSize` — the project's `devices[...]` preset already
 * drives viewport / DPR / user agent / touch.
 *
 * Harness: see `docs/agent-e2e-testing.md` -- local HTTPS frontend at
 * https://localhost:7893 against production neura-auth / neura-api, with
 * an ephemeral Better Auth user per run.
 */

const TAILWIND_MD = 768;
const HAS_AUTH = process.env.E2E_AUTH_AVAILABLE === "1";

// Deterministic prompt: model is asked to echo a single capitalized word.
// Pattern mirrors `frontend/e2e/project-and-personal-chat.spec.ts`.
const DETERMINISTIC_PROMPT =
  "Answer with the word formed by joining the first letters of: Mike, Oscar, Bravo, India, Lima, Echo. Output only that word.";
const EXPECTED_REPLY = "MOBILE";

type E2EConversation = { id: number; project_id: string | null; title: string };

async function createEphemeralUser(
  page: import("@playwright/test").Page
): Promise<{ email: string }> {
  const stamp = Date.now();
  const email = `codex-e2e-${stamp}@abhirupghosh.com`;
  const password = `codex-e2e-${stamp}!Aa`;

  // Ensure Better Auth sees the prod hostname even though we're hitting
  // https://localhost:7893 (matches the foundation spec pattern).
  await page.route("**/api/auth/**", async (route) => {
    await route.continue({
      headers: {
        ...route.request().headers(),
        "x-forwarded-host": "neura.abhirupghosh.com",
        "x-forwarded-proto": "https",
      },
    });
  });

  const res = await page.context().request.post("/api/auth/sign-up/email", {
    headers: {
      "x-forwarded-host": "neura.abhirupghosh.com",
      "x-forwarded-proto": "https",
    },
    data: { email, password, name: "Codex Mobile Chat E2E" },
  });

  if (!res.ok() && res.status() !== 422) {
    throw new Error(`sign-up failed: ${res.status()} ${await res.text()}`);
  }

  return { email };
}

async function newestPersonalConversation(
  page: import("@playwright/test").Page
): Promise<E2EConversation> {
  const conversations = (await page.evaluate(async () => {
    const res = await fetch(`/api/proxy/chats?personal_only=true`);
    if (!res.ok) throw new Error(`chats ${res.status}`);
    return res.json();
  })) as E2EConversation[];

  const match = conversations.find((c) => c.project_id === null);
  expect(match, "no persisted personal conversation found").toBeTruthy();
  return match as E2EConversation;
}

async function persistedAssistantMessage(
  page: import("@playwright/test").Page,
  conversationId: number,
  expected: string
) {
  await expect
    .poll(
      async () =>
        page.evaluate(
          async ({ id, expectedContent }) => {
            const res = await fetch(`/api/proxy/chats/${id}/messages`);
            if (!res.ok) throw new Error(`messages ${res.status}`);
            const messages = await res.json();
            const assistant = [...messages]
              .reverse()
              .find((m) => m.role === "assistant");
            return {
              status: assistant?.status,
              content: assistant?.content,
              matches:
                assistant?.status === "complete" && assistant?.content === expectedContent,
            };
          },
          { id: conversationId, expectedContent: expected }
        ),
      { timeout: 60_000 }
    )
    .toMatchObject({ matches: true });
}

test.describe("mobile chat (NEURA-504)", () => {
  test("chat round-trips and pickers swap to mobile surfaces", async ({
    page,
    viewport,
  }, testInfo) => {
    test.skip(
      !HAS_AUTH,
      `[${testInfo.project.name}] mobile chat needs prod auth - set E2E_AUTH_AVAILABLE=1`
    );
    test.setTimeout(360_000);

    expect(viewport, "project must set viewport via device preset").not.toBeNull();
    const width = viewport!.width;
    const isPhone = width < TAILWIND_MD;
    const runDir = process.env.E2E_MOBILE_OUTPUT_DIR || "/tmp/neura-e2e/mobile";
    const slug = testInfo.project.name.replace(/\s+/g, "-").toLowerCase();
    const screenshotPath = (name: string) => `${runDir}/sai504-${slug}-${name}.png`;

    // 1. Sign in as ephemeral Better Auth user.
    await createEphemeralUser(page);

    // 2. Open /chat.
    await page.goto("/chat");
    await page.waitForLoadState("domcontentloaded");
    await expect(page.getByRole("textbox", { name: "Message composer" })).toBeVisible({
      timeout: 30_000,
    });

    // 3. Sidebar surface matches device class.
    const rail = page.getByTestId("sidebar-rail");
    const trigger = page.getByTestId("mobile-nav-trigger");
    if (isPhone) {
      await expect(
        rail,
        `[${testInfo.project.name}] rail must be hidden at <md`
      ).toBeHidden();
      await expect(
        trigger,
        `[${testInfo.project.name}] mobile nav trigger must be visible at <md`
      ).toBeVisible();
    } else {
      await expect(
        rail,
        `[${testInfo.project.name}] rail must render at >=md`
      ).toBeVisible();
      await expect(
        trigger,
        `[${testInfo.project.name}] mobile nav trigger must be hidden at >=md`
      ).toBeHidden();
    }

    // GraphContextPanel is `xl:block` only — must stay hidden on phone + tablet.
    await expect(
      page.getByTestId("chat-graph-context-panel"),
      `[${testInfo.project.name}] graph context panel hides below xl`
    ).toBeHidden();

    // Composer visible + focusable; capture composer-focus screenshot.
    const composer = page.getByRole("textbox", { name: "Message composer" });
    await composer.click();
    await page.screenshot({ path: screenshotPath("composer-focus") });

    // 4. Send a deterministic prompt.
    await composer.fill(DETERMINISTIC_PROMPT);
    await page.getByRole("button", { name: "Send message" }).click();

    // 5. Await SSE reply rendered into the message list.
    await page
      .getByText(EXPECTED_REPLY, { exact: true })
      .first()
      .waitFor({ timeout: 60_000 });

    // 6. Verify message persisted via /api/proxy/chats/:id/messages.
    const conversation = await newestPersonalConversation(page);
    expect(conversation.project_id).toBeNull();
    await persistedAssistantMessage(page, conversation.id, EXPECTED_REPLY);

    // 7. Open IntelligencePicker — assert Drawer on phone, Popover on tablet.
    await page.getByRole("button", { name: "Model and reasoning" }).click();
    if (isPhone) {
      const drawer = page.getByTestId("intelligence-picker-drawer");
      await expect(
        drawer,
        `[${testInfo.project.name}] intelligence picker must use Drawer on phone`
      ).toBeVisible();
      await expect(
        page.getByTestId("intelligence-picker-popover"),
        `[${testInfo.project.name}] intelligence picker must NOT use Popover on phone`
      ).toHaveCount(0);
      await page.screenshot({ path: screenshotPath("intelligence-drawer") });
    } else {
      await expect(
        page.getByTestId("intelligence-picker-popover"),
        `[${testInfo.project.name}] intelligence picker stays a Popover on tablet`
      ).toBeVisible();
      await expect(
        page.getByTestId("intelligence-picker-drawer"),
        `[${testInfo.project.name}] tablet should not show the Drawer`
      ).toHaveCount(0);
    }

    // 8. Switch model to GPT-6 Luna (the non-default; visible in both compact + full views).
    await page.getByRole("button", { name: /GPT-6 Luna/ }).first().click();

    // Picker should close on selection — wait for the surface to detach.
    if (isPhone) {
      await expect(page.getByTestId("intelligence-picker-drawer")).toHaveCount(0, {
        timeout: 5_000,
      });
    } else {
      await expect(page.getByTestId("intelligence-picker-popover")).toHaveCount(0, {
        timeout: 5_000,
      });
    }

    // 9. Open ArtifactPicker — assert bottom Sheet on phone.
    await page.getByRole("button", { name: "Attach artifact" }).click();
    if (isPhone) {
      const sheet = page.getByTestId("artifact-picker-sheet");
      await expect(
        sheet,
        `[${testInfo.project.name}] artifact picker must use bottom Sheet on phone`
      ).toBeVisible();
      await expect(
        page.getByTestId("artifact-picker-popover"),
        `[${testInfo.project.name}] artifact picker must NOT use Popover on phone`
      ).toHaveCount(0);
      await page.screenshot({ path: screenshotPath("artifact-sheet") });
    } else {
      await expect(
        page.getByTestId("artifact-picker-popover"),
        `[${testInfo.project.name}] artifact picker stays a Popover on tablet`
      ).toBeVisible();
    }
    await page.keyboard.press("Escape");

    // 10. No horizontal page scroll.
    const widths = await page.evaluate(() => ({
      scrollWidth: document.body.scrollWidth,
      clientWidth: document.documentElement.clientWidth,
    }));
    expect(
      widths.scrollWidth,
      `[${testInfo.project.name}] no horizontal overflow expected`
    ).toBeLessThanOrEqual(widths.clientWidth + 1);
  });
});

test.beforeAll(({}, testInfo) => {
  console.log(
    `[mobile/chat] project=${testInfo.project.name} baseURL=${process.env.E2E_BASE_URL || "http://127.0.0.1:7894"}`
  );
});
