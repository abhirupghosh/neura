/**
 * Vitest coverage for <TokenMotionPicker> (Phase 13).
 */

import { act } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { createRoot, type Root } from "react-dom/client";

import type { Token } from "@/lib/design-system/types";

let mockTokens: Token[] = [];

vi.mock("@/lib/design-system/hooks", () => ({
  useTokensByFamily: () => ({
    data: mockTokens,
    isLoading: false,
    error: undefined,
    mutate: vi.fn(),
  }),
}));

import { TokenMotionPicker } from "../token-motion-picker";

let container: HTMLDivElement;
let root: Root;

async function mount(element: React.ReactElement): Promise<void> {
  await act(async () => {
    root.render(element);
  });
}

function makeToken(overrides: Record<string, unknown> = {}): Token {
  return {
    id: "tok",
    family: "motion",
    name: "motion-fast",
    value: { duration: "150ms", easing: "ease-out" },
    description: null,
    usage_notes: null,
    alias_of: null,
    canonical_prototype_id: null,
    status: "approved",
    version: 1,
    created_at: null,
    updated_at: null,
    ...overrides,
  } as unknown as Token;
}

beforeEach(() => {
  container = document.createElement("div");
  document.body.appendChild(container);
  root = createRoot(container);
  mockTokens = [];
});

afterEach(async () => {
  await act(async () => {
    root.unmount();
  });
  container.remove();
  vi.restoreAllMocks();
});

describe("<TokenMotionPicker>", () => {
  it("renders three motion rows and selecting one calls onChange with the token name", async () => {
    mockTokens = [
      makeToken({ id: "1", name: "motion-fast" }),
      makeToken({
        id: "2",
        name: "motion-base",
        value: { duration: 200, easing: "ease-in-out" },
      }),
      makeToken({
        id: "3",
        name: "motion-slow",
        value: { duration: "400ms", easing: "cubic-bezier(.4,0,.2,1)" },
      }),
    ];

    const onChange = vi.fn();
    await mount(<TokenMotionPicker value={null} onChange={onChange} />);

    const trigger = container.querySelector(
      "[data-testid='token-motion-picker-trigger']",
    ) as HTMLButtonElement;
    await act(async () => {
      trigger.click();
    });

    const base = container.querySelector(
      "[data-testid='token-motion-row-motion-base']",
    );
    expect(base).not.toBeNull();
    // Numeric duration was normalised to ``Nms``.
    expect(base!.getAttribute("title")).toContain("200ms");

    const row = container.querySelector(
      "[data-testid='token-motion-row-motion-base']",
    ) as HTMLButtonElement;
    await act(async () => {
      row.click();
    });
    expect(onChange).toHaveBeenCalledWith("motion-base");
  });

  it("custom escape hatch fires onChange with the free-text value", async () => {
    mockTokens = [makeToken()];
    const onChange = vi.fn();
    await mount(<TokenMotionPicker value="" onChange={onChange} />);

    const trigger = container.querySelector(
      "[data-testid='token-motion-picker-trigger']",
    ) as HTMLButtonElement;
    await act(async () => {
      trigger.click();
    });

    const customInput = container.querySelector(
      "[data-testid='token-motion-picker-custom']",
    ) as HTMLInputElement;
    await act(async () => {
      const setter = Object.getOwnPropertyDescriptor(
        HTMLInputElement.prototype,
        "value",
      )?.set;
      setter?.call(customInput, "320ms linear");
      customInput.dispatchEvent(new Event("input", { bubbles: true }));
    });

    const useBtn = Array.from(
      container.querySelectorAll("button"),
    ).find((b) => b.textContent === "Use") as HTMLButtonElement;
    await act(async () => {
      useBtn.click();
    });
    expect(onChange).toHaveBeenCalledWith("320ms linear");
  });
});
