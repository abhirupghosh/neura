import { expect, test, type Page, type Request, type Route } from "@playwright/test";

const baseURL = process.env.E2E_BASE_URL || "https://localhost:7893";
const forbiddenImplementationCopy =
  /\b(?:Hermes|Gbrain|company[-_ ]?brain|MCP|Langfuse|Modal|OpenAI|Anthropic|Claude|Codex)\b|\/home\/|sk-proj-[A-Za-z0-9_-]+|gh[pousr]_[A-Za-z0-9_]+|xox[baprs]-[A-Za-z0-9-]+|\bBearer\s+[A-Za-z0-9._-]+|\bapi[-_ ]?key\b|\b(?:secret|password|passwd)\s*[:=]/i;
const expectedKnowledgeRequests = [
  "GET /status",
  "GET /sources",
  "GET /store",
  "GET /activity",
  "GET /conversations",
  "GET /reasoning",
  "GET /briefs",
  "GET /review",
  "GET /schedules",
  "GET /memory/credentials",
  "POST /sources/refresh",
  "POST /memory/query",
  "POST /automations/auto-daily-source-refresh/control",
  "DELETE /memory/credentials",
];

async function authenticate(page: Page) {
  await page.context().addCookies([
    {
      name: "better-auth.session_token",
      value: "intelligence-fixture-session",
      url: baseURL,
    },
  ]);
  await page.route("**/api/auth/**", async (route) => {
    await route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({
        session: {
          id: "session-intelligence-fixture",
          token: "intelligence-fixture-session",
          userId: "user-intelligence-fixture",
          expiresAt: "2030-01-01T00:00:00.000Z",
        },
        user: {
          id: "user-intelligence-fixture",
          name: "Neura Operator",
          email: "neura-e2e-intelligence@abhirupghosh.com",
          role: "admin",
          isActive: true,
        },
      }),
    });
  });
}

async function mockKnowledgeApi(page: Page) {
  const seenRequests = new Set<string>();
  const unexpectedRequests: string[] = [];
  const invalidRequests: string[] = [];
  const expectedRequestSet = new Set(expectedKnowledgeRequests);

  await page.route("**/api/proxy/knowledge/**", async (route) => {
    const request = route.request();
    const url = new URL(request.url());
    const path = url.pathname.split("/api/proxy/knowledge")[1] || "/";
    const method = request.method();
    const requestKey = `${method} ${path}`;
    seenRequests.add(requestKey);
    if (!expectedRequestSet.has(requestKey)) {
      unexpectedRequests.push(requestKey);
      await route.fulfill({ status: 500, body: "Unexpected knowledge request" });
      return;
    }

    if (method === "GET" && path === "/status") {
      await fulfillJson(route, statusResponse);
      return;
    }
    if (method === "GET" && path === "/sources") {
      await fulfillJson(route, sourcesResponse);
      return;
    }
    if (method === "GET" && path === "/store") {
      await fulfillJson(route, storeResponse);
      return;
    }
    if (method === "GET" && path === "/activity") {
      await fulfillJson(route, activityResponse);
      return;
    }
    if (method === "GET" && path === "/conversations") {
      await fulfillJson(route, conversationsResponse);
      return;
    }
    if (method === "GET" && path === "/reasoning") {
      await fulfillJson(route, reasoningResponse);
      return;
    }
    if (method === "GET" && path === "/briefs") {
      await fulfillJson(route, briefsResponse);
      return;
    }
    if (method === "GET" && path === "/review") {
      await fulfillJson(route, reviewResponse);
      return;
    }
    if (method === "GET" && path === "/schedules") {
      await fulfillJson(route, schedulesResponse);
      return;
    }
    if (method === "GET" && path === "/memory/credentials") {
      await fulfillJson(route, memoryCredentialStatusResponse);
      return;
    }
    if (method === "POST" && path === "/sources/refresh") {
      await fulfillJson(route, {
        results: [
          refreshQueued("slack"),
          refreshQueued("notion"),
          {
            status: "not_found",
            source_key: "github",
            automation_id: null,
            run_id: null,
            enqueued: null,
          },
        ],
      });
      return;
    }
    if (method === "POST" && path === "/memory/query") {
      const body = readJsonBody(request);
      const isValid =
        isRecord(body) &&
        body.question === "What source ownership decision did we make?" &&
        body.scope === "user" &&
        body.limit === 5;
      if (!isValid) {
        invalidRequests.push(`POST /memory/query ${JSON.stringify(body)}`);
        await route.fulfill({ status: 400, body: "Invalid memory query body" });
        return;
      }
      await fulfillJson(route, {
        status: "ready",
        answer: "Neura found the latest source ownership decision.",
        scope: "user",
        citations: [
          {
            title: "Source ownership note",
            source: "Notion",
            scope: "workspace",
            url: null,
          },
        ],
        confidence: 0.83,
        latency_ms: 187,
      });
      return;
    }
    if (
      method === "POST" &&
      path === "/automations/auto-daily-source-refresh/control"
    ) {
      const body = readJsonBody(request);
      if (!isRecord(body) || body.action !== "run") {
        invalidRequests.push(`${requestKey} ${JSON.stringify(body)}`);
        await route.fulfill({ status: 400, body: "Invalid automation control body" });
        return;
      }
      await fulfillJson(route, {
        status: "queued",
        action: "run",
        automation_id: "auto-daily-source-refresh",
        run_id: "run-fixture",
        enqueued: true,
      });
      return;
    }
    if (method === "DELETE" && path === "/memory/credentials") {
      await fulfillJson(route, {
        ...memoryCredentialStatusResponse,
        configured: false,
        revoked: true,
        revoked_at: "2026-06-15T11:58:00Z",
        policy_requirements: memoryCredentialStatusResponse.policy_requirements.map((item) =>
          item.key === "credential_provisioning"
            ? { ...item, status: "needs_setup" }
            : item,
        ),
      });
      return;
    }

    await route.fulfill({ status: 500, body: "Unexpected knowledge request" });
  });

  return { invalidRequests, seenRequests, unexpectedRequests };
}

async function fulfillJson(route: Route, body: unknown) {
  await route.fulfill({
    status: 200,
    contentType: "application/json",
    body: JSON.stringify(body),
  });
}

function refreshQueued(sourceKey: string) {
  return {
    status: "queued",
    source_key: sourceKey,
    automation_id: `auto-${sourceKey}`,
    run_id: `run-${sourceKey}`,
    enqueued: true,
  };
}

function readJsonBody(request: Request): unknown {
  try {
    return request.postDataJSON();
  } catch {
    return null;
  }
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return Boolean(value && typeof value === "object" && !Array.isArray(value));
}

const statusResponse = {
  enabled: true,
  generated_at: "2026-06-15T12:00:00Z",
  flags: {
    automations: true,
    automation_control: true,
    memory_credentials: true,
    memory_query: true,
    schedule_reconciliation: true,
    source_refresh: true,
  },
  capabilities: [
    {
      key: "knowledge",
      label: "Knowledge",
      scope: "organization",
      status: "ready",
      signals: ["source coverage", "metadata inventory"],
      detail: "Source metadata is visible in Neura.",
    },
    {
      key: "memory_answers",
      label: "Memory answers",
      scope: "user",
      status: "ready",
      signals: ["personal context", "source citations", "scoped answers"],
      detail: "Memory answers are ready through stored Neura credentials.",
    },
  ],
  managed_automations: [
    {
      key: "daily-source-refresh",
      name: "Daily Source Refresh",
      category: "source_refresh",
      source_keys: ["github", "linear", "notion", "slack"],
      source_labels: ["GitHub", "Linear", "Notion", "Slack"],
      schedule: "0 14 * * *",
      enabled: true,
      state: "active",
      last_status: "ok",
      last_run_at: "2026-06-15T11:45:00Z",
      next_run_at: "2026-06-16T14:00:00Z",
      output_artifact_count: 3,
      last_output_at: "2026-06-15T11:47:00Z",
    },
  ],
  managed_automations_updated_at: "2026-06-15T12:00:00Z",
  source_coverage: [],
  data_surfaces: [
    {
      key: "knowledge_store",
      label: "Knowledge Store",
      scope: "organization",
      records: ["entities", "relationships", "source facts"],
      receives: ["validated source events", "scheduled source pulls"],
      controls: ["source identity", "metadata retention"],
      detail: "Organization-level source memory.",
    },
    {
      key: "review_queue",
      label: "Review Queue",
      scope: "user",
      records: ["captured commitments", "brief actions", "review decisions"],
      receives: ["Slack mentions", "brief actions", "manual review"],
      controls: ["owner user", "item state", "source link"],
      detail: "User-owned work that needs human review.",
    },
    {
      key: "reasoning_context",
      label: "Reasoning Context",
      scope: "workspace",
      records: ["retrieval context", "tool results", "citations"],
      receives: ["memory questions", "workspace tool calls", "source evidence"],
      controls: ["timeouts", "citations", "sanitized answers"],
      detail: "Workspace-level inference metadata.",
    },
  ],
};

const sourceBase = {
  ingest_status: "ready",
  knowledge_status: "ready",
  managed_automation_count: 1,
  managed_automation_names: ["Daily Source Refresh"],
  signals: ["recent activity", "source metadata"],
  detail: "Recent source activity is visible in Neura.",
  freshness_status: "active",
  total_events: 5,
  processed_events: 4,
  open_events: 1,
  failed_events: 0,
  last_event_at: "2026-06-15T11:30:00Z",
  last_processed_at: "2026-06-15T11:35:00Z",
};

const sourcesResponse = {
  generated_at: "2026-06-15T12:00:00Z",
  activity_window_days: 30,
  unavailable: [],
  sources: [
    { ...sourceBase, key: "github", label: "GitHub", scope: "organization" },
    { ...sourceBase, key: "linear", label: "Linear", scope: "organization" },
    { ...sourceBase, key: "notion", label: "Notion", scope: "workspace" },
    { ...sourceBase, key: "slack", label: "Slack", scope: "user" },
    { ...sourceBase, key: "circleback", label: "Circleback", scope: "user" },
    { ...sourceBase, key: "calendar", label: "Calendar", scope: "user" },
  ],
};

const storeResponse = {
  generated_at: "2026-06-15T12:00:00Z",
  total_entities: 48,
  total_relationships: 35,
  total_facts: 92,
  dirty_entities: 4,
  latest_entity_at: "2026-06-15T11:20:00Z",
  unavailable: [],
  entity_types: [
    {
      key: "artifact",
      label: "Artifacts",
      kind: "entity_type",
      scope: "organization",
      total_entities: 20,
      dirty_entities: 2,
      latest_entity_at: "2026-06-15T11:20:00Z",
    },
    {
      key: "person",
      label: "People",
      kind: "entity_type",
      scope: "organization",
      total_entities: 8,
      dirty_entities: 0,
      latest_entity_at: "2026-06-15T10:10:00Z",
    },
  ],
  sources: [
    {
      key: "github",
      label: "GitHub",
      kind: "source",
      scope: "organization",
      total_entities: 18,
      dirty_entities: 1,
      latest_entity_at: "2026-06-15T11:20:00Z",
    },
    {
      key: "slack",
      label: "Slack",
      kind: "source",
      scope: "user",
      total_entities: 12,
      dirty_entities: 2,
      latest_entity_at: "2026-06-15T11:00:00Z",
    },
  ],
};

const activityResponse = {
  generated_at: "2026-06-15T12:00:00Z",
  unavailable: [],
  items: [
    {
      key: "managed-output-1",
      kind: "managed_output",
      label: "GitHub PR comment ingest output",
      scope: "organization",
      status: "recorded",
      occurred_at: "2026-06-15T11:47:00Z",
      detail: "Scheduled intelligence has 3 metadata-only output artifacts recorded.",
    },
    {
      key: "source-event-1",
      kind: "source_event",
      label: "Slack source activity",
      scope: "user",
      status: "processed",
      occurred_at: "2026-06-15T11:33:00Z",
      detail: "Recent Slack metadata was processed.",
    },
    {
      key: "managed-schedule-1",
      kind: "managed_schedule",
      label: "Daily Source Refresh schedule",
      scope: "organization",
      status: "ok",
      occurred_at: "2026-06-15T11:45:00Z",
      detail: "Managed source schedule last reported ok.",
    },
  ],
};

const conversationsResponse = {
  generated_at: "2026-06-15T12:00:00Z",
  unavailable: [],
  items: [
    {
      key: "slack-thread-1",
      kind: "slack_thread",
      label: "Slack thread",
      scope: "user",
      status: "active",
      message_count: 6,
      last_activity_at: "2026-06-15T11:25:00Z",
      detail: "Slack thread metadata is visible for your Neura user.",
    },
    {
      key: "chat-1",
      kind: "chat",
      label: "Neura chat",
      scope: "user",
      status: "active",
      message_count: 4,
      last_activity_at: "2026-06-15T10:40:00Z",
      detail: "Chat metadata is visible for your Neura user.",
    },
  ],
};

const reasoningResponse = {
  generated_at: "2026-06-15T12:00:00Z",
  unavailable: [],
  items: [
    {
      key: "reasoning-1",
      label: "Decision inference run",
      scope: "workspace",
      status: "recorded",
      total_tokens: 1800,
      reasoning_tokens: 260,
      occurred_at: "2026-06-15T11:28:00Z",
      detail: "Reasoning metadata is visible for your Neura workspace.",
    },
  ],
};

const briefsResponse = {
  generated_at: "2026-06-15T12:00:00Z",
  unavailable: [],
  items: [
    {
      key: "brief-1",
      kind: "meeting_delivery",
      label: "Meeting brief",
      scope: "user",
      status: "delivered",
      occurred_at: "2026-06-15T10:55:00Z",
      detail: "A meeting brief was delivered to your Neura workspace.",
    },
    {
      key: "brief-2",
      kind: "automation_run",
      label: "Daily follow-up brief",
      scope: "user",
      status: "succeeded",
      occurred_at: "2026-06-15T09:00:00Z",
      detail: "Brief automation metadata is visible without the brief body.",
    },
  ],
};

const reviewResponse = {
  generated_at: "2026-06-15T12:00:00Z",
  status: "ready",
  open_count: 4,
  suggested_count: 2,
  active_count: 1,
  snoozed_count: 1,
  other_count: 0,
  overdue_count: 1,
  due_soon_count: 2,
  latest_item_at: "2026-06-15T11:50:00Z",
  unavailable: [],
};

const memoryCredentialStatusResponse = {
  configured: true,
  revoked: false,
  token_url_configured: true,
  scope_configured: true,
  client_id_suffix: "cdef",
  updated_at: "2026-06-15T11:40:00Z",
  revoked_at: null,
  policy_requirements: [
    {
      key: "credential_provisioning",
      label: "Credential provisioning",
      status: "ready",
      detail: "Stored access is configured for runtime use.",
    },
    {
      key: "timeout_posture",
      label: "Timeout posture",
      status: "ready",
      detail: "Memory answers use Neura request timeouts.",
    },
    {
      key: "audit_trail",
      label: "Audit trail",
      status: "ready",
      detail: "Control activity metadata is available for credential actions.",
    },
    {
      key: "data_residency",
      label: "Data residency",
      status: "needs_review",
      detail:
        "Memory answers are not stored by this credential status path; allowed persistence still needs approval.",
    },
  ],
};

const schedulesResponse = {
  enabled: true,
  generated_at: "2026-06-15T12:00:00Z",
  status: "ready",
  unavailable: [],
  items: [
    {
      key: "daily-source-refresh",
      name: "Daily Source Refresh",
      scope: "organization",
      source_keys: ["github", "linear", "notion", "slack"],
      source_labels: ["GitHub", "Linear", "Notion", "Slack"],
      schedule: "0 14 * * *",
      enabled: true,
      ownership_status: "matched",
      authority_status: "neura_controlled",
      control_status: "controllable",
      neura_automation_ids: ["auto-daily-source-refresh"],
      detail: "Matched to one Neura automation.",
    },
    {
      key: "meeting-inference",
      name: "Meeting Inference",
      scope: "user",
      source_keys: ["calendar", "circleback"],
      source_labels: ["Calendar", "Circleback"],
      schedule: "*/30 * * * *",
      enabled: true,
      ownership_status: "visible_only",
      authority_status: "adoption_candidate",
      control_status: "visible_only",
      neura_automation_ids: [],
      detail: "Visible only.",
    },
  ],
};

test("renders unified intelligence and control surfaces without implementation copy", async ({
  page,
}) => {
  const browserErrors: string[] = [];
  page.on("pageerror", (error) => {
    browserErrors.push(error.message);
  });
  page.on("console", (message) => {
    if (message.type() === "error") {
      browserErrors.push(message.text());
    }
  });

  await authenticate(page);
  const knowledgeApi = await mockKnowledgeApi(page);

  await page.goto("/intelligence");

  const main = page.locator("main");
  await expect(main.getByRole("heading", { name: "Intelligence" })).toBeVisible();
  await expect(page.getByTestId("intelligence-summary")).toContainText("Capabilities");
  await expect(page.getByTestId("source-health-panel")).toContainText("GitHub");
  await expect(page.getByTestId("source-health-panel")).toContainText("Linear");
  await expect(page.getByTestId("source-health-panel")).toContainText("Notion");
  await expect(page.getByTestId("source-health-panel")).toContainText("Slack");
  await expect(page.getByTestId("source-health-panel")).toContainText("Circleback");
  await expect(page.getByTestId("source-health-panel")).toContainText("Calendar");
  await expect(page.getByTestId("knowledge-store-panel")).toContainText("Artifacts");
  await expect(page.getByTestId("activity-panel")).toContainText(
    "GitHub PR comment ingest output",
  );
  await expect(page.getByTestId("conversation-activity-panel")).toContainText(
    "Slack thread",
  );
  await expect(page.getByTestId("reasoning-activity-panel")).toContainText(
    "Decision inference run",
  );
  await expect(page.getByTestId("brief-activity-panel")).toContainText(
    "Daily follow-up brief",
  );
  await expect(page.getByTestId("data-map-panel")).toContainText("Organization");
  await expect(page.getByTestId("data-map-panel")).toContainText("User");
  await expect(page.getByTestId("data-map-panel")).toContainText("Workspace");
  await expect(page.getByTestId("review-queue-panel")).toContainText("4 open");
  await expect(page.getByTestId("schedule-ownership-panel")).toContainText(
    "Daily Source Refresh",
  );
  await expect(page.getByTestId("schedule-ownership-panel")).toContainText(
    "Neura controlled",
  );
  await expect(page.getByTestId("schedule-ownership-panel")).toContainText(
    "Meeting Inference",
  );
  await expect(page.getByTestId("schedule-ownership-panel")).toContainText(
    "Adoption candidate",
  );
  await expect(page.getByTestId("memory-access-panel")).toContainText(
    "Stored access configured",
  );
  await expect(page.getByTestId("memory-access-panel")).toContainText("...cdef");
  await expect(page.getByTestId("memory-access-panel")).toContainText(
    "Policy readiness",
  );
  await expect(page.getByTestId("memory-access-panel")).toContainText(
    "Credential provisioning",
  );
  await expect(page.getByTestId("memory-access-panel")).toContainText(
    "Timeout posture",
  );
  await expect(page.getByTestId("memory-access-panel")).toContainText("Audit trail");
  await expect(page.getByTestId("memory-access-panel")).toContainText(
    "Data residency",
  );

  await main.getByRole("button", { name: "Refresh all" }).click();
  await expect(page.getByTestId("source-health-panel")).toContainText(
    "Source refresh: 2 queued, 1 need attention",
  );
  await expect(page.getByTestId("source-health-panel")).toContainText(
    "Refresh queued",
  );

  await page
    .getByTestId("schedule-ownership-panel")
    .getByRole("button", { name: "Run" })
    .click();
  await expect(page.getByTestId("schedule-ownership-panel")).toContainText(
    "Run queued",
  );

  await page.getByTestId("memory-access-panel").getByRole("button", { name: "Revoke" }).click();
  await expect(page.getByTestId("memory-access-panel")).toContainText(
    "Stored access revoked.",
  );
  await expect(page.getByTestId("memory-access-panel")).toContainText(
    "Store approved access before enabling memory answers.",
  );

  await main
    .getByPlaceholder("Ask a memory question")
    .fill("What source ownership decision did we make?");
  await main.getByRole("button", { name: "Ask" }).click();
  await expect(page.getByTestId("memory-panel")).toContainText(
    "Neura found the latest source ownership decision.",
  );
  await expect(page.getByTestId("memory-panel")).toContainText("Source ownership note");

  await expect(page.locator("body")).not.toContainText(forbiddenImplementationCopy);
  expect(Array.from(knowledgeApi.seenRequests).sort()).toEqual(
    [...expectedKnowledgeRequests].sort(),
  );
  for (const request of expectedKnowledgeRequests) {
    expect(knowledgeApi.seenRequests).toContain(request);
  }
  expect(knowledgeApi.unexpectedRequests).toEqual([]);
  expect(knowledgeApi.invalidRequests).toEqual([]);
  expect(browserErrors).toEqual([]);
});
