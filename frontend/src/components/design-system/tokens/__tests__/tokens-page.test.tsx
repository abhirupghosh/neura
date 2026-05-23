/**
 * Component test for <TokensPage> (Phase 11 / NEURA-522).
 *
 * Asserts:
 *   - The 10-family sidebar renders all known families with the correct
 *     accessible `aria-selected` state.
 *   - Switching the family via the rail re-renders the right pane and
 *     calls the router with `?family=<key>`.
 *   - Cards from the SWR hook get rendered through `EditableTokenCard`.
 *
 * Both the fetcher and `next/navigation` are mocked at the import
 * boundary so the test runs in happy-dom without server context.
 */

import { act } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { createRoot, type Root } from "react-dom/client";

import type { Token } from "@/lib/design-system/types";

// ---------- Module-level mocks ----------

const mockReplace = vi.fn();
let searchParamsState = new URLSearchParams();

vi.mock("next/navigation", () => ({
  useRouter: () => ({
    replace: mockReplace,
    push: vi.fn(),
    refresh: vi.fn(),
  }),
  useSearchParams: () => searchParamsState,
}));

const mockTokensByFamily: Record<string, Token[]> = {};
let mockMutate = vi.fn();

vi.mock("@/lib/design-system/tokens", async () => {
  const actual = await vi.importActual<typeof import("@/lib/design-system/tokens")>(
    "@/lib/design-system/tokens",
  );
  return {
    ...actual,
    useTokens: (family: string | null | undefined) => ({
      tokens: family ? (mockTokensByFamily[family] ?? []) : [],
      isLoading: false,
      error: null,
      mutate: mockMutate,
    }),
  };
});

import { TokensPage } from "../tokens-page";

// ---------- Harness ----------

let container: HTMLDivElement;
let root: Root;

async function mount(element: React.ReactElement): Promise<void> {
  await act(async () => {
    root.render(element);
  });
}

function buildToken(overrides: Partial<Token>): Token {
  return {
    id: overrides.id ?? "tok-1",
    family: overrides.family ?? "color",
    name: overrides.name ?? "primary-500",
    value: overrides.value ?? { hex_fallback: "#7c3aed" },
    description: overrides.description ?? null,
    usage_notes: null,
    alias_of: null,
    canonical_prototype_id: null,
    status: overrides.status ?? "approved",
    version: 1,
    created_at: null,
    updated_at: null,
  };
}

beforeEach(() => {
  container = document.createElement("div");
  document.body.appendChild(container);
  root = createRoot(container);
  searchParamsState = new URLSearchParams();
  mockReplace.mockReset();
  mockMutate = vi.fn();
  for (const key of Object.keys(mockTokensByFamily)) {
    delete mockTokensByFamily[key];
  }
});

afterEach(async () => {
  await act(async () => {
    root.unmount();
  });
  container.remove();
  vi.restoreAllMocks();
});

describe("<TokensPage>", () => {
  it("renders the 10 family tabs and selects color by default", async () => {
    mockTokensByFamily.color = [
      buildToken({ id: "1", name: "primary-500" }),
    ];

    await mount(<TokensPage />);

    const tabs = container.querySelectorAll("[data-testid^='family-tab-']");
    expect(tabs.length).toBe(10);

    const colorTab = container.querySelector(
      "[data-testid='family-tab-color']",
    ) as HTMLButtonElement;
    expect(colorTab).not.toBeNull();
    expect(colorTab.getAttribute("aria-selected")).toBe("true");

    // The pane should render the color token card.
    expect(
      container.querySelector("[data-testid='token-card-color-primary-500']"),
    ).not.toBeNull();
  });

  it("switches family and updates the URL when a different tab is clicked", async () => {
    mockTokensByFamily.color = [buildToken({ id: "c", name: "primary-500" })];
    mockTokensByFamily.spacing = [
      buildToken({
        id: "s",
        family: "spacing",
        name: "space-4",
        value: { px: 16, rem: 1 },
      }),
    ];

    await mount(<TokensPage />);
    const spacingTab = container.querySelector(
      "[data-testid='family-tab-spacing']",
    ) as HTMLButtonElement;

    await act(async () => {
      spacingTab.click();
    });

    // The router should have been asked to navigate to the spacing family.
    expect(mockReplace).toHaveBeenCalled();
    const calledWith = mockReplace.mock.calls[0][0] as string;
    expect(calledWith).toContain("family=spacing");
  });

  it("respects the initialFamily prop and renders that family's cards", async () => {
    mockTokensByFamily.opacity = [
      buildToken({
        id: "o",
        family: "opacity",
        name: "opacity-disabled",
        value: { value: 0.5 },
      }),
    ];

    await mount(<TokensPage initialFamily="opacity" />);

    expect(
      container.querySelector(
        "[data-testid='token-card-opacity-opacity-disabled']",
      ),
    ).not.toBeNull();
  });
});
