import React, { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import useSWR from "swr";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import IntelligencePage, { unavailableMetadataMessage } from "./page";
import {
  KnowledgeApiError,
  type MemoryCredentialStatusResponse,
  controlKnowledgeSchedule,
  queryKnowledgeMemory,
  refreshAllKnowledgeSources,
  refreshKnowledgeSource,
  revokeKnowledgeMemoryCredentials,
} from "@/lib/knowledge";

const knowledgeMocks = vi.hoisted(() => ({
  controlKnowledgeSchedule: vi.fn(),
  queryKnowledgeMemory: vi.fn(),
  readKnowledgeActivity: vi.fn(),
  readKnowledgeBriefs: vi.fn(),
  readKnowledgeConversations: vi.fn(),
  readKnowledgeMemoryCredentials: vi.fn(),
  readKnowledgeReasoning: vi.fn(),
  readKnowledgeReview: vi.fn(),
  readKnowledgeSchedules: vi.fn(),
  readKnowledgeStore: vi.fn(),
  readKnowledgeSources: vi.fn(),
  readKnowledgeStatus: vi.fn(),
  refreshAllKnowledgeSources: vi.fn(),
  refreshKnowledgeSource: vi.fn(),
  revokeKnowledgeMemoryCredentials: vi.fn(),
}));

vi.mock("@/lib/knowledge", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/lib/knowledge")>();
  return {
    ...actual,
    controlKnowledgeSchedule: knowledgeMocks.controlKnowledgeSchedule,
    queryKnowledgeMemory: knowledgeMocks.queryKnowledgeMemory,
    readKnowledgeActivity: knowledgeMocks.readKnowledgeActivity,
    readKnowledgeBriefs: knowledgeMocks.readKnowledgeBriefs,
    readKnowledgeConversations: knowledgeMocks.readKnowledgeConversations,
    readKnowledgeMemoryCredentials: knowledgeMocks.readKnowledgeMemoryCredentials,
    readKnowledgeReasoning: knowledgeMocks.readKnowledgeReasoning,
    readKnowledgeReview: knowledgeMocks.readKnowledgeReview,
    readKnowledgeSchedules: knowledgeMocks.readKnowledgeSchedules,
    readKnowledgeStore: knowledgeMocks.readKnowledgeStore,
    readKnowledgeSources: knowledgeMocks.readKnowledgeSources,
    readKnowledgeStatus: knowledgeMocks.readKnowledgeStatus,
    refreshAllKnowledgeSources: knowledgeMocks.refreshAllKnowledgeSources,
    refreshKnowledgeSource: knowledgeMocks.refreshKnowledgeSource,
    revokeKnowledgeMemoryCredentials: knowledgeMocks.revokeKnowledgeMemoryCredentials,
  };
});

vi.mock("swr", () => ({
  default: vi.fn(),
}));

const statusResponse = {
  enabled: true,
  generated_at: "2026-06-15T11:00:00Z",
  flags: {
    automations: true,
    automation_control: true,
    memory_credentials: false,
    memory_query: false,
    schedule_reconciliation: true,
    source_refresh: true,
  },
  capabilities: [
    {
      key: "knowledge",
      label: "Knowledge",
      scope: "organization",
      status: "ready",
      signals: [],
      detail: "Ready",
    },
  ],
  managed_automations: [],
  managed_automations_updated_at: null,
  source_coverage: [],
  data_surfaces: [
    {
      key: "source_events",
      label: "Source events",
      scope: "organization",
      records: ["webhook deliveries", "polling snapshots", "manual resync requests"],
      receives: ["source webhooks", "scheduled source pulls"],
      controls: ["deduplication", "processing state"],
      detail: "Raw source changes enter Neura here before becoming knowledge.",
    },
    {
      key: "review_queue",
      label: "Review queue",
      scope: "user",
      records: ["captured commitments", "brief actions", "review decisions"],
      receives: ["Slack mentions", "brief actions", "automation review gates"],
      controls: ["owner user", "item state", "source link"],
      detail: "Human-reviewable work stays user-scoped.",
    },
    {
      key: "reasoning_context",
      label: "Reasoning context",
      scope: "workspace",
      records: ["tool results", "retrieval context", "citations"],
      receives: ["memory questions", "workspace tool calls", "source evidence"],
      controls: ["tool configuration", "timeout posture", "sanitized answers"],
      detail: "Scoped intelligence context.",
    },
  ],
};

const sourcesResponse = {
  generated_at: "2026-06-15T11:00:00Z",
  activity_window_days: 30,
  unavailable: ["source_events", "raw_internal_table"],
  sources: [
    {
      key: "slack",
      label: "Slack",
      scope: "workspace",
      ingest_status: "ready",
      knowledge_status: "ready",
      managed_automation_count: 0,
      managed_automation_names: [],
      signals: [],
      detail: "Ready",
      freshness_status: "active",
      total_events: 3,
      processed_events: 2,
      open_events: 1,
      failed_events: 0,
      last_event_at: "2026-06-15T10:30:00Z",
      last_processed_at: "2026-06-15T10:45:00Z",
    },
    {
      key: "figma",
      label: "Figma files",
      scope: "organization",
      ingest_status: "ready",
      knowledge_status: "available",
      managed_automation_count: 0,
      managed_automation_names: [],
      signals: ["observed activity", "source metadata", "recent events"],
      detail: "Recent source activity is visible in Neura.",
      freshness_status: "active",
      total_events: 1,
      processed_events: 1,
      open_events: 0,
      failed_events: 0,
      last_event_at: "2026-06-15T09:30:00Z",
      last_processed_at: "2026-06-15T09:31:00Z",
    },
    {
      key: "circleback",
      label: "Circleback",
      scope: "organization",
      ingest_status: "ready",
      knowledge_status: "available",
      managed_automation_count: 0,
      managed_automation_names: [],
      signals: ["observed activity", "source metadata", "recent events"],
      detail: "Recent source activity is visible in Neura.",
      freshness_status: "active",
      total_events: 5,
      processed_events: 5,
      open_events: 0,
      failed_events: 0,
      last_event_at: "2026-06-15T09:15:00Z",
      last_processed_at: "2026-06-15T09:16:00Z",
    },
  ],
};

const storeResponse = {
  generated_at: "2026-06-15T11:00:00Z",
  total_entities: 6,
  total_relationships: 4,
  total_facts: 5,
  dirty_entities: 2,
  latest_entity_at: "2026-06-15T09:00:00Z",
  unavailable: ["knowledge_entities"],
  entity_types: [
    {
      key: "artifact",
      label: "Artifacts",
      kind: "entity_type",
      scope: "organization",
      total_entities: 3,
      dirty_entities: 1,
      latest_entity_at: "2026-06-15T09:00:00Z",
    },
    {
      key: "person",
      label: "People",
      kind: "entity_type",
      scope: "organization",
      total_entities: 2,
      dirty_entities: 1,
      latest_entity_at: "2026-06-15T08:00:00Z",
    },
  ],
  sources: [
    {
      key: "github",
      label: "GitHub",
      kind: "source",
      scope: "organization",
      total_entities: 3,
      dirty_entities: 1,
      latest_entity_at: "2026-06-15T09:00:00Z",
    },
    {
      key: "other",
      label: "Other sources",
      kind: "source",
      scope: "organization",
      total_entities: 3,
      dirty_entities: 1,
      latest_entity_at: "2026-06-15T08:00:00Z",
    },
  ],
};

const activityResponse = {
  generated_at: "2026-06-15T11:00:00Z",
  unavailable: ["automation_runs"],
  items: [
    {
      key: "control-1",
      kind: "control_event",
      label: "Source refresh control",
      scope: "user",
      status: "responded",
      occurred_at: "2026-06-15T10:50:00Z",
      detail: "Slack control command was responded.",
    },
    {
      key: "schedule-1",
      kind: "managed_schedule",
      label: "GitHub PR comment ingest schedule",
      scope: "organization",
      status: "ok",
      occurred_at: "2026-06-15T08:45:00Z",
      detail: "Managed source schedule last reported ok.",
    },
    {
      key: "output-1",
      kind: "managed_output",
      label: "GitHub PR comment ingest output",
      scope: "organization",
      status: "recorded",
      occurred_at: "2026-06-15T08:50:00Z",
      detail: "Scheduled intelligence has 1 metadata-only output artifact recorded.",
    },
  ],
};

const conversationsResponse = {
  generated_at: "2026-06-15T11:00:00Z",
  unavailable: ["conversation_memory"],
  items: [
    {
      key: "slack-thread-0",
      kind: "slack_thread",
      label: "Slack thread",
      scope: "user",
      status: "active",
      message_count: 4,
      last_activity_at: "2026-06-15T10:15:00Z",
      detail: "Slack thread metadata is visible for your Neura user.",
    },
    {
      key: "chat-0",
      kind: "chat",
      label: "Chat conversation",
      scope: "user",
      status: "active",
      message_count: 6,
      last_activity_at: "2026-06-15T09:00:00Z",
      detail: "Chat metadata is visible for your Neura user.",
    },
  ],
};

const reasoningResponse = {
  generated_at: "2026-06-15T11:00:00Z",
  unavailable: ["reasoning_activity"],
  items: [
    {
      key: "reasoning-1",
      label: "Slack reasoning",
      scope: "user",
      status: "recorded",
      total_tokens: 1200,
      reasoning_tokens: 180,
      occurred_at: "2026-06-15T10:20:00Z",
      detail: "Reasoning metadata is visible for your Neura user.",
    },
  ],
};

const briefsResponse = {
  generated_at: "2026-06-15T11:00:00Z",
  unavailable: ["brief_deliveries"],
  items: [
    {
      key: "brief-1",
      kind: "meeting_delivery",
      label: "Meeting brief",
      scope: "user",
      status: "delivered",
      occurred_at: "2026-06-15T10:45:00Z",
      detail: "A meeting brief was delivered to your Neura workspace.",
    },
    {
      key: "brief-2",
      kind: "automation_run",
      label: "Daily to-do brief",
      scope: "user",
      status: "succeeded",
      occurred_at: "2026-06-15T07:31:00Z",
      detail: "Brief automation metadata is visible without the brief body.",
    },
  ],
};

const schedulesResponse = {
  enabled: true,
  generated_at: "2026-06-15T11:00:00Z",
  status: "ready",
  unavailable: ["automation_registry"],
  summary: {
    total: 2,
    neura_controlled: 1,
    adoption_candidates: 1,
    needs_review: 0,
    observed_only: 0,
    controllable: 1,
    not_controllable: 1,
    next_review: "adoption_candidates",
  },
  items: [
    {
      key: "github-pr-comment-ingest",
      name: "GitHub PR comment ingest",
      scope: "organization",
      source_keys: ["github"],
      source_labels: ["GitHub"],
      schedule: "*/15 * * * *",
      enabled: true,
      ownership_status: "matched",
      authority_status: "neura_controlled",
      control_status: "controllable",
      control_key: "github-pr-comment-ingest",
      automation_match_count: 1,
      detail: "Matched to one Neura automation.",
    },
    {
      key: "circleback-incremental-import",
      name: "Circleback incremental import",
      scope: "organization",
      source_keys: ["circleback"],
      source_labels: ["Circleback"],
      schedule: "*/30 * * * *",
      enabled: true,
      ownership_status: "visible_only",
      authority_status: "adoption_candidate",
      control_status: "visible_only",
      control_key: null,
      automation_match_count: 0,
      detail: "Visible only.",
    },
  ],
};

const reviewResponse = {
  generated_at: "2026-06-15T11:00:00Z",
  status: "ready",
  open_count: 3,
  suggested_count: 1,
  active_count: 1,
  snoozed_count: 1,
  other_count: 0,
  overdue_count: 1,
  due_soon_count: 1,
  latest_item_at: "2026-06-15T10:45:00Z",
  unavailable: ["review_items"],
};

const memoryCredentialPolicyRequirements: NonNullable<
  MemoryCredentialStatusResponse["policy_requirements"]
> = [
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
];

const memoryCredentialStatusResponse = {
  configured: true,
  revoked: false,
  token_url_configured: true,
  scope_configured: true,
  client_id_suffix: "cdef",
  updated_at: "2026-06-15T10:35:00Z",
  revoked_at: null,
  policy_requirements: memoryCredentialPolicyRequirements,
  policy_summary: {
    total: 4,
    ready: 3,
    needs_setup: 0,
    needs_review: 1,
    next_review: "data_residency_review",
  },
};

const memoryAnswersCapability = {
  key: "memory_answers",
  label: "Memory answers",
  scope: "user",
  status: "ready",
  signals: ["personal context", "source citations", "scoped answers"],
  detail: "Neura can answer scoped memory questions.",
};

const useSWRMock = vi.mocked(useSWR);
const controlKnowledgeScheduleMock = vi.mocked(controlKnowledgeSchedule);
const queryKnowledgeMemoryMock = vi.mocked(queryKnowledgeMemory);
const refreshAllKnowledgeSourcesMock = vi.mocked(refreshAllKnowledgeSources);
const refreshKnowledgeSourceMock = vi.mocked(refreshKnowledgeSource);
const revokeKnowledgeMemoryCredentialsMock = vi.mocked(
  revokeKnowledgeMemoryCredentials,
);

describe("IntelligencePage", () => {
  let container: HTMLDivElement;
  let root: Root;

  beforeEach(() => {
    useSWRMock.mockImplementation((key: unknown) => {
      if (key === null) {
        return { data: undefined, isLoading: false } as ReturnType<typeof useSWR>;
      }
      if (key === "knowledge-status") {
        return { data: statusResponse, isLoading: false } as ReturnType<typeof useSWR>;
      }
      if (key === "knowledge-sources") {
        return { data: sourcesResponse, isLoading: false } as ReturnType<typeof useSWR>;
      }
      if (key === "knowledge-store") {
        return { data: storeResponse, isLoading: false } as ReturnType<typeof useSWR>;
      }
      if (key === "knowledge-schedules") {
        return { data: schedulesResponse, isLoading: false } as ReturnType<typeof useSWR>;
      }
      if (key === "knowledge-conversations") {
        return { data: conversationsResponse, isLoading: false } as ReturnType<typeof useSWR>;
      }
      if (key === "knowledge-reasoning") {
        return { data: reasoningResponse, isLoading: false } as ReturnType<typeof useSWR>;
      }
      if (key === "knowledge-briefs") {
        return { data: briefsResponse, isLoading: false } as ReturnType<typeof useSWR>;
      }
      if (key === "knowledge-review") {
        return { data: reviewResponse, isLoading: false } as ReturnType<typeof useSWR>;
      }
      if (key === "knowledge-memory-credentials") {
        return {
          data: memoryCredentialStatusResponse,
          isLoading: false,
        } as ReturnType<typeof useSWR>;
      }
      return { data: activityResponse, isLoading: false } as ReturnType<typeof useSWR>;
    });
    container = document.createElement("div");
    document.body.appendChild(container);
    root = createRoot(container);
  });

  afterEach(() => {
    act(() => {
      root.unmount();
    });
    container.remove();
    vi.clearAllMocks();
  });

  it("renders safe unavailable metadata messages and disables memory ask when unavailable", async () => {
    await act(async () => {
      root.render(<IntelligencePage />);
    });

    expect(container.textContent).toContain(
      "Unavailable metadata: Source activity, 1 additional metadata area.",
    );
    expect(container.textContent).toContain(
      "Unavailable metadata: Automation activity.",
    );
    expect(container.textContent).toContain("Source refresh control");
    expect(container.textContent).toContain("GitHub PR comment ingest schedule");
    const scheduleStatusBadge = Array.from(
      container.querySelectorAll('[data-slot="status-badge"]'),
    ).find((element) => element.textContent === "Ok");
    expect(scheduleStatusBadge?.className).toContain("bg-surface-success");
    expect(container.textContent).toContain(
      "Unavailable metadata: Schedule control metadata.",
    );
    expect(container.textContent).toContain(
      "Unavailable metadata: Review items.",
    );
    expect(container.textContent).toContain(
      "Unavailable metadata: Conversation memory.",
    );
    expect(container.textContent).toContain(
      "Unavailable metadata: Reasoning activity.",
    );
    expect(container.textContent).toContain(
      "Unavailable metadata: Brief deliveries.",
    );
    expect(container.textContent).toContain(
      "Unavailable metadata: Knowledge entities.",
    );
    expect(container.textContent).not.toContain("source_events");
    expect(container.textContent).not.toContain("automation_runs");
    expect(container.textContent).not.toContain("control_events");
    expect(container.textContent).not.toContain("knowledge_entities");
    expect(container.textContent).not.toContain("automation_registry");
    expect(container.textContent).not.toContain("review_items");
    expect(container.textContent).not.toContain("brief_deliveries");
    expect(container.textContent).not.toContain("raw_internal_table");
    expect(container.textContent).toContain("Data Map");
    expect(container.textContent).toContain("Source events");
    expect(container.textContent).toContain("Reasoning context");
    expect(container.textContent).toContain("Review Queue");
    expect(container.textContent).toContain("3 open");
    expect(container.textContent).toContain("Suggested");
    expect(container.textContent).toContain("Overdue");
    expect(container.textContent).toContain("Schedule Ownership");
    expect(container.textContent).toContain("GitHub PR comment ingest");
    expect(container.textContent).toContain("Neura controlled");
    expect(container.textContent).toContain("Managed by Neura");
    expect(container.textContent).not.toContain("automation:auto-github-source");
    expect(container.textContent).toContain("Circleback incremental import");
    expect(container.textContent).toContain("Adoption candidate");
    expect(container.textContent).toContain("Not controllable yet");
    expect(container.textContent).toContain("Memory answers are currently unavailable.");
    expect(container.textContent).toContain("Ready to queue all refreshable sources");
    expect(container.textContent).toContain("Figma files");
    expect(container.textContent).toContain("Circleback");
    expect(container.textContent).toContain("No control available");
    expect(container.textContent).toContain("Knowledge Store");
    expect(container.textContent).toContain("Entity inventory");
    expect(container.textContent).toContain("Source inventory");
    expect(container.textContent).toContain("Artifacts");
    expect(container.textContent).toContain("People");
    expect(container.textContent).toContain("Other sources");
    expect(container.textContent).toContain("Relationships");
    expect(container.textContent).toContain("Facts");
    expect(container.textContent).toContain("Conversations");
    expect(container.textContent).toContain("Slack thread");
    expect(container.textContent).toContain("Slack thread metadata");
    expect(container.textContent).toContain("Chat conversation");
    expect(container.textContent).toContain("Chat metadata");
    expect(container.textContent).toContain("Reasoning");
    expect(container.textContent).toContain("Slack reasoning");
    expect(container.textContent).toContain("180 reasoning tokens");
    expect(container.textContent).toContain("1200");
    expect(container.textContent).toContain("Briefs");
    expect(container.textContent).toContain("Meeting brief");
    expect(container.textContent).toContain("Delivery metadata");
    expect(container.textContent).toContain("Daily to-do brief");
    expect(container.textContent).toContain("Run metadata");
    expect(container.textContent).not.toContain("Hermes");
    expect(container.textContent).not.toContain("Gbrain");
    expect(container.textContent).not.toContain("TOKEN");
    expect(container.textContent).not.toContain("OpenRouter");
    expect(container.textContent).not.toContain("trace");

    const textarea = container.querySelector("textarea");
    expect(textarea).not.toBeNull();
    await act(async () => {
      setTextareaValue(textarea!, "What did we decide?");
    });

    const askButton = Array.from(container.querySelectorAll("button")).find(
      (button) => button.textContent?.includes("Ask"),
    );
    expect(askButton).not.toBeNull();
    expect(askButton!.hasAttribute("disabled")).toBe(true);
    expect(queryKnowledgeMemoryMock).not.toHaveBeenCalled();
  });

  it("renders Neura data-control status in the data map", async () => {
    await act(async () => {
      root.render(<IntelligencePage />);
    });

    const dataMapPanel = container.querySelector('[data-testid="data-map-panel"]');
    expect(dataMapPanel?.textContent).toContain("Control Status");
    expect(dataControlText(container, "source_refresh")).toContain("Source refresh");
    expect(dataControlText(container, "source_refresh")).toContain("Ready");
    expect(dataControlText(container, "memory_answers")).toContain("Memory answers");
    expect(dataControlText(container, "memory_answers")).toContain("Disabled");
    expect(dataControlText(container, "memory_access")).toContain("Memory access");
    expect(dataControlText(container, "memory_access")).toContain("Disabled");
    expect(dataControlText(container, "automation_control")).toContain(
      "Automation control",
    );
    expect(dataControlText(container, "automation_control")).toContain("Ready");
    expect(dataControlText(container, "schedule_map")).toContain("Schedule map");
    expect(dataControlText(container, "schedule_map")).toContain("Available");
    expect(dataMapPanel?.textContent).not.toContain("Hermes");
    expect(dataMapPanel?.textContent).not.toContain("Gbrain");
  });

  it("gates data-map source and automation controls through the automation runtime", async () => {
    mockStatusResponse({
      ...statusResponse,
      flags: {
        ...statusResponse.flags,
        automations: false,
        automation_control: true,
        memory_query: true,
        schedule_reconciliation: false,
        source_refresh: true,
      },
      capabilities: [...statusResponse.capabilities, memoryAnswersCapability],
    });

    await act(async () => {
      root.render(<IntelligencePage />);
    });

    expect(dataControlText(container, "source_refresh")).toContain("Disabled");
    expect(dataControlText(container, "automation_control")).toContain("Disabled");
    expect(dataControlText(container, "memory_answers")).toContain("Ready");
    expect(dataControlText(container, "schedule_map")).toContain("Disabled");
    expect(container.textContent).not.toContain("Hermes");
    expect(container.textContent).not.toContain("Gbrain");
  });

  it("does not mark memory access available when access metadata fails", async () => {
    mockStatusResponse(
      {
        ...statusResponse,
        flags: { ...statusResponse.flags, memory_credentials: true },
      },
      undefined,
      new KnowledgeApiError(403, "Hermes TOKEN /home/abhirup/private"),
    );

    await act(async () => {
      root.render(<IntelligencePage />);
    });

    expect(dataControlText(container, "memory_access")).toContain("Memory access");
    expect(dataControlText(container, "memory_access")).toContain("Disabled");
    expect(dataControlText(container, "memory_access")).toContain(
      "Access status unavailable",
    );
    expect(container.textContent).toContain("Admin access required");
    expect(container.textContent).not.toContain("Hermes");
    expect(container.textContent).not.toContain("TOKEN");
    expect(container.textContent).not.toContain("/home/abhirup");
  });

  it("keeps memory ask disabled when the provider is not configured", async () => {
    mockStatusResponse({
      ...statusResponse,
      flags: { ...statusResponse.flags, memory_query: true },
      capabilities: [
        ...statusResponse.capabilities,
        {
          ...memoryAnswersCapability,
          status: "not_configured",
          detail: "Memory credentials could not be used.",
        },
      ],
    });

    await act(async () => {
      root.render(<IntelligencePage />);
    });

    expect(container.textContent).toContain("Memory credentials could not be used.");
    expect(container.textContent).not.toContain("Memory answers are not configured.");
    const textarea = container.querySelector("textarea");
    expect(textarea).not.toBeNull();
    await act(async () => {
      setTextareaValue(textarea!, "What did we decide?");
    });
    const askButton = buttonByText(container, "Ask");
    expect(askButton).not.toBeNull();
    expect(askButton!.hasAttribute("disabled")).toBe(true);
    askButton!.click();
    expect(queryKnowledgeMemoryMock).not.toHaveBeenCalled();
  });

  it("does not render unsafe memory readiness detail from status", async () => {
    mockStatusResponse({
      ...statusResponse,
      flags: { ...statusResponse.flags, memory_query: true },
      capabilities: [
        ...statusResponse.capabilities,
        {
          ...memoryAnswersCapability,
          status: "not_configured",
          detail: "Hermes TOKEN /home/abhirup/private should not render",
        },
      ],
    });

    await act(async () => {
      root.render(<IntelligencePage />);
    });

    expect(container.textContent).toContain("Memory answers are not configured.");
    expect(container.textContent).not.toContain("Hermes");
    expect(container.textContent).not.toContain("Gbrain");
    expect(container.textContent).not.toContain("TOKEN");
    expect(container.textContent).not.toContain("/home/abhirup");
    const askButton = buttonByText(container, "Ask");
    expect(askButton).not.toBeNull();
    expect(askButton!.hasAttribute("disabled")).toBe(true);
    expect(queryKnowledgeMemoryMock).not.toHaveBeenCalled();
  });

  it("submits memory questions only when memory answers are ready", async () => {
    mockStatusResponse({
      ...statusResponse,
      flags: { ...statusResponse.flags, memory_query: true },
      capabilities: [...statusResponse.capabilities, memoryAnswersCapability],
    });
    queryKnowledgeMemoryMock.mockResolvedValue({
      status: "ready",
      answer: "Review the source ownership decision.",
      scope: "user",
      citations: [],
      confidence: null,
      latency_ms: null,
    });

    await act(async () => {
      root.render(<IntelligencePage />);
    });

    expect(container.textContent).toContain("Answers use your Neura identity.");
    const textarea = container.querySelector("textarea");
    expect(textarea).not.toBeNull();
    await act(async () => {
      setTextareaValue(textarea!, "What did we decide?");
    });

    const askButton = buttonByText(container, "Ask");
    expect(askButton).not.toBeNull();
    expect(askButton!.hasAttribute("disabled")).toBe(false);
    await act(async () => {
      askButton!.click();
      await Promise.resolve();
    });

    expect(queryKnowledgeMemoryMock).toHaveBeenCalledWith({
      question: "What did we decide?",
      scope: "user",
      limit: 5,
    });
    expect(container.textContent).toContain("Review the source ownership decision.");
  });

  it("hides memory access controls by default", async () => {
    await act(async () => {
      root.render(<IntelligencePage />);
    });

    expect(container.textContent).not.toContain("Memory Access");
    expect(container.textContent).not.toContain("...cdef");
    expect(revokeKnowledgeMemoryCredentialsMock).not.toHaveBeenCalled();
  });

  it("renders memory access metadata and revokes stored access", async () => {
    mockStatusResponse({
      ...statusResponse,
      flags: { ...statusResponse.flags, memory_credentials: true },
    });
    revokeKnowledgeMemoryCredentialsMock.mockResolvedValue({
      configured: false,
      revoked: true,
      token_url_configured: true,
      scope_configured: true,
      client_id_suffix: "cdef",
      updated_at: "2026-06-15T10:35:00Z",
      revoked_at: "2026-06-15T10:45:00Z",
      policy_requirements: memoryCredentialPolicyRequirements.map((item) =>
        item.key === "credential_provisioning"
          ? { ...item, status: "needs_setup" }
          : item,
      ),
      policy_summary: {
        total: 4,
        ready: 2,
        needs_setup: 1,
        needs_review: 1,
        next_review: "credential_setup",
      },
    });

    await act(async () => {
      root.render(<IntelligencePage />);
    });

    expect(container.textContent).toContain("Memory Access");
    expect(container.textContent).toContain("Stored access configured");
    expect(container.textContent).toContain("Connection fields");
    expect(container.textContent).toContain("Complete");
    expect(container.textContent).toContain("Identifier suffix");
    expect(container.textContent).toContain("...cdef");
    expect(container.textContent).toContain("Ready: 3");
    expect(container.textContent).toContain("Needs review: 1");
    expect(container.textContent).toContain(
      "Next review: Approve memory persistence boundary",
    );
    expect(container.textContent).toContain("Policy readiness");
    expect(container.textContent).toContain("Credential provisioning");
    expect(container.textContent).toContain("Timeout posture");
    expect(container.textContent).toContain("Audit trail");
    expect(container.textContent).toContain("Data residency");
    expect(container.textContent).not.toContain("memory-client-abcdef");
    expect(container.textContent).not.toContain("secret-value");
    expect(container.textContent).not.toContain("token_url");
    expect(dataControlText(container, "memory_access")).toContain("Ready");
    expect(dataControlText(container, "memory_access")).toContain(
      "Stored access configured",
    );

    const revokeButton = buttonByText(container, "Revoke");
    expect(revokeButton).not.toBeNull();
    expect(revokeButton!.hasAttribute("disabled")).toBe(false);

    await act(async () => {
      revokeButton!.click();
      await Promise.resolve();
    });

    expect(revokeKnowledgeMemoryCredentialsMock).toHaveBeenCalledTimes(1);
    expect(container.textContent).toContain("Stored access revoked.");
    expect(container.textContent).toContain("Next review: Store approved access");
    expect(container.textContent).not.toContain("secret-value");
    expect(container.textContent).not.toContain("Hermes");
    expect(container.textContent).not.toContain("Gbrain");
  });

  it("derives memory policy summary when only readiness rows are present", async () => {
    const legacyMemoryStatus = {
      configured: true,
      revoked: false,
      token_url_configured: true,
      scope_configured: true,
      client_id_suffix: "cdef",
      updated_at: "2026-06-15T10:35:00Z",
      revoked_at: null,
      policy_requirements: memoryCredentialPolicyRequirements,
    };
    mockStatusResponse(
      {
        ...statusResponse,
        flags: { ...statusResponse.flags, memory_credentials: true },
      },
      legacyMemoryStatus,
    );

    await act(async () => {
      root.render(<IntelligencePage />);
    });

    expect(container.textContent).toContain("Memory Access");
    expect(container.textContent).toContain("Ready: 3");
    expect(container.textContent).toContain("Needs review: 1");
    expect(container.textContent).toContain(
      "Next review: Approve memory persistence boundary",
    );
    expect(container.textContent).not.toContain("Hermes");
    expect(container.textContent).not.toContain("Gbrain");
  });

  it("renders memory access metadata when policy readiness is omitted", async () => {
    mockStatusResponse(
      {
        ...statusResponse,
        flags: { ...statusResponse.flags, memory_credentials: true },
      },
      {
        configured: true,
        revoked: false,
        token_url_configured: true,
        scope_configured: true,
        client_id_suffix: "cdef",
        updated_at: "2026-06-15T10:35:00Z",
        revoked_at: null,
      },
    );

    await act(async () => {
      root.render(<IntelligencePage />);
    });

    expect(container.textContent).toContain("Memory Access");
    expect(container.textContent).toContain("Stored access configured");
    expect(container.textContent).not.toContain("Policy readiness");
    expect(container.textContent).not.toContain("secret-value");
  });

  it("hides unsafe memory access identifier suffix values", async () => {
    mockStatusResponse(
      {
        ...statusResponse,
        flags: { ...statusResponse.flags, memory_credentials: true },
      },
      {
        ...memoryCredentialStatusResponse,
        client_id_suffix: "memory-client-abcdef",
      },
    );

    await act(async () => {
      root.render(<IntelligencePage />);
    });

    const panel = container.querySelector('[data-testid="memory-access-panel"]');
    expect(panel?.textContent).toContain("Hidden");
    expect(panel?.textContent).not.toContain("memory-client-abcdef");
  });

  it("queues source refreshes through the Neura web control surface", async () => {
    refreshKnowledgeSourceMock.mockResolvedValue({
      status: "queued",
      source_key: "slack",
      enqueued: true,
    });

    await act(async () => {
      root.render(<IntelligencePage />);
    });

    expect(container.textContent).toContain("Ready to queue");
    const refreshButton = buttonByText(container, "Refresh");
    expect(refreshButton).not.toBeNull();

    await act(async () => {
      refreshButton!.click();
      await Promise.resolve();
    });

    expect(refreshKnowledgeSourceMock).toHaveBeenCalledWith("slack");
    expect(container.textContent).toContain("Refresh queued");
    expect(container.textContent).not.toContain("run-slack-refresh");
    expect(container.textContent).not.toContain("auto-slack-refresh");
    expect(container.textContent).not.toContain("Hermes");
    expect(container.textContent).not.toContain("Gbrain");
  });

  it("queues all source refreshes through the Neura web control surface", async () => {
    refreshAllKnowledgeSourcesMock.mockResolvedValue({
      results: [
        {
          status: "queued",
          source_key: "slack",
          enqueued: true,
        },
        {
          status: "not_found",
          source_key: "github",
          enqueued: null,
        },
      ],
    });

    await act(async () => {
      root.render(<IntelligencePage />);
    });

    const refreshAllButton = buttonByText(container, "Refresh all");
    expect(refreshAllButton).not.toBeNull();

    await act(async () => {
      refreshAllButton!.click();
      await Promise.resolve();
    });

    expect(refreshAllKnowledgeSourcesMock).toHaveBeenCalledTimes(1);
    expect(container.textContent).toContain("Source refresh: 1 queued, 1 need attention");
    expect(container.textContent).toContain("Refresh queued");
    expect(container.textContent).not.toContain("run-slack-refresh");
    expect(container.textContent).not.toContain("auto-slack-refresh");
    expect(container.textContent).not.toContain("Hermes");
    expect(container.textContent).not.toContain("Gbrain");
  });

  it("keeps source refresh controls disabled when the control flag is off", async () => {
    useSWRMock.mockImplementation((key: unknown) => {
      if (key === null) {
        return { data: undefined, isLoading: false } as ReturnType<typeof useSWR>;
      }
      if (key === "knowledge-status") {
        return {
          data: {
            ...statusResponse,
            flags: { ...statusResponse.flags, source_refresh: false },
          },
          isLoading: false,
        } as ReturnType<typeof useSWR>;
      }
      if (key === "knowledge-sources") {
        return { data: sourcesResponse, isLoading: false } as ReturnType<typeof useSWR>;
      }
      if (key === "knowledge-store") {
        return { data: storeResponse, isLoading: false } as ReturnType<typeof useSWR>;
      }
      if (key === "knowledge-schedules") {
        return { data: schedulesResponse, isLoading: false } as ReturnType<typeof useSWR>;
      }
      if (key === "knowledge-conversations") {
        return { data: conversationsResponse, isLoading: false } as ReturnType<typeof useSWR>;
      }
      if (key === "knowledge-reasoning") {
        return { data: reasoningResponse, isLoading: false } as ReturnType<typeof useSWR>;
      }
      if (key === "knowledge-briefs") {
        return { data: briefsResponse, isLoading: false } as ReturnType<typeof useSWR>;
      }
      if (key === "knowledge-review") {
        return { data: reviewResponse, isLoading: false } as ReturnType<typeof useSWR>;
      }
      return { data: activityResponse, isLoading: false } as ReturnType<typeof useSWR>;
    });

    await act(async () => {
      root.render(<IntelligencePage />);
    });

    const refreshButton = buttonByText(container, "Refresh");
    expect(refreshButton).not.toBeNull();
    expect(refreshButton!.hasAttribute("disabled")).toBe(true);
    const refreshAllButton = buttonByText(container, "Refresh all");
    expect(refreshAllButton).not.toBeNull();
    expect(refreshAllButton!.hasAttribute("disabled")).toBe(true);
    expect(container.textContent).toContain("Controls off");
    refreshButton!.click();
    expect(refreshKnowledgeSourceMock).not.toHaveBeenCalled();
    refreshAllButton!.click();
    expect(refreshAllKnowledgeSourcesMock).not.toHaveBeenCalled();
  });

  it("shows sanitized source refresh errors", async () => {
    refreshKnowledgeSourceMock.mockRejectedValue(
      new KnowledgeApiError(503, "Hermes TOKEN /home/abhirup/private"),
    );

    await act(async () => {
      root.render(<IntelligencePage />);
    });

    const refreshButton = buttonByText(container, "Refresh");
    expect(refreshButton).not.toBeNull();

    await act(async () => {
      refreshButton!.click();
      await Promise.resolve();
    });

    expect(container.textContent).toContain("Controls unavailable");
    expect(container.textContent).not.toContain("Hermes");
    expect(container.textContent).not.toContain("TOKEN");
    expect(container.textContent).not.toContain("/home/abhirup");
  });

  it("renders observed source rows with source-specific refresh controls", async () => {
    await act(async () => {
      root.render(<IntelligencePage />);
    });

    expect(container.textContent).toContain("Figma files");
    expect(container.textContent).toContain("Circleback");
    expect(container.textContent).toContain("1 total");
    const refreshButtons = Array.from(container.querySelectorAll("button")).filter(
      (button) => button.textContent?.trim() === "Refresh",
    );
    expect(refreshButtons).toHaveLength(3);
    expect(refreshButtons[0].hasAttribute("disabled")).toBe(false);
    expect(refreshButtons[1].hasAttribute("disabled")).toBe(true);
    expect(refreshButtons[2].hasAttribute("disabled")).toBe(false);
    refreshButtons[1].click();
    expect(refreshKnowledgeSourceMock).not.toHaveBeenCalled();
    refreshKnowledgeSourceMock.mockResolvedValue({
      status: "queued",
      source_key: "circleback",
      enqueued: true,
    });
    await act(async () => {
      refreshButtons[2].click();
    });
    expect(refreshKnowledgeSourceMock).toHaveBeenCalledWith("circleback");
  });

  it("shows sanitized all-source refresh errors", async () => {
    refreshAllKnowledgeSourcesMock.mockRejectedValue(
      new KnowledgeApiError(503, "Hermes TOKEN /home/abhirup/private"),
    );

    await act(async () => {
      root.render(<IntelligencePage />);
    });

    const refreshAllButton = buttonByText(container, "Refresh all");
    expect(refreshAllButton).not.toBeNull();

    await act(async () => {
      refreshAllButton!.click();
      await Promise.resolve();
    });

    expect(container.textContent).toContain("Controls unavailable");
    expect(container.textContent).not.toContain("Hermes");
    expect(container.textContent).not.toContain("TOKEN");
    expect(container.textContent).not.toContain("/home/abhirup");
  });

  it("queues schedule automation runs through the Neura web control surface", async () => {
    controlKnowledgeScheduleMock.mockResolvedValue({
      status: "queued",
      action: "run",
      control_key: "github-pr-comment-ingest",
      enqueued: true,
    });

    await act(async () => {
      root.render(<IntelligencePage />);
    });

    expect(container.textContent).toContain("Ready to run");
    expect(container.textContent).toContain("Managed by Neura");
    expect(container.textContent).toContain("Adoption: 1");
    expect(container.textContent).toContain("Next review: Decide schedule adoption");
    expect(container.textContent).not.toContain("automation:auto-github-source");
    const runButton = Array.from(container.querySelectorAll("button")).find(
      (button) => button.textContent?.includes("Run"),
    );
    expect(runButton).not.toBeNull();

    await act(async () => {
      runButton!.click();
      await Promise.resolve();
    });

    expect(controlKnowledgeScheduleMock).toHaveBeenCalledWith(
      "github-pr-comment-ingest",
      "run",
    );
    expect(container.textContent).toContain("Run queued");
    expect(container.textContent).not.toContain("auto-github-source");
    expect(container.textContent).not.toContain("run-auto-source");
    expect(container.textContent).not.toContain("Hermes");
    expect(container.textContent).not.toContain("Gbrain");
  });

  it("derives schedule review summary for older schedule responses", async () => {
    const legacySchedulesResponse = {
      enabled: schedulesResponse.enabled,
      generated_at: schedulesResponse.generated_at,
      status: schedulesResponse.status,
      unavailable: schedulesResponse.unavailable,
      items: schedulesResponse.items,
    };
    useSWRMock.mockImplementation((key: unknown) => {
      if (key === null) {
        return { data: undefined, isLoading: false } as ReturnType<typeof useSWR>;
      }
      if (key === "knowledge-status") {
        return { data: statusResponse, isLoading: false } as ReturnType<typeof useSWR>;
      }
      if (key === "knowledge-sources") {
        return { data: sourcesResponse, isLoading: false } as ReturnType<typeof useSWR>;
      }
      if (key === "knowledge-store") {
        return { data: storeResponse, isLoading: false } as ReturnType<typeof useSWR>;
      }
      if (key === "knowledge-schedules") {
        return {
          data: legacySchedulesResponse,
          isLoading: false,
        } as ReturnType<typeof useSWR>;
      }
      if (key === "knowledge-conversations") {
        return { data: conversationsResponse, isLoading: false } as ReturnType<typeof useSWR>;
      }
      if (key === "knowledge-reasoning") {
        return { data: reasoningResponse, isLoading: false } as ReturnType<typeof useSWR>;
      }
      if (key === "knowledge-briefs") {
        return { data: briefsResponse, isLoading: false } as ReturnType<typeof useSWR>;
      }
      if (key === "knowledge-review") {
        return { data: reviewResponse, isLoading: false } as ReturnType<typeof useSWR>;
      }
      return { data: activityResponse, isLoading: false } as ReturnType<typeof useSWR>;
    });

    await act(async () => {
      root.render(<IntelligencePage />);
    });

    expect(container.textContent).toContain("Controlled: 1");
    expect(container.textContent).toContain("Adoption: 1");
    expect(container.textContent).toContain("Next review: Decide schedule adoption");
    expect(container.textContent).not.toContain("Hermes");
    expect(container.textContent).not.toContain("Gbrain");
  });

  it("keeps schedule automation controls disabled when the control flag is off", async () => {
    useSWRMock.mockImplementation((key: unknown) => {
      if (key === null) {
        return { data: undefined, isLoading: false } as ReturnType<typeof useSWR>;
      }
      if (key === "knowledge-status") {
        return {
          data: {
            ...statusResponse,
            flags: { ...statusResponse.flags, automation_control: false },
          },
          isLoading: false,
        } as ReturnType<typeof useSWR>;
      }
      if (key === "knowledge-sources") {
        return { data: sourcesResponse, isLoading: false } as ReturnType<typeof useSWR>;
      }
      if (key === "knowledge-store") {
        return { data: storeResponse, isLoading: false } as ReturnType<typeof useSWR>;
      }
      if (key === "knowledge-schedules") {
        return { data: schedulesResponse, isLoading: false } as ReturnType<typeof useSWR>;
      }
      if (key === "knowledge-conversations") {
        return { data: conversationsResponse, isLoading: false } as ReturnType<typeof useSWR>;
      }
      if (key === "knowledge-reasoning") {
        return { data: reasoningResponse, isLoading: false } as ReturnType<typeof useSWR>;
      }
      if (key === "knowledge-briefs") {
        return { data: briefsResponse, isLoading: false } as ReturnType<typeof useSWR>;
      }
      if (key === "knowledge-review") {
        return { data: reviewResponse, isLoading: false } as ReturnType<typeof useSWR>;
      }
      return { data: activityResponse, isLoading: false } as ReturnType<typeof useSWR>;
    });

    await act(async () => {
      root.render(<IntelligencePage />);
    });

    const runButton = Array.from(container.querySelectorAll("button")).find(
      (button) => button.textContent?.includes("Run"),
    );
    expect(runButton).not.toBeNull();
    expect(runButton!.hasAttribute("disabled")).toBe(true);
    expect(container.textContent).toContain("Controls off");
    runButton!.click();
    expect(controlKnowledgeScheduleMock).not.toHaveBeenCalled();
  });

  it("shows sanitized schedule automation control errors", async () => {
    controlKnowledgeScheduleMock.mockRejectedValue(
      new KnowledgeApiError(503, "Hermes TOKEN /home/abhirup/private"),
    );

    await act(async () => {
      root.render(<IntelligencePage />);
    });

    const runButton = Array.from(container.querySelectorAll("button")).find(
      (button) => button.textContent?.includes("Run"),
    );
    expect(runButton).not.toBeNull();

    await act(async () => {
      runButton!.click();
      await Promise.resolve();
    });

    expect(container.textContent).toContain("Controls unavailable");
    expect(container.textContent).not.toContain("Hermes");
    expect(container.textContent).not.toContain("TOKEN");
    expect(container.textContent).not.toContain("/home/abhirup");
  });

  it("keeps schedule ownership quiet when the endpoint flag is off", async () => {
    useSWRMock.mockImplementation((key: unknown) => {
      if (key === null) {
        return { data: undefined, isLoading: false } as ReturnType<typeof useSWR>;
      }
      if (key === "knowledge-status") {
        return {
          data: {
            ...statusResponse,
            flags: { ...statusResponse.flags, schedule_reconciliation: false },
          },
          isLoading: false,
        } as ReturnType<typeof useSWR>;
      }
      if (key === "knowledge-sources") {
        return { data: sourcesResponse, isLoading: false } as ReturnType<typeof useSWR>;
      }
      if (key === "knowledge-store") {
        return { data: storeResponse, isLoading: false } as ReturnType<typeof useSWR>;
      }
      if (key === "knowledge-activity") {
        return { data: activityResponse, isLoading: false } as ReturnType<typeof useSWR>;
      }
      if (key === "knowledge-conversations") {
        return { data: conversationsResponse, isLoading: false } as ReturnType<typeof useSWR>;
      }
      if (key === "knowledge-reasoning") {
        return { data: reasoningResponse, isLoading: false } as ReturnType<typeof useSWR>;
      }
      if (key === "knowledge-briefs") {
        return { data: briefsResponse, isLoading: false } as ReturnType<typeof useSWR>;
      }
      if (key === "knowledge-review") {
        return { data: reviewResponse, isLoading: false } as ReturnType<typeof useSWR>;
      }
      return { data: undefined, isLoading: false } as ReturnType<typeof useSWR>;
    });

    await act(async () => {
      root.render(<IntelligencePage />);
    });

    expect(container.textContent).toContain("Schedule ownership is currently unavailable.");
    const schedulePanel = container.querySelector(
      '[data-testid="schedule-ownership-panel"]',
    );
    expect(schedulePanel?.textContent).not.toContain("GitHub PR comment ingest");
    expect(useSWRMock).toHaveBeenCalledWith(null, expect.any(Function));
  });

  it("does not show an empty data map while status metadata is loading", async () => {
    useSWRMock.mockImplementation((key: unknown) => {
      if (key === null) {
        return { data: undefined, isLoading: false } as ReturnType<typeof useSWR>;
      }
      if (key === "knowledge-status") {
        return { data: undefined, isLoading: true } as ReturnType<typeof useSWR>;
      }
      if (key === "knowledge-sources") {
        return { data: sourcesResponse, isLoading: false } as ReturnType<typeof useSWR>;
      }
      if (key === "knowledge-store") {
        return { data: storeResponse, isLoading: false } as ReturnType<typeof useSWR>;
      }
      if (key === "knowledge-conversations") {
        return { data: conversationsResponse, isLoading: false } as ReturnType<typeof useSWR>;
      }
      if (key === "knowledge-reasoning") {
        return { data: reasoningResponse, isLoading: false } as ReturnType<typeof useSWR>;
      }
      if (key === "knowledge-briefs") {
        return { data: briefsResponse, isLoading: false } as ReturnType<typeof useSWR>;
      }
      if (key === "knowledge-review") {
        return { data: reviewResponse, isLoading: false } as ReturnType<typeof useSWR>;
      }
      return { data: activityResponse, isLoading: false } as ReturnType<typeof useSWR>;
    });

    await act(async () => {
      root.render(<IntelligencePage />);
    });

    expect(container.textContent).toContain("Data Map");
    expect(container.textContent).not.toContain("No data-map metadata is visible.");
  });

  it("shows the status error state instead of an empty data map", async () => {
    useSWRMock.mockImplementation((key: unknown) => {
      if (key === null) {
        return { data: undefined, isLoading: false } as ReturnType<typeof useSWR>;
      }
      if (key === "knowledge-status") {
        return {
          data: undefined,
          isLoading: false,
          error: new Error("Status metadata unavailable"),
        } as ReturnType<typeof useSWR>;
      }
      if (key === "knowledge-sources") {
        return { data: sourcesResponse, isLoading: false } as ReturnType<typeof useSWR>;
      }
      if (key === "knowledge-store") {
        return { data: storeResponse, isLoading: false } as ReturnType<typeof useSWR>;
      }
      if (key === "knowledge-conversations") {
        return { data: conversationsResponse, isLoading: false } as ReturnType<typeof useSWR>;
      }
      if (key === "knowledge-reasoning") {
        return { data: reasoningResponse, isLoading: false } as ReturnType<typeof useSWR>;
      }
      if (key === "knowledge-briefs") {
        return { data: briefsResponse, isLoading: false } as ReturnType<typeof useSWR>;
      }
      if (key === "knowledge-review") {
        return { data: reviewResponse, isLoading: false } as ReturnType<typeof useSWR>;
      }
      return { data: activityResponse, isLoading: false } as ReturnType<typeof useSWR>;
    });

    await act(async () => {
      root.render(<IntelligencePage />);
    });

    expect(container.textContent).toContain("Data Map");
    expect(container.textContent).toContain("Status metadata unavailable");
    expect(container.textContent).not.toContain("No data-map metadata is visible.");
  });
});

function buttonByText(container: HTMLElement, label: string): HTMLButtonElement | null {
  return (
    Array.from(container.querySelectorAll("button")).find(
      (button) => button.textContent?.trim() === label,
    ) ?? null
  );
}

function dataControlText(container: HTMLElement, key: string): string {
  return (
    container.querySelector(`[data-testid="data-control-${key}"]`)?.textContent ?? ""
  );
}

function setTextareaValue(textarea: HTMLTextAreaElement, value: string) {
  const setter = Object.getOwnPropertyDescriptor(
    HTMLTextAreaElement.prototype,
    "value",
  )?.set;
  setter?.call(textarea, value);
  textarea.dispatchEvent(new Event("input", { bubbles: true }));
}

function mockStatusResponse(
  status: typeof statusResponse,
  memoryCredentials: MemoryCredentialStatusResponse | undefined = memoryCredentialStatusResponse,
  memoryCredentialsError: unknown = undefined,
) {
  useSWRMock.mockImplementation((key: unknown) => {
    if (key === null) {
      return { data: undefined, isLoading: false } as ReturnType<typeof useSWR>;
    }
    if (key === "knowledge-status") {
      return { data: status, isLoading: false } as ReturnType<typeof useSWR>;
    }
    if (key === "knowledge-sources") {
      return { data: sourcesResponse, isLoading: false } as ReturnType<typeof useSWR>;
    }
    if (key === "knowledge-store") {
      return { data: storeResponse, isLoading: false } as ReturnType<typeof useSWR>;
    }
    if (key === "knowledge-schedules") {
      return { data: schedulesResponse, isLoading: false } as ReturnType<typeof useSWR>;
    }
    if (key === "knowledge-conversations") {
      return { data: conversationsResponse, isLoading: false } as ReturnType<typeof useSWR>;
    }
    if (key === "knowledge-reasoning") {
      return { data: reasoningResponse, isLoading: false } as ReturnType<typeof useSWR>;
    }
    if (key === "knowledge-briefs") {
      return { data: briefsResponse, isLoading: false } as ReturnType<typeof useSWR>;
    }
    if (key === "knowledge-review") {
      return { data: reviewResponse, isLoading: false } as ReturnType<typeof useSWR>;
    }
    if (key === "knowledge-memory-credentials") {
      return {
        data: memoryCredentialsError ? undefined : memoryCredentials,
        error: memoryCredentialsError,
        isLoading: false,
      } as ReturnType<typeof useSWR>;
    }
    return { data: activityResponse, isLoading: false } as ReturnType<typeof useSWR>;
  });
}

describe("unavailableMetadataMessage", () => {
  it("maps internal unavailable keys to safe labels and hides unknown keys", () => {
    expect(unavailableMetadataMessage(["source_events", "raw_table"])).toBe(
      "Unavailable metadata: Source activity, 1 additional metadata area.",
    );
    expect(unavailableMetadataMessage(["control_events"])).toBe(
      "Unavailable metadata: Control activity.",
    );
  });
});
