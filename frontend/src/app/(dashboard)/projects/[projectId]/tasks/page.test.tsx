import React, { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import ProjectTasksPage from "./page";
import { listProjectTasks } from "@/lib/api";
import useSWR from "swr";

vi.mock("next/navigation", () => ({
  useParams: () => ({ projectId: "proj-1" }),
}));

vi.mock("@/lib/api", () => ({
  listProjectTasks: vi.fn(),
}));

const columnPages = [
  {
    status: "pending",
    label: "Pending",
    color: "bg-yellow-500/10 text-yellow-500",
    page: {
      items: [
        {
          id: "task-1",
          title: "Draft ingestion summary",
          description: "Summarize telemetry rows without full payloads.",
          status: "pending",
          assignee: "Avery",
          updated_at: "2026-06-01T00:00:00Z",
        },
      ],
      total: 4,
      page: 1,
      per_page: 25,
    },
  },
  {
    status: "in_progress",
    label: "In Progress",
    color: "bg-blue-500/10 text-blue-500",
    page: {
      items: [
        {
          id: "task-2",
          title: "Wire cursor filters",
          description: null,
          status: "in_progress",
          assignee: "Blake",
          updated_at: null,
        },
      ],
      total: 1,
      page: 1,
      per_page: 25,
    },
  },
  {
    status: "completed",
    label: "Completed",
    color: "bg-green-500/10 text-green-500",
    page: {
      items: [],
      total: 0,
      page: 1,
      per_page: 25,
    },
  },
];

const fetchPromises: Promise<unknown>[] = [];

vi.mock("swr", () => ({
  default: vi.fn((_: unknown, fetcher: () => Promise<unknown>) => {
    fetchPromises.push(fetcher());
    return {
      data: columnPages,
      isLoading: false,
    };
  }),
}));

const listProjectTasksMock = vi.mocked(listProjectTasks);
const useSWRMock = vi.mocked(useSWR);

describe("ProjectTasksPage", () => {
  let container: HTMLDivElement;
  let root: Root;

  beforeEach(() => {
    fetchPromises.length = 0;
    listProjectTasksMock.mockResolvedValue({
      items: [],
      total: 0,
      page: 1,
      per_page: 25,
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

  it("requests status-scoped summary task columns and renders summary fields", async () => {
    await act(async () => {
      root.render(<ProjectTasksPage />);
    });
    await Promise.all(fetchPromises);

    expect(useSWRMock).toHaveBeenLastCalledWith(
      ["project-tasks", "proj-1", 25],
      expect.any(Function),
    );
    expect(listProjectTasksMock).toHaveBeenCalledTimes(3);
    expect(listProjectTasksMock).toHaveBeenNthCalledWith(1, "proj-1", {
      per_page: 25,
      status: "pending",
      view: "summary",
    });
    expect(listProjectTasksMock).toHaveBeenNthCalledWith(2, "proj-1", {
      per_page: 25,
      status: "in_progress",
      view: "summary",
    });
    expect(listProjectTasksMock).toHaveBeenNthCalledWith(3, "proj-1", {
      per_page: 25,
      status: "completed",
      view: "summary",
    });

    expect(container.textContent).toContain("Draft ingestion summary");
    expect(container.textContent).toContain("Avery");
    expect(container.textContent).toContain("Wire cursor filters");
    expect(container.textContent).toContain("Blake");
    expect(container.textContent).toContain("Showing 1 of 4");
    expect(container.textContent).toContain("No tasks");
  });
});
