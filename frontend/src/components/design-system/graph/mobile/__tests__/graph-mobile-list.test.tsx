/**
 * Component test for <GraphMobileList>.
 *
 * Locks in the Phase 16 spec:
 *   - Renders one section per block kind in ROW_ORDER, sorted by name.
 *   - Search input filters cards by slug / name / summary.
 *   - Tapping a card invokes `onNavigate` with the row's slug.
 *
 * `useGraphData` is mocked at the module boundary so the test runs
 * without SWR or fetch.
 *
 * Phase 16, NEURA-529.
 */

import { act } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { createRoot, type Root } from "react-dom/client";

// ---------- Module-level mocks ----------

const graphFixture = {
  components: [
    {
      slug: "button",
      name: "Button",
      category: "action",
      status: "approved",
      description: "Primary CTA",
    },
    {
      slug: "alert",
      name: "Alert",
      category: "feedback",
      status: "draft",
      description: "Inline notification",
    },
  ],
  sections: [
    {
      slug: "hero-section",
      name: "Hero",
      status: "approved",
      description: "Top of page",
    },
  ],
  sectionsFull: [],
  screens: [
    {
      slug: "login-screen",
      name: "Login",
      status: "approved",
    },
  ],
  pages: [],
  flows: [
    {
      slug: "onboarding",
      name: "Onboarding",
      status: "approved",
      description: "First-run UX",
    },
  ],
  usedFallback: false,
};

vi.mock("../../data", () => ({
  useGraphData: () => ({
    data: graphFixture,
    isLoading: false,
    error: null,
  }),
}));

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn(), refresh: vi.fn() }),
}));

import { GraphMobileList } from "../graph-mobile-list";

// ---------- Harness ----------

let container: HTMLDivElement;
let root: Root;

async function mount(element: React.ReactElement): Promise<void> {
  await act(async () => {
    root.render(element);
  });
}

function fireInput(input: HTMLInputElement, value: string) {
  const setter = Object.getOwnPropertyDescriptor(
    HTMLInputElement.prototype,
    "value",
  )?.set;
  setter?.call(input, value);
  input.dispatchEvent(new Event("input", { bubbles: true }));
}

beforeEach(() => {
  container = document.createElement("div");
  document.body.appendChild(container);
  root = createRoot(container);
});

afterEach(async () => {
  await act(async () => {
    root.unmount();
  });
  container.remove();
  vi.restoreAllMocks();
});

describe("<GraphMobileList>", () => {
  it("renders sections grouped by kind in ROW_ORDER with sorted names", async () => {
    await mount(<GraphMobileList />);

    // Wrapper present
    expect(
      container.querySelector("[data-testid='graph-mobile-list']"),
    ).not.toBeNull();

    // Each kind that has rows renders its section.
    expect(
      container.querySelector("[data-testid='graph-mobile-section-flow']"),
    ).not.toBeNull();
    expect(
      container.querySelector("[data-testid='graph-mobile-section-screen']"),
    ).not.toBeNull();
    expect(
      container.querySelector("[data-testid='graph-mobile-section-section']"),
    ).not.toBeNull();
    expect(
      container.querySelector(
        "[data-testid='graph-mobile-section-component']",
      ),
    ).not.toBeNull();
    // pages had zero rows; section is omitted.
    expect(
      container.querySelector("[data-testid='graph-mobile-section-page']"),
    ).toBeNull();

    // Components are sorted alphabetically: Alert before Button.
    const componentCards = Array.from(
      container.querySelectorAll(
        "[data-testid='graph-mobile-section-component'] button[data-testid^='graph-mobile-card-']",
      ),
    );
    expect(componentCards.map((c) => c.getAttribute("data-testid"))).toEqual([
      "graph-mobile-card-alert",
      "graph-mobile-card-button",
    ]);

    // Section ordering follows ROW_ORDER: flow → screen → section → component.
    const sectionHeaders = Array.from(
      container.querySelectorAll("section[data-testid^='graph-mobile-section-']"),
    ).map((el) => el.getAttribute("data-testid"));
    expect(sectionHeaders).toEqual([
      "graph-mobile-section-flow",
      "graph-mobile-section-screen",
      "graph-mobile-section-section",
      "graph-mobile-section-component",
    ]);
  });

  it("filters cards by slug, name, and summary", async () => {
    await mount(<GraphMobileList />);
    const input = container.querySelector(
      "[data-testid='graph-mobile-search']",
    ) as HTMLInputElement;
    expect(input).not.toBeNull();

    await act(async () => {
      fireInput(input, "button");
    });

    // Button card remains.
    expect(
      container.querySelector("[data-testid='graph-mobile-card-button']"),
    ).not.toBeNull();
    // Alert and the section/screen/flow are filtered out.
    expect(
      container.querySelector("[data-testid='graph-mobile-card-alert']"),
    ).toBeNull();
    expect(
      container.querySelector("[data-testid='graph-mobile-card-onboarding']"),
    ).toBeNull();
  });

  it("shows the empty state when the search has no matches", async () => {
    await mount(<GraphMobileList />);
    const input = container.querySelector(
      "[data-testid='graph-mobile-search']",
    ) as HTMLInputElement;
    await act(async () => {
      fireInput(input, "zzz-no-match-zzz");
    });
    const empty = container.querySelector(
      "[data-testid='graph-mobile-empty']",
    );
    expect(empty).not.toBeNull();
    expect(empty!.textContent).toContain("zzz-no-match-zzz");
  });

  it("calls the onNavigate callback with the row slug on card tap", async () => {
    const onNavigate = vi.fn();
    await mount(<GraphMobileList onNavigate={onNavigate} />);
    const card = container.querySelector(
      "[data-testid='graph-mobile-card-button']",
    ) as HTMLButtonElement;
    expect(card).not.toBeNull();
    await act(async () => {
      card.click();
    });
    expect(onNavigate).toHaveBeenCalledTimes(1);
    expect(onNavigate).toHaveBeenCalledWith("button");
  });
});
