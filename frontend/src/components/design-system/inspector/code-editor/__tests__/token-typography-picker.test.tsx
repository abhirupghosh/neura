/**
 * Vitest coverage for <TokenTypographyPicker> (Phase 13).
 *
 * Mirrors the Phase 7 ``<TokenColorPicker>`` test shape: mocks the
 * ``useTokensByFamily`` hook at the import boundary, mounts the picker
 * via react-dom/client, and asserts that the popover lists rows,
 * selecting a row fires ``onChange(tokenName)``, and the custom escape
 * hatch fires ``onChange(rawText)``.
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

import { TokenTypographyPicker } from "../token-typography-picker";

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
    family: "typography",
    name: "heading-1",
    value: { fontSize: "32px", fontWeight: 700 },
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

describe("<TokenTypographyPicker>", () => {
  it("renders three typography rows and selecting one calls onChange with the token name", async () => {
    mockTokens = [
      makeToken({ id: "1", name: "heading-1", value: { fontSize: "32px" } }),
      makeToken({ id: "2", name: "heading-2", value: { fontSize: "24px" } }),
      makeToken({ id: "3", name: "body-base", value: { fontSize: "14px" } }),
    ];

    const onChange = vi.fn();
    await mount(<TokenTypographyPicker value={null} onChange={onChange} />);

    const trigger = container.querySelector(
      "[data-testid='token-typography-picker-trigger']",
    ) as HTMLButtonElement;
    expect(trigger).not.toBeNull();

    await act(async () => {
      trigger.click();
    });

    expect(
      container.querySelector("[data-testid='token-typography-picker-popover']"),
    ).not.toBeNull();
    expect(
      container.querySelector("[data-testid='token-typography-row-heading-1']"),
    ).not.toBeNull();
    expect(
      container.querySelector("[data-testid='token-typography-row-heading-2']"),
    ).not.toBeNull();
    expect(
      container.querySelector("[data-testid='token-typography-row-body-base']"),
    ).not.toBeNull();

    const row = container.querySelector(
      "[data-testid='token-typography-row-heading-2']",
    ) as HTMLButtonElement;
    await act(async () => {
      row.click();
    });

    expect(onChange).toHaveBeenCalledWith("heading-2");
  });

  it("custom escape hatch fires onChange with the free-text value", async () => {
    mockTokens = [makeToken()];
    const onChange = vi.fn();
    await mount(<TokenTypographyPicker value="" onChange={onChange} />);

    const trigger = container.querySelector(
      "[data-testid='token-typography-picker-trigger']",
    ) as HTMLButtonElement;
    await act(async () => {
      trigger.click();
    });

    const customInput = container.querySelector(
      "[data-testid='token-typography-picker-custom']",
    ) as HTMLInputElement;
    await act(async () => {
      const setter = Object.getOwnPropertyDescriptor(
        HTMLInputElement.prototype,
        "value",
      )?.set;
      setter?.call(customInput, "16px/1.5 Inter, sans-serif");
      customInput.dispatchEvent(new Event("input", { bubbles: true }));
    });

    const useBtn = Array.from(
      container.querySelectorAll("button"),
    ).find((b) => b.textContent === "Use") as HTMLButtonElement;
    expect(useBtn).not.toBeUndefined();
    await act(async () => {
      useBtn.click();
    });

    expect(onChange).toHaveBeenCalledWith("16px/1.5 Inter, sans-serif");
  });

  it("search filters rows by case-insensitive substring", async () => {
    mockTokens = [
      makeToken({ id: "1", name: "heading-1" }),
      makeToken({ id: "2", name: "body-base" }),
    ];
    await mount(<TokenTypographyPicker value="" onChange={vi.fn()} />);
    const trigger = container.querySelector(
      "[data-testid='token-typography-picker-trigger']",
    ) as HTMLButtonElement;
    await act(async () => {
      trigger.click();
    });

    const search = container.querySelector(
      "[data-testid='token-typography-picker-search']",
    ) as HTMLInputElement;
    await act(async () => {
      const setter = Object.getOwnPropertyDescriptor(
        HTMLInputElement.prototype,
        "value",
      )?.set;
      setter?.call(search, "body");
      search.dispatchEvent(new Event("input", { bubbles: true }));
    });

    expect(
      container.querySelector("[data-testid='token-typography-row-heading-1']"),
    ).toBeNull();
    expect(
      container.querySelector("[data-testid='token-typography-row-body-base']"),
    ).not.toBeNull();
  });
});
