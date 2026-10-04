import { expect, test, type Page } from "@playwright/test";

const baseURL = process.env.E2E_BASE_URL || "https://localhost:7893";

async function authenticate(page: Page, user: { id: string; name: string; email: string }) {
  await page.context().addCookies([
    {
      name: "better-auth.session_token",
      value: `${user.id}-fixture-session`,
      url: baseURL,
    },
  ]);
  await page.route("**/api/auth/**", async (route) => {
    await route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({
        session: {
          id: `session-${user.id}`,
          token: `${user.id}-fixture-session`,
          userId: user.id,
          expiresAt: "2030-01-01T00:00:00.000Z",
        },
        user: {
          id: user.id,
          name: user.name,
          email: user.email,
          role: "admin",
          isActive: true,
        },
      }),
    });
  });
}

async function mockChatApi(
  page: Page,
  options: {
    title: string;
    messages: Array<Record<string, unknown>>;
    afterSendMessages?: Array<Record<string, unknown>>;
  }
) {
  let currentMessages = options.messages;
  await page.route("**/api/proxy/chats/defaults", async (route) => {
    await route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({
        default_model: "openai/gpt-6.1-sol",
        default_reasoning_effort: "medium",
      }),
    });
  });
  await page.route("**/api/proxy/chats/1/messages", async (route) => {
    if (route.request().method() === "POST") {
      currentMessages = options.afterSendMessages || currentMessages;
      await route.fulfill({
        status: 200,
        contentType: "text/event-stream",
        body: [
          'data: {"type":"message.created","message_id":"99","role":"assistant"}',
          "",
          'data: {"type":"message.delta","message_id":"99","delta":"Sapna G profile"}',
          "",
          'data: {"type":"done","message_id":"99","model":"openai/gpt-6.1-sol"}',
          "",
          "",
        ].join("\n"),
      });
      return;
    }
    await route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify(currentMessages),
    });
  });
  await page.route("**/api/proxy/chats?*", async (route) => {
    await route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify([
        {
          id: 1,
          user_id: "fixture-user",
          project_id: null,
          title: options.title,
        },
      ]),
    });
  });
}

test("flow 2b.1 renders graph grounding, citation drawer, and persisted citations", async ({
  page,
}) => {
  await authenticate(page, {
    id: "user-a",
    name: "Codex User A",
    email: "codex-e2e-a@abhirupghosh.com",
  });
  await mockChatApi(page, {
    title: "Grounded chat",
    messages: chatPanelMessages({ includeAddenda: true }),
  });

  await page.goto("/chat");
  await page.getByRole("button", { name: /Grounded chat/ }).click();

  await expect(page.getByText("The chat panel exists to keep graph context visible.")).toBeVisible();
  await expect(page.getByRole("button", { name: "Open github evidence" })).toBeVisible();
  await expect(page.getByTestId("chat-graph-context-panel")).toContainText("abc123");
  await expect(page.getByTestId("chat-graph-context-panel")).toContainText("Sapna G");
  await expect(page.getByTestId("chat-graph-context-panel")).toContainText(
    "Chat panel design review"
  );
  await expect(page.getByRole("button", { name: "Show the design meeting evidence" })).toBeVisible();

  await page.getByRole("button", { name: "Open github evidence" }).click();
  const drawer = page.getByRole("dialog", { name: "Chat evidence" });
  await expect(drawer).toBeVisible();
  await expect(drawer).toContainText("Asker visibility: visible");
  await expect(drawer).toContainText("Open in source system");
});

test("flow 2b.2 isolates per-asker addenda between users", async ({ browser }) => {
  const userAContext = await browser.newContext({ baseURL, ignoreHTTPSErrors: true });
  const userAPage = await userAContext.newPage();
  await authenticate(userAPage, {
    id: "user-a-touchpoint",
    name: "User A",
    email: "codex-e2e-a@abhirupghosh.com",
  });
  await mockChatApi(userAPage, {
    title: "Sapna with touchpoints",
    messages: sapnaPostgresMessages({ includeAddenda: true }),
  });
  await userAPage.goto("/chat");
  await userAPage.getByRole("button", { name: /Sapna with touchpoints/ }).click();
  await expect(userAPage.getByText("Sapna's canonical stance")).toBeVisible();
  await expect(userAPage.getByTestId("chat-per-asker-addenda")).toContainText(
    "Visible only to you"
  );
  await userAContext.close();

  const userBContext = await browser.newContext({ baseURL, ignoreHTTPSErrors: true });
  const userBPage = await userBContext.newPage();
  await authenticate(userBPage, {
    id: "user-b",
    name: "User B",
    email: "codex-e2e-b@abhirupghosh.com",
  });
  await mockChatApi(userBPage, {
    title: "Sapna no touchpoints",
    messages: sapnaPostgresMessages({ includeAddenda: false }),
  });
  await userBPage.goto("/chat");
  await userBPage.getByRole("button", { name: /Sapna no touchpoints/ }).click();
  await expect(userBPage.getByText("Sapna's canonical stance")).toBeVisible();
  await expect(userBPage.getByTestId("chat-per-asker-addenda")).toHaveCount(0);
  await userBContext.close();
});

test("flow 2b.3 suggests and submits slash profile command", async ({ page }) => {
  await authenticate(page, {
    id: "user-a",
    name: "Codex User A",
    email: "codex-e2e-a@abhirupghosh.com",
  });
  await mockChatApi(page, {
    title: "Slash commands",
    messages: [],
    afterSendMessages: profileMessages,
  });

  await page.goto("/chat");
  await page.getByRole("button", { name: /Slash commands/ }).click();
  await page.getByRole("textbox", { name: "Message composer" }).fill("/");
  await expect(page.getByRole("option", { name: "/profile {name}" })).toBeVisible();
  await page.keyboard.press("Escape");
  await expect(page.getByRole("option", { name: "/profile {name}" })).toHaveCount(0);
  await expect(page.getByRole("textbox", { name: "Message composer" })).toHaveValue("/");
  await page.keyboard.press("ArrowDown");
  await page.keyboard.press("ArrowDown");
  await page.getByRole("textbox", { name: "Message composer" }).fill("/pro");
  const profileOption = page.getByRole("option", { name: "/profile {name}" });
  await expect(profileOption).toBeVisible();
  await expect(profileOption).toHaveAttribute("aria-selected", "true");
  await page.keyboard.press("Enter");
  await expect(page.getByRole("textbox", { name: "Message composer" })).toHaveValue("/profile ");
  await page.getByRole("textbox", { name: "Message composer" }).fill("/profile sapna-g");
  await page.keyboard.press("Enter");

  await expect(page.getByText("Sapna G profile")).toBeVisible();
  await expect(page.getByRole("button", { name: "Open profile evidence" })).toBeVisible();
});

function chatPanelMessages({ includeAddenda }: { includeAddenda: boolean }) {
  return [
    {
      id: 1,
      conversation_id: 1,
      author_user_id: "user-a",
      role: "user",
      content: "Why does the chat panel exist? Trace it from commits to design discussions.",
      status: "complete",
    },
    assistantMessage({
      id: 2,
      content: "The chat panel exists to keep graph context visible.",
      sourceId: "github-chat-panel",
      sourceLabel: "github",
      sourceSystem: "github",
      sourceExcerpt: "Commit abc123 introduced the chat panel shell.",
      graphContext: {
        entities: [
          {
            id: "github-commit-chat-panel",
            type: "commit",
            label: "abc123 chat panel commit",
            subtitle: "GitHub",
            source_system: "github",
          },
          {
            id: "person-sapna-g",
            type: "person",
            label: "Sapna G",
            subtitle: "Design reviewer",
            source_system: "slack",
          },
          {
            id: "meeting-chat-panel-design",
            type: "meeting",
            label: "Chat panel design review",
            subtitle: "Design review",
            source_system: "notion",
          },
        ],
        trace: [
          {
            id: "trace-github-chat-panel",
            title: "GitHub commit",
            description: "Chat panel shell landed.",
            source_system: "github",
          },
        ],
      },
      addenda: includeAddenda
        ? [
            {
              id: "personal-addendum",
              text: "Visible only to you because of prior Sapna touchpoints.",
            },
          ]
        : [],
      followups: ["Show the design meeting evidence"],
    }),
  ];
}

function sapnaPostgresMessages({ includeAddenda }: { includeAddenda: boolean }) {
  return [
    {
      id: 1,
      conversation_id: 1,
      author_user_id: "fixture-user",
      role: "user",
      content: "What's Sapna's stance on Postgres?",
      status: "complete",
    },
    assistantMessage({
      id: 2,
      content: "Sapna's canonical stance is that Postgres is acceptable with rollback gates.",
      sourceId: "linear-sapna-postgres",
      sourceLabel: "linear",
      sourceSystem: "linear",
      sourceExcerpt: "Rollback and RLS checks must be explicit.",
      graphContext: {
        entities: [
          {
            id: "person-sapna-g",
            type: "person",
            label: "Sapna G",
            subtitle: "Postgres reviewer",
            source_system: "linear",
          },
        ],
        trace: [],
      },
      addenda: includeAddenda
        ? [
            {
              id: "sapna-postgres-personal-touchpoint",
              text: "Visible only to you because of prior Sapna touchpoints.",
            },
          ]
        : [],
      followups: ["Trace Sapna's Postgres comments"],
    }),
  ];
}

const profileMessages = [
  {
    id: 1,
    conversation_id: 1,
    author_user_id: "user-a",
    role: "user",
    content: "/profile sapna-g",
    status: "complete",
  },
  assistantMessage({
    id: 99,
    content:
      "Sapna G profile\nRole: product and design reviewer\nCurrent stance: keep graph evidence visible.",
    sourceId: "profile-sapna-g",
    sourceLabel: "profile",
    sourceSystem: "entity",
    sourceExcerpt: "Sapna G reviews product direction and design evidence.",
    graphContext: {
      entities: [
        {
          id: "person-sapna-g",
          type: "person",
          label: "Sapna G",
          subtitle: "Product and design reviewer",
          source_system: "entity",
        },
      ],
      trace: [],
    },
    addenda: [],
    followups: ["Trace Sapna's Postgres stance"],
  }),
];

function assistantMessage({
  id,
  content,
  sourceId,
  sourceLabel,
  sourceSystem,
  sourceExcerpt,
  graphContext,
  addenda,
  followups,
}: {
  id: number;
  content: string;
  sourceId: string;
  sourceLabel: string;
  sourceSystem: string;
  sourceExcerpt: string;
  graphContext: Record<string, unknown>;
  addenda: Array<Record<string, unknown>>;
  followups: string[];
}) {
  return {
    id,
    conversation_id: 1,
    role: "assistant",
    content,
    status: "complete",
    model: "openai/gpt-6.1-sol",
    tool_calls: [
      {
        type: "tool.result",
        tool_name: "graph.grounding",
        result: {
          type: "graph.grounding",
          source_pills: [
            {
              id: sourceId,
              label: sourceLabel,
              source_system: sourceSystem,
              excerpt: sourceExcerpt,
              url: `https://example.com/${sourceId}`,
              asker_visibility: {
                visible: true,
                label: "Asker visibility: visible",
                reason: "This source is visible to the asker.",
              },
            },
          ],
          graph_context: graphContext,
          cited_entity_ids: ["person-sapna-g"],
          per_asker_addenda: addenda,
          suggested_followups: followups,
        },
      },
    ],
  };
}
