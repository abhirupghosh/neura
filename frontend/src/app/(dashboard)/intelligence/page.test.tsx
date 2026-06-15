import React, { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import useSWR from "swr";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import IntelligencePage, { unavailableMetadataMessage } from "./page";
import { queryKnowledgeMemory } from "@/lib/knowledge";

const knowledgeMocks = vi.hoisted(() => ({
  queryKnowledgeMemory: vi.fn(),
  readKnowledgeActivity: vi.fn(),
  readKnowledgeSchedules: vi.fn(),
  readKnowledgeSources: vi.fn(),
  readKnowledgeStatus: vi.fn(),
}));

vi.mock("@/lib/knowledge", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/lib/knowledge")>();
  return {
    ...actual,
    queryKnowledgeMemory: knowledgeMocks.queryKnowledgeMemory,
    readKnowledgeActivity: knowledgeMocks.readKnowledgeActivity,
    readKnowledgeSchedules: knowledgeMocks.readKnowledgeSchedules,
    readKnowledgeSources: knowledgeMocks.readKnowledgeSources,
    readKnowledgeStatus: knowledgeMocks.readKnowledgeStatus,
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
    memory_query: false,
    schedule_reconciliation: true,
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
  data_surfaces: [],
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
  ],
};

const activityResponse = {
  generated_at: "2026-06-15T11:00:00Z",
  unavailable: ["automation_runs"],
  items: [],
};

const schedulesResponse = {
  enabled: true,
  generated_at: "2026-06-15T11:00:00Z",
  status: "ready",
  unavailable: ["automation_registry"],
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
      control_status: "controllable",
      neura_automation_ids: ["auto-github-source"],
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
      control_status: "visible_only",
      neura_automation_ids: [],
      detail: "Visible only.",
    },
  ],
};

const useSWRMock = vi.mocked(useSWR);
const queryKnowledgeMemoryMock = vi.mocked(queryKnowledgeMemory);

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
      if (key === "knowledge-schedules") {
        return { data: schedulesResponse, isLoading: false } as ReturnType<typeof useSWR>;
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
    expect(container.textContent).toContain(
      "Unavailable metadata: Automation registry.",
    );
    expect(container.textContent).not.toContain("source_events");
    expect(container.textContent).not.toContain("automation_runs");
    expect(container.textContent).not.toContain("automation_registry");
    expect(container.textContent).not.toContain("raw_internal_table");
    expect(container.textContent).toContain("Schedule Ownership");
    expect(container.textContent).toContain("GitHub PR comment ingest");
    expect(container.textContent).toContain("automation:auto-github-source");
    expect(container.textContent).toContain("Circleback incremental import");
    expect(container.textContent).toContain("Not controllable yet");
    expect(container.textContent).toContain("Memory answers are currently unavailable.");

    const textarea = container.querySelector("textarea");
    expect(textarea).not.toBeNull();
    await act(async () => {
      textarea!.value = "What did we decide?";
      textarea!.dispatchEvent(new Event("input", { bubbles: true }));
    });

    const askButton = Array.from(container.querySelectorAll("button")).find(
      (button) => button.textContent?.includes("Ask"),
    );
    expect(askButton).not.toBeNull();
    expect(askButton!.hasAttribute("disabled")).toBe(true);
    expect(queryKnowledgeMemoryMock).not.toHaveBeenCalled();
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
      if (key === "knowledge-activity") {
        return { data: activityResponse, isLoading: false } as ReturnType<typeof useSWR>;
      }
      return { data: undefined, isLoading: false } as ReturnType<typeof useSWR>;
    });

    await act(async () => {
      root.render(<IntelligencePage />);
    });

    expect(container.textContent).toContain("Schedule ownership is currently unavailable.");
    expect(container.textContent).not.toContain("GitHub PR comment ingest");
    expect(useSWRMock).toHaveBeenCalledWith(null, expect.any(Function));
  });
});

describe("unavailableMetadataMessage", () => {
  it("maps internal unavailable keys to safe labels and hides unknown keys", () => {
    expect(unavailableMetadataMessage(["source_events", "raw_table"])).toBe(
      "Unavailable metadata: Source activity, 1 additional metadata area.",
    );
  });
});
