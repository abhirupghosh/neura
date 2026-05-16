/**
 * Vitest coverage for <TokenSpacingPicker> (Phase 13).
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

import { TokenSpacingPicker } from "../token-spacing-picker";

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
    family: "spacing",
    name: "space-4",
    value: "16px",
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

describe("<TokenSpacingPicker>", () => {
  it("renders three spacing rows and selecting one calls onChange with the token name", async () => {
    mockTokens = [
      makeToken({ id: "1", name: "space-2", value: "8px" }),
      makeToken({ id: "2", name: "space-4", value: "16px" }),
      makeToken({ id: "3", name: "space-8", value: "32px" }),
    ];

    const onChange = vi.fn();
    await mount(<TokenSpacingPicker value={null} onChange={onChange} />);

    const trigger = container.querySelector(
      "[data-testid='token-spacing-picker-trigger']",
    ) as HTMLButtonElement;
    await act(async () => {
      trigger.click();
    });

    expect(
      container.querySelector("[data-testid='token-spacing-row-space-2']"),
    ).not.toBeNull();
    expect(
      container.querySelector("[data-testid='token-spacing-row-space-4']"),
    ).not.toBeNull();
    expect(
      container.querySelector("[data-testid='token-spacing-row-space-8']"),
    ).not.toBeNull();

    const row = container.querySelector(
      "[data-testid='token-spacing-row-space-4']",
    ) as HTMLButtonElement;
    await act(async () => {
      row.click();
    });
    expect(onChange).toHaveBeenCalledWith("space-4");
  });

  it("custom escape hatch fires onChange with the free-text value", async () => {
    mockTokens = [makeToken()];
    const onChange = vi.fn();
    await mount(<TokenSpacingPicker value="" onChange={onChange} />);

    const trigger = container.querySelector(
      "[data-testid='token-spacing-picker-trigger']",
    ) as HTMLButtonElement;
    await act(async () => {
      trigger.click();
    });

    const customInput = container.querySelector(
      "[data-testid='token-spacing-picker-custom']",
    ) as HTMLInputElement;
    await act(async () => {
      const setter = Object.getOwnPropertyDescriptor(
        HTMLInputElement.prototype,
        "value",
      )?.set;
      setter?.call(customInput, "0.75rem");
      customInput.dispatchEvent(new Event("input", { bubbles: true }));
    });

    const useBtn = Array.from(
      container.querySelectorAll("button"),
    ).find((b) => b.textContent === "Use") as HTMLButtonElement;
    await act(async () => {
      useBtn.click();
    });
    expect(onChange).toHaveBeenCalledWith("0.75rem");
  });

  it("resolves numeric token values to ``Npx`` for the preview swatch", async () => {
    mockTokens = [makeToken({ id: "1", name: "raw-4", value: 4 })];
    await mount(<TokenSpacingPicker value="" onChange={vi.fn()} />);
    const trigger = container.querySelector(
      "[data-testid='token-spacing-picker-trigger']",
    ) as HTMLButtonElement;
    await act(async () => {
      trigger.click();
    });

    const row = container.querySelector(
      "[data-testid='token-spacing-row-raw-4']",
    );
    expect(row).not.toBeNull();
    expect(row!.getAttribute("title")).toContain("4px");
  });
});
