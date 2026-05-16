/**
 * Vitest coverage for <TokenShadowPicker> (Phase 13).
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

import { TokenShadowPicker } from "../token-shadow-picker";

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
    family: "shadow",
    name: "shadow-sm",
    value: "0 1px 2px rgba(0,0,0,0.1)",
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

describe("<TokenShadowPicker>", () => {
  it("renders three shadow rows and selecting one calls onChange with the token name", async () => {
    mockTokens = [
      makeToken({ id: "1", name: "shadow-sm" }),
      makeToken({ id: "2", name: "shadow-md", value: "0 4px 8px rgba(0,0,0,0.15)" }),
      makeToken({ id: "3", name: "shadow-lg", value: "0 12px 24px rgba(0,0,0,0.2)" }),
    ];

    const onChange = vi.fn();
    await mount(<TokenShadowPicker value={null} onChange={onChange} />);

    const trigger = container.querySelector(
      "[data-testid='token-shadow-picker-trigger']",
    ) as HTMLButtonElement;
    await act(async () => {
      trigger.click();
    });

    expect(
      container.querySelector("[data-testid='token-shadow-row-shadow-md']"),
    ).not.toBeNull();

    const row = container.querySelector(
      "[data-testid='token-shadow-row-shadow-md']",
    ) as HTMLButtonElement;
    await act(async () => {
      row.click();
    });
    expect(onChange).toHaveBeenCalledWith("shadow-md");
  });

  it("custom escape hatch fires onChange with the free-text value", async () => {
    mockTokens = [makeToken()];
    const onChange = vi.fn();
    await mount(<TokenShadowPicker value="" onChange={onChange} />);

    const trigger = container.querySelector(
      "[data-testid='token-shadow-picker-trigger']",
    ) as HTMLButtonElement;
    await act(async () => {
      trigger.click();
    });

    const customInput = container.querySelector(
      "[data-testid='token-shadow-picker-custom']",
    ) as HTMLInputElement;
    await act(async () => {
      const setter = Object.getOwnPropertyDescriptor(
        HTMLInputElement.prototype,
        "value",
      )?.set;
      setter?.call(customInput, "0 0 0 2px #4f46e5");
      customInput.dispatchEvent(new Event("input", { bubbles: true }));
    });

    const useBtn = Array.from(
      container.querySelectorAll("button"),
    ).find((b) => b.textContent === "Use") as HTMLButtonElement;
    await act(async () => {
      useBtn.click();
    });
    expect(onChange).toHaveBeenCalledWith("0 0 0 2px #4f46e5");
  });
});
