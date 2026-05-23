/**
 * Component test for <PRStackSidebar> (Phase 9 of NEURA-500).
 *
 * Verifies the lone-PR case (no render) and the multi-entry case
 * (renders rows ordered tip → root with the current marker). Uses the
 * same mock-the-context pattern as `pr-stack-nav-bar.test.tsx`.
 */

import { act } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { createRoot, type Root } from "react-dom/client";

const mockPush = vi.fn();
vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: mockPush }),
}));

let mockContextValue: ReturnType<typeof buildContext>;

function buildContext(overrides: {
  hasStack: boolean;
  currentIndex: number;
  entries: Array<{ number: number; title: string }>;
}) {
  return {
    owner: "abhirupghosh",
    repo: "neura",
    number: 82,
    stack: {
      default_branch: "main",
      entries: overrides.entries.map((e, idx) => ({
        number: e.number,
        title: e.title,
        state: "open" as const,
        head_ref: `feat/${e.number}`,
        base_ref: idx === 0 ? "main" : `feat/${overrides.entries[idx - 1].number}`,
        author: { login: "abhirup" },
        html_url: `https://github.com/o/r/pull/${e.number}`,
        is_current: idx === overrides.currentIndex,
        position: idx,
      })),
      truncated_parents: false,
      truncated_children: false,
    },
    isLoading: false,
    error: null,
    currentIndex: overrides.currentIndex,
    hasStack: overrides.hasStack,
    goPrev: vi.fn(),
    goNext: vi.fn(),
  };
}

vi.mock("../pr-stack-context", () => ({
  usePRStack: () => mockContextValue,
  useOptionalPRStack: () => mockContextValue,
}));

import { PRStackSidebar } from "../pr-stack-sidebar";

let container: HTMLDivElement;
let root: Root;

async function mount(element: React.ReactElement): Promise<void> {
  await act(async () => {
    root.render(element);
  });
}

describe("PRStackSidebar", () => {
  beforeEach(() => {
    container = document.createElement("div");
    document.body.appendChild(container);
    root = createRoot(container);
    mockPush.mockReset();
  });

  afterEach(async () => {
    await act(async () => {
      root.unmount();
    });
    container.remove();
    vi.restoreAllMocks();
  });

  it("renders null for a lone PR (entries.length === 1)", async () => {
    mockContextValue = buildContext({
      hasStack: false,
      currentIndex: 0,
      entries: [{ number: 100, title: "lone" }],
    });
    await mount(<PRStackSidebar />);
    expect(container.querySelector("[data-testid='pr-stack-sidebar']")).toBeNull();
  });

  it("renders one entry per stack PR, ordered tip → root, with current marker", async () => {
    mockContextValue = buildContext({
      hasStack: true,
      currentIndex: 1, // #82 is current
      entries: [
        { number: 81, title: "feat: tasks A" },
        { number: 82, title: "feat: tasks B" },
      ],
    });
    await mount(<PRStackSidebar />);
    expect(container.querySelector("[data-testid='pr-stack-sidebar']")).not.toBeNull();
    expect(container.querySelector("[data-testid='pr-stack-entry-81']")).not.toBeNull();
    expect(container.querySelector("[data-testid='pr-stack-entry-82']")).not.toBeNull();
    expect(container.querySelector("[data-testid='pr-stack-current-marker']")).not.toBeNull();

    // Sort order: #82 (tip) first, #81 (root) second.
    const rows = Array.from(
      container.querySelectorAll("[data-testid^='pr-stack-entry-']")
    );
    expect(rows[0].getAttribute("data-testid")).toBe("pr-stack-entry-82");
    expect(rows[1].getAttribute("data-testid")).toBe("pr-stack-entry-81");
  });

  it("navigates to a sibling PR when its row is clicked", async () => {
    mockContextValue = buildContext({
      hasStack: true,
      currentIndex: 1,
      entries: [
        { number: 81, title: "feat: tasks A" },
        { number: 82, title: "feat: tasks B" },
      ],
    });
    await mount(<PRStackSidebar />);
    const row = container.querySelector(
      "[data-testid='pr-stack-entry-81']"
    ) as HTMLElement;
    await act(async () => {
      row.click();
    });
    expect(mockPush).toHaveBeenCalledWith(
      "/pr/r/abhirupghosh/neura/81"
    );
  });
});
