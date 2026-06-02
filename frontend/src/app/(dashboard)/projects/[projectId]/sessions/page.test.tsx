import React, { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import ProjectSessionsPage from "./page";
import { listProjectSessions } from "@/lib/api";
import useSWR from "swr";

vi.mock("next/navigation", () => ({
  useParams: () => ({ projectId: "proj-1" }),
}));

vi.mock("@/lib/api", () => ({
  listProjectSessions: vi.fn(),
}));

function sessionResponse(pageStart: number) {
  return {
    items: [
      {
        session_id: `session-${pageStart}`,
        tool: "codex",
        name: `Session ${pageStart}`,
        status: "completed",
        branch: "main",
        created_at: 1_780_000_000,
      },
    ],
    total: 50,
    per_page: 25,
    page: pageStart === 1 ? 1 : 2,
    cursor: pageStart === 1 ? null : "25",
    next_cursor: pageStart === 1 ? "25" : null,
  };
}

vi.mock("swr", () => ({
  default: vi.fn((key: unknown, fetcher: () => unknown) => {
    fetcher();
    const cursor = Array.isArray(key) ? key[2] : "first";
    return {
      data: sessionResponse(cursor === "25" ? 26 : 1),
      isLoading: false,
    };
  }),
}));

const listProjectSessionsMock = vi.mocked(listProjectSessions);
const useSWRMock = vi.mocked(useSWR);

describe("ProjectSessionsPage", () => {
  let container: HTMLDivElement;
  let root: Root;

  beforeEach(() => {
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

  it("requests summary sessions first and cursor-paginates on next page", async () => {
    await act(async () => {
      root.render(<ProjectSessionsPage />);
    });

    expect(useSWRMock).toHaveBeenLastCalledWith(
      ["project-sessions", "proj-1", "first", 25],
      expect.any(Function),
    );
    expect(listProjectSessionsMock).toHaveBeenLastCalledWith("proj-1", {
      per_page: 25,
      cursor: undefined,
      view: "summary",
    });
    expect(container.textContent).toContain("Session 1");
    expect(container.textContent).toContain("1 / 2");

    const nextButton = [...container.querySelectorAll("button")].find(
      (button) => button.textContent === "Next",
    );
    expect(nextButton).toBeTruthy();

    await act(async () => {
      nextButton?.dispatchEvent(new MouseEvent("click", { bubbles: true }));
    });

    expect(useSWRMock).toHaveBeenLastCalledWith(
      ["project-sessions", "proj-1", "25", 25],
      expect.any(Function),
    );
    expect(listProjectSessionsMock).toHaveBeenLastCalledWith("proj-1", {
      per_page: 25,
      cursor: "25",
      view: "summary",
    });
    expect(container.textContent).toContain("Session 26");
    expect(container.textContent).toContain("2 / 2");
  });
});
