import React, { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { IssueList } from "../issue-list";
import { listLinearIssues } from "@/lib/api";
import type { LinearIssue, LinearIssueListResponse } from "@/lib/types";

vi.mock("@/lib/api", () => ({
  listLinearIssues: vi.fn(),
}));

vi.mock("../create-issue-dialog", () => ({
  CreateIssueDialog: () => <button type="button">Create issue</button>,
}));

vi.mock("../issue-detail-panel", () => ({
  IssueDetailPanel: () => <aside>Issue detail</aside>,
}));

vi.mock("../issue-priority-icon", () => ({
  IssuePriorityIcon: ({ priority }: { priority: number }) => (
    <span data-testid="priority-icon">{priority}</span>
  ),
}));

function setReactValue(el: HTMLInputElement, value: string): void {
  const setter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")!.set!;
  setter.call(el, value);
  el.dispatchEvent(new Event("input", { bubbles: true }));
}

function makeIssue(
  id: string,
  overrides: Partial<LinearIssue> = {},
): LinearIssue {
  return {
    id,
    identifier: id.toUpperCase(),
    title: `Issue ${id}`,
    description: null,
    state_id: "state-1",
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

function makePage(
  items: LinearIssue[],
  nextCursor: string | null = null,
): LinearIssueListResponse {
  return {
    items,
    total: nextCursor ? 3 : items.length,
    limit: 50,
    page: null,
    cursor: null,
    next_cursor: nextCursor,
  };
}

async function flushAsyncWork(): Promise<void> {
  await act(async () => {
    await Promise.resolve();
    await Promise.resolve();
    await Promise.resolve();
  });
}

const listLinearIssuesMock = vi.mocked(listLinearIssues);

describe("IssueList", () => {
  let container: HTMLDivElement;
  let root: Root;

  beforeEach(() => {
    vi.useFakeTimers();
    listLinearIssuesMock.mockResolvedValue(makePage([]));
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

  it("requests summary issues, debounces search into backend q, and appends cursor pages", async () => {
    listLinearIssuesMock
      .mockResolvedValueOnce(
        makePage(
          [
            makeIssue("issue-1", {
              identifier: "NEURA-1",
              title: "Trim full Linear issue payloads",
              state_name: "Todo",
              assignee_name: "Avery",
            }),
          ],
          "cursor-2",
        ),
      )
      .mockResolvedValueOnce(
        makePage([
          makeIssue("issue-search", {
            identifier: "NEURA-2",
            title: "Search from backend",
            state_name: "In Progress",
            assignee_name: "Blake",
          }),
        ], "cursor-search-2"),
      )
      .mockResolvedValueOnce(
        makePage([
          makeIssue("issue-3", {
            identifier: "NEURA-3",
            title: "Second cursor page",
            state_name: "Done",
            assignee_name: "Casey",
          }),
        ]),
      );

    await act(async () => {
      root.render(<IssueList projectId="proj-1" />);
    });
    await flushAsyncWork();

    expect(listLinearIssuesMock).toHaveBeenLastCalledWith("proj-1", {
      limit: 50,
      cursor: null,
      q: undefined,
      view: "summary",
    });
    expect(container.textContent).toContain("Trim full Linear issue payloads");
    expect(container.textContent).toContain("Avery");
    expect(container.textContent).toContain("Showing 1 of 3");

    listLinearIssuesMock.mockClear();
    const input = container.querySelector<HTMLInputElement>("#linear-issue-search");
    expect(input).not.toBeNull();

    await act(async () => {
      setReactValue(input!, "  backend filters  ");
    });
    await act(async () => {
      vi.advanceTimersByTime(250);
    });
    await flushAsyncWork();

    expect(listLinearIssuesMock).toHaveBeenLastCalledWith("proj-1", {
      limit: 50,
      cursor: null,
      q: "backend filters",
      view: "summary",
    });
    expect(container.textContent).toContain("Search from backend");
    expect(container.textContent).toContain("Blake");

    listLinearIssuesMock.mockClear();
    const loadMoreButton = [...container.querySelectorAll("button")].find(
      (button) => button.textContent === "Load more",
    );
    expect(loadMoreButton).toBeTruthy();

    await act(async () => {
      loadMoreButton?.dispatchEvent(new MouseEvent("click", { bubbles: true }));
    });
    await flushAsyncWork();

    expect(listLinearIssuesMock).toHaveBeenLastCalledWith("proj-1", {
      limit: 50,
      cursor: "cursor-search-2",
      q: "backend filters",
      view: "summary",
    });
    expect(container.textContent).toContain("Search from backend");
    expect(container.textContent).toContain("Second cursor page");
    expect(container.textContent).toContain("Casey");
  });
});
