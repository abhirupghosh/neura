import React, { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import useSWR from "swr";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import IntelligencePage, { unavailableMetadataMessage } from "./page";
import { queryKnowledgeMemory } from "@/lib/knowledge";

const knowledgeMocks = vi.hoisted(() => ({
  queryKnowledgeMemory: vi.fn(),
  readKnowledgeActivity: vi.fn(),
  readKnowledgeSources: vi.fn(),
  readKnowledgeStatus: vi.fn(),
}));

vi.mock("@/lib/knowledge", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/lib/knowledge")>();
  return {
    ...actual,
    queryKnowledgeMemory: knowledgeMocks.queryKnowledgeMemory,
    readKnowledgeActivity: knowledgeMocks.readKnowledgeActivity,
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

const useSWRMock = vi.mocked(useSWR);
const queryKnowledgeMemoryMock = vi.mocked(queryKnowledgeMemory);

describe("IntelligencePage", () => {
  let container: HTMLDivElement;
  let root: Root;

  beforeEach(() => {
    useSWRMock.mockImplementation((key: unknown) => {
      if (key === "knowledge-status") {
        return { data: statusResponse, isLoading: false } as ReturnType<typeof useSWR>;
      }
      if (key === "knowledge-sources") {
        return { data: sourcesResponse, isLoading: false } as ReturnType<typeof useSWR>;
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
    expect(container.textContent).not.toContain("source_events");
    expect(container.textContent).not.toContain("automation_runs");
    expect(container.textContent).not.toContain("raw_internal_table");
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
});

describe("unavailableMetadataMessage", () => {
  it("maps internal unavailable keys to safe labels and hides unknown keys", () => {
    expect(unavailableMetadataMessage(["source_events", "raw_table"])).toBe(
      "Unavailable metadata: Source activity, 1 additional metadata area.",
    );
  });
});
