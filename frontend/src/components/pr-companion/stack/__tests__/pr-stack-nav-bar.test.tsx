/**
 * Component test for <PRStackNavBar> (Phase 9 of NEURA-500).
 *
 * Strategy: mock the `usePRStack` context hook so we can drive the
 * component's render outputs (prev/next visibility) and hotkey
 * handlers without standing up a Next.js router. Matches the pattern
 * used in `pr-comment-composer.test.tsx` — render via
 * react-dom/client into happy-dom and dispatch DOM events directly.
 */

import { act } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { createRoot, type Root } from "react-dom/client";

// Mock the context hook BEFORE importing the SUT so the SUT picks up
// the mock when it does its own `import { usePRStack }`.
const mockGoPrev = vi.fn();
const mockGoNext = vi.fn();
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
    goPrev: mockGoPrev,
    goNext: mockGoNext,
  };
}

vi.mock("../pr-stack-context", () => ({
  usePRStack: () => mockContextValue,
  useOptionalPRStack: () => mockContextValue,
}));

import { PRStackNavBar } from "../pr-stack-nav-bar";

let container: HTMLDivElement;
let root: Root;

async function mount(element: React.ReactElement): Promise<void> {
  await act(async () => {
    root.render(element);
  });
}

function $(selector: string): HTMLElement | null {
  return container.querySelector(selector);
}

describe("PRStackNavBar", () => {
  beforeEach(() => {
    container = document.createElement("div");
    document.body.appendChild(container);
    root = createRoot(container);
    mockGoPrev.mockReset();
    mockGoNext.mockReset();
  });

  afterEach(async () => {
    await act(async () => {
      root.unmount();
    });
    container.remove();
    vi.restoreAllMocks();
  });

  it("renders nothing for a lone PR (hasStack=false)", async () => {
    mockContextValue = buildContext({
      hasStack: false,
      currentIndex: 0,
      entries: [{ number: 100, title: "lone" }],
    });
    await mount(<PRStackNavBar />);
    expect($("[data-testid='pr-stack-nav-bar']")).toBeNull();
  });

  it("renders only the prev button when on the tip (no next)", async () => {
    mockContextValue = buildContext({
      hasStack: true,
      currentIndex: 1,
      entries: [
        { number: 81, title: "feat: tasks A" },
        { number: 82, title: "feat: tasks B" },
      ],
    });
    await mount(<PRStackNavBar />);
    expect($("[data-testid='pr-stack-nav-prev']")).not.toBeNull();
    expect($("[data-testid='pr-stack-nav-next']")).toBeNull();
    expect($("[data-testid='pr-stack-nav-prev']")?.textContent).toContain("#81");
  });

  it("renders only the next button when on the root (no prev)", async () => {
    mockContextValue = buildContext({
      hasStack: true,
      currentIndex: 0,
      entries: [
        { number: 81, title: "feat: tasks A" },
        { number: 82, title: "feat: tasks B" },
      ],
    });
    await mount(<PRStackNavBar />);
    expect($("[data-testid='pr-stack-nav-prev']")).toBeNull();
    expect($("[data-testid='pr-stack-nav-next']")).not.toBeNull();
    expect($("[data-testid='pr-stack-nav-next']")?.textContent).toContain("#82");
  });

  it("triggers goPrev on `[` hotkey when a prev neighbor exists", async () => {
    mockContextValue = buildContext({
      hasStack: true,
      currentIndex: 1,
      entries: [
        { number: 81, title: "feat: tasks A" },
        { number: 82, title: "feat: tasks B" },
      ],
    });
    await mount(<PRStackNavBar />);
    await act(async () => {
      window.dispatchEvent(
        new KeyboardEvent("keydown", { key: "[", bubbles: true })
      );
    });
    expect(mockGoPrev).toHaveBeenCalledTimes(1);
    expect(mockGoNext).not.toHaveBeenCalled();
  });

  it("triggers goNext on `]` hotkey", async () => {
    mockContextValue = buildContext({
      hasStack: true,
      currentIndex: 0,
      entries: [
        { number: 81, title: "feat: tasks A" },
        { number: 82, title: "feat: tasks B" },
      ],
    });
    await mount(<PRStackNavBar />);
    await act(async () => {
      window.dispatchEvent(
        new KeyboardEvent("keydown", { key: "]", bubbles: true })
      );
    });
    expect(mockGoNext).toHaveBeenCalledTimes(1);
  });

  it("does not register hotkeys for a lone PR", async () => {
    mockContextValue = buildContext({
      hasStack: false,
      currentIndex: 0,
      entries: [{ number: 100, title: "lone" }],
    });
    await mount(<PRStackNavBar />);
    await act(async () => {
      window.dispatchEvent(
        new KeyboardEvent("keydown", { key: "[", bubbles: true })
      );
      window.dispatchEvent(
        new KeyboardEvent("keydown", { key: "]", bubbles: true })
      );
    });
    expect(mockGoPrev).not.toHaveBeenCalled();
    expect(mockGoNext).not.toHaveBeenCalled();
  });

  it("ignores hotkeys when typing inside a textarea", async () => {
    mockContextValue = buildContext({
      hasStack: true,
      currentIndex: 1,
      entries: [
        { number: 81, title: "feat: tasks A" },
        { number: 82, title: "feat: tasks B" },
      ],
    });
    await mount(<PRStackNavBar />);
    const ta = document.createElement("textarea");
    document.body.appendChild(ta);
    ta.focus();
    await act(async () => {
      ta.dispatchEvent(new KeyboardEvent("keydown", { key: "[", bubbles: true }));
    });
    expect(mockGoPrev).not.toHaveBeenCalled();
    ta.remove();
  });
});
