import React, { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { KanbanBoard } from "../kanban-board";
import { getLinearBoard, syncLinearProject } from "@/lib/api";
import type {
  LinearBoardSummaryResponse,
  LinearIssueSummary,
  LinearWorkflowState,
} from "@/lib/types";

vi.mock("@/lib/api", () => ({
  getLinearBoard: vi.fn(),
  moveLinearIssue: vi.fn(),
  syncLinearProject: vi.fn(),
}));

vi.mock("@/lib/api/agent-orchestrator", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/lib/api/agent-orchestrator")>();
  return {
    ...actual,
    useProjectAgentBoard: vi.fn(() => ({ data: null })),
  };
});

vi.mock("@/hooks/use-is-mobile", () => ({
  useIsMobile: () => false,
}));

vi.mock("../create-issue-dialog", () => ({
  CreateIssueDialog: () => <button type="button">Create issue</button>,
}));

vi.mock("../issue-detail-panel", () => ({
  IssueDetailPanel: () => <aside>Issue detail</aside>,
}));

function makeState(
  id: string,
  name: string,
  overrides: Partial<LinearWorkflowState> = {},
): LinearWorkflowState {
  return {
    id,
    name,
    type: "started",
    position: 1,
    color: "#0ea5e9",
    ...overrides,
  };
}

function makeIssue(id: string, overrides: Partial<LinearIssueSummary> = {}): LinearIssueSummary {
  return {
    id,
    identifier: id.toUpperCase(),
    title: `Issue ${id}`,
    state_id: "todo",
    state_name: "Todo",
    state_type: "unstarted",
    assignee_id: "",
    assignee_name: "",
    priority: 0,
    project_id: "proj-1",
    team_id: "team-1",
    labels_json: "[]",
    url: "",
    sort_order: 0,
    created_at: null,
    updated_at: null,
    ...overrides,
  };
}

function makeBoard(syncing = false): LinearBoardSummaryResponse {
  return {
    syncing,
    columns: [
      {
        state: makeState("todo", "Todo", { type: "unstarted", position: 0 }),
        issues: [
          makeIssue("issue-1", {
            identifier: "NEURA-1",
            title: "Trim Linear board payloads",
          }),
        ],
        total: 3,
        limit: 50,
        next_cursor: "todo-next",
      },
      {
        state: makeState("done", "Done", { type: "completed", position: 1 }),
        issues: [],
        total: 0,
        limit: 50,
        next_cursor: null,
      },
    ],
  };
}

async function flushAsyncWork(): Promise<void> {
  await act(async () => {
    await Promise.resolve();
    await Promise.resolve();
    await Promise.resolve();
  });
}

const getLinearBoardMock = vi.mocked(
  getLinearBoard as (
    projectId: string,
    options: { view: "summary"; perColumnLimit: number },
  ) => Promise<LinearBoardSummaryResponse>,
);
const syncLinearProjectMock = vi.mocked(syncLinearProject);

describe("KanbanBoard", () => {
  let container: HTMLDivElement;
  let root: Root;

  beforeEach(() => {
    vi.useFakeTimers();
    getLinearBoardMock.mockResolvedValue(makeBoard(false));
    syncLinearProjectMock.mockResolvedValue({ status: "queued" });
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
    vi.useRealTimers();
  });

  it("requests summary board pages, renders summary totals, and polls summary mode while syncing", async () => {
    await act(async () => {
      root.render(<KanbanBoard projectId="proj-1" />);
    });
    await flushAsyncWork();

    expect(getLinearBoardMock).toHaveBeenLastCalledWith("proj-1", {
      view: "summary",
      perColumnLimit: 50,
    });
    expect(container.textContent).toContain("Trim Linear board payloads");
    expect(container.textContent).toContain("1/3");

    getLinearBoardMock.mockClear();
    getLinearBoardMock
      .mockResolvedValueOnce(makeBoard(true))
      .mockResolvedValueOnce(makeBoard(false));

    const syncButton = [...container.querySelectorAll("button")].find(
      (button) => button.textContent === "Sync",
    );
    expect(syncButton).toBeTruthy();

    await act(async () => {
      syncButton?.dispatchEvent(new MouseEvent("click", { bubbles: true }));
    });
    await flushAsyncWork();

    expect(syncLinearProjectMock).toHaveBeenCalledWith("proj-1");
    expect(getLinearBoardMock).toHaveBeenLastCalledWith("proj-1", {
      view: "summary",
      perColumnLimit: 50,
    });

    await act(async () => {
      vi.advanceTimersByTime(5000);
    });
    await flushAsyncWork();

    expect(getLinearBoardMock).toHaveBeenLastCalledWith("proj-1", {
      view: "summary",
      perColumnLimit: 50,
    });
    expect(getLinearBoardMock).toHaveBeenCalledTimes(2);
  });
});
