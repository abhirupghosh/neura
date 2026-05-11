import { expect, test } from "@playwright/test";

const projectPrompt =
  "Answer with the word formed by joining the first letters of: Bravo, Echo, Tango, Alpha. Output only that word.";
const personalPrompt =
  "Answer with the word formed by joining the first letters of: Gamma, Lima, Oscar, Bravo, Echo. Output only that word.";

type E2EConversation = { id: number; project_id: string | null; title: string };

async function createTestUser(
  page: import("@playwright/test").Page,
  email: string,
  password: string
) {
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
    data: {
      email,
      password,
      name: "Codex E2E",
    },
  });

  expect(res.ok(), await res.text()).toBeTruthy();
}

async function persistedAssistantMessage(
  page: import("@playwright/test").Page,
  conversationId: number,
  expected: string
) {
  await expect
    .poll(
      async () =>
        page.evaluate(async ({ id, expectedContent }) => {
          const res = await fetch(`/api/proxy/chats/${id}/messages`);
          if (!res.ok) throw new Error(`messages ${res.status}`);
          const messages = await res.json();
          const assistant = [...messages]
            .reverse()
            .find((message) => message.role === "assistant");
          return {
            status: assistant?.status,
            content: assistant?.content,
            matches: assistant?.status === "complete" && assistant?.content === expectedContent,
          };
        }, { id: conversationId, expectedContent: expected }),
      { timeout: 30_000 }
    )
    .toMatchObject({ matches: true });
}

async function newestConversationForScope(
  page: import("@playwright/test").Page,
  projectId: string | null
) {
  const conversations = (await page.evaluate(async ({ scopedProjectId }) => {
    const qs = scopedProjectId
      ? `?project_id=${encodeURIComponent(scopedProjectId)}`
      : "?personal_only=true";
    const res = await fetch(`/api/proxy/chats${qs}`);
    if (!res.ok) throw new Error(`chats ${res.status}`);
    return res.json();
  }, { scopedProjectId: projectId })) as E2EConversation[];

  const match = conversations.find((conversation: E2EConversation) =>
    projectId ? conversation.project_id === projectId : conversation.project_id === null
  );
  expect(match, `No persisted conversation found for ${projectId || "personal"} scope`).toBeTruthy();
  return match as E2EConversation;
}

test("project and personal chats can be created and persist", async ({ page }, testInfo) => {
  test.setTimeout(360_000);

  const stamp = [
    new Date().toISOString().replace(/[-:TZ.]/g, "").slice(0, 14),
    `r${testInfo.retry}`,
    `w${testInfo.workerIndex}`,
  ].join("-");
  const email = `codex-e2e-${stamp}@abhirupghosh.com`;
  const password = `CodexE2E-${stamp}-Neura!`;
  const projectName = `Codex E2E Chat ${stamp}`;
  const projectSlug = `codex-e2e-chat-${stamp}`;

  await createTestUser(page, email, password);
  await page.goto("/projects");
  await expect(page.getByRole("heading", { name: "Projects", exact: true })).toBeVisible();

  await page.getByRole("button", { name: "New Project" }).first().click();
  await page.getByPlaceholder("roadmap-automation").fill(projectSlug);
  await page.getByPlaceholder("Roadmap Automation").fill(projectName);
  await page
    .getByPlaceholder("What is this project about?")
    .fill("Created during the agent E2E chat persistence test.");
  await page.getByRole("button", { name: "Next", exact: true }).click();
  await expect(page.getByText("This project will be created without Linear")).toBeVisible();
  await page.getByRole("button", { name: "Next", exact: true }).click();
  await expect(page.getByText("Connect your GitHub account in Global Settings")).toBeVisible();
  await page.getByRole("button", { name: "Create project" }).click();
  await expect(page.getByText(projectName)).toBeVisible({ timeout: 30_000 });

  const projectCard = page.getByRole("link", { name: new RegExp(projectName) });
  const projectHref = await projectCard.getAttribute("href");
  expect(projectHref).toBeTruthy();
  const projectId = projectHref!.split("/")[2];
  await projectCard.click();
  await page.waitForURL(new RegExp(`/projects/${projectId}/board`));
  await page.locator("main nav").getByRole("link", { name: "Chat" }).click();
  await page.waitForURL(new RegExp(`/projects/${projectId}/chat`));
  await expect(page.getByText("Project chat").first()).toBeVisible();
  await expect(page.getByText("This conversation is saved to the current project.")).toBeVisible();

  await page.getByRole("button", { name: "Attach artifact" }).click();
  await expect(page.getByText("Artifacts")).toBeVisible();
  await page.keyboard.press("Escape");
  await page.getByRole("button", { name: "Model and reasoning" }).click();
  await page.getByRole("button", { name: "Configure intelligence" }).click();
  await page.getByRole("button", { name: "Standard" }).click();
  await page.keyboard.press("Escape");

  await page.getByRole("textbox", { name: "Message composer" }).fill(projectPrompt);
  await page.getByRole("button", { name: "Send message" }).click();
  await expect(page.getByText("BETA", { exact: true })).toBeVisible({ timeout: 120_000 });
  const projectConversation = await newestConversationForScope(page, projectId);
  await persistedAssistantMessage(page, projectConversation.id, "BETA");

  await page.getByRole("link", { name: "Personal Chat" }).click();
  await expect(page.getByText("Personal chat").first()).toBeVisible();
  await expect(
    page.getByText("This conversation is private to your personal workspace.")
  ).toBeVisible();
  await page.getByRole("textbox", { name: "Message composer" }).fill(personalPrompt);
  await page.getByRole("button", { name: "Send message" }).click();
  await expect(page.getByText("GLOBE", { exact: true })).toBeVisible({ timeout: 120_000 });
  const personalConversation = await newestConversationForScope(page, null);
  expect(personalConversation.project_id).toBeNull();
  await persistedAssistantMessage(page, personalConversation.id, "GLOBE");
});
